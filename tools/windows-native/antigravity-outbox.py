"""从本机工作区转交已登记的消息，每个请求最多派发一次。"""
import json
import os
import subprocess
import time
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTBOX = Path(os.environ["MAGI_OUTBOX"])


def run(ticket=None):
    OUTBOX.mkdir(parents=True, exist_ok=True)
    executable = json.loads((ROOT / "native-paths.json").read_text(encoding="utf8"))["node"]
    entry = str(ROOT / "lib" / "message.mjs")
    if ticket is not None:
        name = str(uuid.UUID(ticket))
        dispatch(OUTBOX / (name + ".ready"), executable, entry)
        return
    while True:
        for ready in OUTBOX.glob("*.ready"):
            dispatch(ready, executable, entry)
        time.sleep(1)

def dispatch(ready, executable, entry):
    try:
        if str(uuid.UUID(ready.stem)) != ready.stem:
            return
        ready.with_suffix(".attempt").touch(exist_ok=False)
    except (ValueError, FileExistsError):
        return
    request = {}
    alias = None
    try:
        request_file = ready.with_suffix(".json")
        if request_file.is_symlink() or request_file.stat().st_size > 100000:
            raise ValueError("请求文件无效")
        request = json.loads(request_file.read_text(encoding="utf8"))
        if not isinstance(request.get("from"), str) or not request["from"].startswith("antigravity/"):
            raise ValueError("发送会话类型无效")
        if os.environ.get("MAGI_GLOBAL_HOOK"):
            sys.dont_write_bytecode = True
            from antigravity_provenance import verify
            ticket = verify(request)
            if not ticket:
                raise ValueError("需要用户级回执")
            receipts = OUTBOX / "receipts"
            receipts.mkdir(mode=0o700, exist_ok=True)
            ref = receipts / ticket
            ref.with_suffix(".ready").touch(exist_ok=False)
            alias = ref
        # The Antigravity source is established by the verified tool event.
        # Discard inherited sender identities from the process that launched the app.
        dispatch_env = {k:v for k,v in os.environ.items()
                        if k.upper() not in ("CODEX_THREAD_ID", "MAGI_CODEX_THREAD", "DSH_SESSION_ID")}
        dispatch_env["PYTHONUTF8"] = "1"
        result = subprocess.run([executable, entry, "antigravity-request"], env=dispatch_env,
                                input=json.dumps(request), encoding="utf8", capture_output=True, timeout=65, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise ValueError("入口返回错误：" + result.stderr[-1800:])
        receipt = json.loads(result.stdout)
    except (ValueError, TypeError, AttributeError, OSError, subprocess.TimeoutExpired) as exc:
        receipt = {"status": "unconfirmed", "detail": str(exc)}
    if alias is None and receipt.get("status") == "unconfirmed" and isinstance(request, dict) and "proof" in request:
        try:
            from antigravity_provenance import failure_ticket
            ticket = failure_ticket(request["proof"])
            receipts = OUTBOX / "receipts"
            receipts.mkdir(exist_ok=True)
            alias = receipts / ticket
        except (OSError, ValueError, TypeError, KeyError):
            pass
    with ready.with_suffix(".result").open("x", encoding="utf8") as out:
        json.dump(receipt, out, ensure_ascii=False)
    if alias:
        try:
            alias.with_suffix(".result").hardlink_to(ready.with_suffix(".result"))
        except FileExistsError:
            pass
if __name__ == "__main__":
    run(sys.argv[1])
