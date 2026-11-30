import sys
sys.dont_write_bytecode = True
"""将会话命令与宿主工具事件绑定。"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

OUTBOX = Path(os.environ.get("MAGI_OUTBOX", Path(__file__).resolve().parent / "outbox"))
GLOBAL_HELPER = "~/.magi/antigravity-message.py"
FIELDS = {"send": "to", "reply": "replyTo", "broadcast": "group"}


def request_from(args):
    if len(args) not in (4, 5) or args[0] not in FIELDS:
        raise ValueError("需要操作、目标、正文和来源地址")
    action, dest, text, source = args[:4]
    request = {"from": source, FIELDS[action]: dest, "text": text}
    if len(args) == 5:
        request["project"] = args[4]
    return request


def global_request(args):
    if len(args) in (4, 5) and args[0] == "send-cross":
        return dict(global_request(["send", *args[2:]]), crossGroup=args[1])
    if len(args) == 3 and args[0] == "bind":
        return {"operation": "bind", "project": args[1], "target": args[2]}
    if len(args) in (3, 4) and args[0] == "send":
        req = {"to": args[1], "text": args[2]}
        if len(args) == 4:
            req["project"] = args[3]
        return req
    if len(args) == 2 and args[0] == "broadcast":
        return {"broadcast": True, "text": args[1]}
    if len(args) == 3 and args[0] == "broadcast":
        return {"group": args[1], "text": args[2]}
    if len(args) == 2 and args[0] == "tell":
        return {"operation": "tell", "text": args[1]}
    if len(args) == 3 and args[0] == "reply":
        return {"replyTo": str(uuid.UUID(args[1])), "text": args[2]}
    raise ValueError("使用 bind 项目 对端、tell 正文 或 reply 原消息ID 正文")


def digest(request):
    data = json.dumps(request, sort_keys=True, ensure_ascii=False).encode()
    return "MAGI-REQUEST " + hashlib.sha256(data).hexdigest()


def command_request(command):
    # Parse a single literal invocation. Operators are data only inside quotes.
    pattern = r"""(?:'((?:[^']|'')*)'|"([^"$\x60“”]*)"|([^\s;&|<>(){}\[\]$\x60"'#@,‘’“”]+))(?=[ \t]|\Z)"""
    words = []
    command = command.strip(" \t")
    if command.startswith("& "):
        command = command[2:].lstrip(" \t")
    while command:
        match = re.match(pattern, command)
        if not match:
            raise ValueError("需要单条字面量发件命令；多行正文可用单引号包裹")
        single, double, bare = match.groups()
        if single is not None and any(c in single for c in "‘’"):
            raise ValueError("单引号参数含有歧义引号")
        words.append(single.replace("''", "'") if single is not None else double if double is not None else bare)
        command = command[match.end():].lstrip(" \t")
    if len(words) < 3 or words[0].lower() not in ("python", "python.exe"):
        raise ValueError("需要 python 调用 Windows 发件入口")
    if Path(words[1]).resolve() != Path(__file__).with_name("win-send.py").resolve():
        raise ValueError("发件入口路径与登记的脚本不符")
    if words[2] == "status":
        return None
    return global_request(words[2:])

def capture(event):
    call = event.get("toolCall", {})
    command = call.get("args", {}).get("CommandLine", "")
    if call.get("name") != "run_command" or event.get("error"):
        return
    if not isinstance(command, str) or not ("win-send.py" in command):
        return
    try:
        request = command_request(command)
    except ValueError as exc:
        cid = str(uuid.UUID(event["conversationId"]))
        step = event["stepIdx"]
        if type(step) is int and step >= 1:
            OUTBOX.mkdir(parents=True, exist_ok=True)
            key = str(uuid.uuid5(uuid.NAMESPACE_URL, "magi:" + cid + ":" + str(step)))
            with (OUTBOX / (key + ".result")).open("x", encoding="utf8") as f:
                json.dump({"status":"rejected","detail":str(exc),"proof":{"session":cid,"step":step}}, f)
        return
    if request is None:
        return
    if bool(os.environ.get("MAGI_GLOBAL_HOOK")) != ("from" not in request):
        return
    cid = str(uuid.UUID(event["conversationId"]))
    step = event["stepIdx"]
    if type(step) is not int or step < 0:
        return
    OUTBOX.mkdir(parents=True, exist_ok=True)
    entry = OUTBOX / str(uuid.uuid5(uuid.NAMESPACE_URL, "magi:" + cid + ":" + str(step)))
    request.setdefault("from", "antigravity/" + cid)
    if request["from"] != "antigravity/" + cid:
        with entry.with_suffix(".result").open("x", encoding="utf8") as out:
            json.dump({"status":"rejected", "reason":"source_mismatch", "conversationId":cid,
                       "claimed":request["from"], "stepIdx":step}, out)
        return
    with entry.with_suffix(".json").open("x", encoding="utf8") as out:
        json.dump(dict(request, proof={"session":cid,"step":step}), out, ensure_ascii=False)
    entry.with_suffix(".ready").touch(exist_ok=False)
    if os.environ.get("MAGI_GLOBAL_HOOK"):
        subprocess.Popen([sys.executable, str(Path(__file__).with_name("antigravity-outbox.py")),
                          entry.name], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        return



def step_records(path, indices):
    records = {}
    with path.open(encoding="utf8") as log:
        for line in log:
            if not line.endswith("\n"):
                continue
            event = json.loads(line)
            idx = event.get("step_index")
            if idx in indices:
                if idx in records:
                    raise ValueError("日志中的步骤编号重复")
                records[idx] = event
    return records


def complete_records(path, step):
    records = step_records(path, (step - 1, step))
    missing = {idx for idx, event in records.items()
               if ("tool_calls" if idx == step - 1 else "content") in event.get("truncated_fields", [])}
    if missing:
        full = step_records(path.with_name("transcript_full.jsonl"), missing)
        for idx in missing:
            if idx not in full:
                raise FileNotFoundError("完整日志尚未写入对应步骤")
            row = full[idx]
            if any(row.get(k) != records[idx].get(k) for k in ("source", "type", "status", "created_at")):
                raise ValueError("完整日志与紧凑日志的步骤身份不一致")
            if ("tool_calls" if idx == step - 1 else "content") in row.get("truncated_fields", []):
                raise ValueError("完整日志对应字段仍被截断")
            records[idx] = row
    return records


def transcript(cid):
    return Path.home() / ".gemini/antigravity/brain" / str(uuid.UUID(cid)) / ".system_generated/logs/transcript.jsonl"


def output_receipt(event):
    if (event.get("status"), event.get("source"), event.get("type")) != ("DONE", "MODEL", "GENERIC"):
        raise ValueError("宿主输出类型不符")
    header, sep, body = event.get("content", "").replace("\r\n", "\n").partition("\nCommand output:\n")
    lines = body.strip().splitlines()
    if not sep or "Command exited with code 0." not in header or len(lines) != 2:
        raise ValueError("需要发件工具的成功输出和回执编号")
    if not re.fullmatch(r"MAGI-REQUEST [0-9a-f]{64}", lines[0]) or not lines[1].startswith("MAGI-RECEIPT "):
        raise ValueError("发件工具输出格式不符")
    return lines[0], str(uuid.UUID(lines[1].removeprefix("MAGI-RECEIPT ")))


def verify(envelope):
    envelope = envelope.copy()
    proof = envelope.pop("proof")
    cid = str(uuid.UUID(proof["session"]))
    step = proof["step"]
    if type(step) is not int or step < 1 or envelope.get("from") != "antigravity/" + cid:
        raise ValueError("来源与宿主事件不符")
    deadline = time.monotonic() + 10
    while True:
        try:
            records = complete_records(transcript(cid), step)
            if step-1 in records and records.get(step, {}).get("status") == "DONE":
                break
        except FileNotFoundError:
            pass
        if time.monotonic() >= deadline:
            raise ValueError("等待完整的宿主步骤记录超时")
        time.sleep(0.25)
    call = records[step-1]
    calls = call.get("tool_calls", [])
    if call.get("source") != "MODEL" or len(calls) != 1 or calls[0].get("name") != "run_command":
        raise ValueError("工具调用来源或数量不符")
    raw = calls[0]["args"]["CommandLine"]
    parsed = command_request(json.loads(raw) if raw.startswith('"') else raw)
    signature, ticket = output_receipt(records[step])
    if parsed is None or {**parsed, "from":"antigravity/"+cid} != envelope or signature != digest(parsed):
        raise ValueError("命令、正文或宿主输出与发件请求不符")
    return ticket


def failure_ticket(proof):
    # This identifier may expose a failure to status; it never authorizes dispatch.
    step = proof["step"]
    event = step_records(transcript(proof["session"]), (step,)).get(step, {})
    if "content" in event.get("truncated_fields", []):
        event = complete_records(transcript(proof["session"]), step)[step]
    return output_receipt(event)[1]

if __name__ == "__main__":
    payload = json.load(sys.stdin)
    if sys.argv[1:] == ["verify"]:
        verify(payload)
    else:
        try:
            response = capture(payload)
        except FileExistsError:
            response = None
        print(json.dumps(response or {}, ensure_ascii=False))