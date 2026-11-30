"""在同一项目的六个独立宿主收件箱中核对默认提问、广播和原信回复。"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf8")


def main():
    repo = Path(sys.argv[1]).resolve(strict=True) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
    home = Path(tempfile.mkdtemp(prefix="magi-trios-"))
    dsh = home / ".dsh"
    codex = home / ".codex"
    magi = home / ".magi"
    project = str(home / "project")
    inbox = home / "inbox"
    inbox.mkdir()
    groups = {}
    originals = {}
    for name in ("dev", "debug"):
        c, d, a = str(uuid.uuid4()), "session-" + str(uuid.uuid4()), str(uuid.uuid4())
        groups[name] = (c, d, a)
        slug = "--" + project.replace(":", "").replace(chr(92), "-").replace("/", "-") + "--"
        (dsh/"sessions"/slug/d).mkdir(parents=True)
        files = {
            magi / "groups" / (name + ".json"): {"project": project, "members":
                ["codex/" + c, "dsh/" + d, "antigravity/" + a]},
            magi / "bindings" / a / ("1000000000000-" + str(uuid.uuid4()) + ".json"):
                {"to": "dsh/" + d, "project": project}
        }
        for path, value in files.items():
            save(path, value)
            originals[path] = path.read_bytes()

    env = {k:v for k,v in os.environ.items() if not k.startswith(("DSH_", "MAGI_", "CODEX_"))}
    env.update(HOME=str(home), USERPROFILE=str(home), DSH_HOME=str(dsh), CODEX_HOME=str(codex),
               PYTHONUTF8="1", TEST_INBOX=str(inbox))
    app = codex / "plugins/cache/openai-bundled/codex-app-tools/1.0.0/server.mjs"
    app.parent.mkdir(parents=True)
    app.write_text("""
import readline from 'node:readline'
import {appendFileSync} from 'node:fs'
import {join} from 'node:path'
for await (const line of readline.createInterface({input:process.stdin})) {
  const req = JSON.parse(line)
  if (!req.id) continue
  if (req.method === 'tools/call') {
    const {threadId, prompt} = req.params.arguments
    if (req.params.name !== 'send_message_to_thread' || process.env.CODEX_APP_TOOLS_PIPE_PATH !== threadId) process.exit(1)
    appendFileSync(join(process.env.TEST_INBOX,threadId),JSON.stringify(prompt)+'\\n')
  }
  console.log(JSON.stringify({id:req.id,result:{content:[]}}))
}
""", encoding="utf8")
    requests = []
    class Host(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == "/ask"
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert data["project"] == project
            requests.append(data)
            target = data.get("session", groups["dev"][1])
            assert any(target == d for c,d,a in groups.values())
            with (inbox / target).open("a", encoding="utf8") as stream:
                print(json.dumps(data["question"]), file=stream)
            self.send_response(202)
            self.end_headers()
            self.wfile.write(json.dumps(dict(ok=True, session_id=target, project=project,
                question_id=str(uuid.uuid4()), resolved_by="session")).encode())
        def log_message(self, *args):
            pass
    host = ThreadingHTTPServer(("127.0.0.1", 0), Host)
    threading.Thread(target=host.serve_forever, daemon=True).start()
    save(dsh / "magi.json", {"port":host.server_port, "token":uuid.uuid4().hex})

    def run(*cmd, extra=None, stdin=None):
        p = subprocess.run(cmd, input=stdin, encoding="utf8", env={**env, **(extra or {})},
                           capture_output=True, timeout=40)
        assert p.returncode == 0, p.stderr
        return p.stdout.strip()

    def mcp(thread, name, args, error=False):
        request = {"id":1,"jsonrpc":"2.0","method":"tools/call","params":{"name":name,
                   "arguments":args,"_meta":{"codex/threadId":thread}}}
        raw = run("node", repo / "lib/mcp-server.mjs", stdin=json.dumps(request)+"\n",
                  extra={"CODEX_APP_TOOLS_PIPE_PATH":thread})
        result = json.loads(raw)["result"]
        assert bool(result.get("isError")) == error, result
        return result["content"][0]["text"]

    run(sys.executable, repo / "tools/setup-antigravity-windows.py",
        "--session", groups["dev"][2], "--session", groups["debug"][2])
    cfgpath = magi / "antigravity-windows.json"
    cfg = json.loads(cfgpath.read_bytes())
    helper = Path(cfg["helper"])
    transport = home / "receive.py"
    transport.write_text("""
import json, os, sys
from pathlib import Path
data = json.load(sys.stdin)
with (Path(os.environ["TEST_INBOX"]) / data["session"]).open("a", encoding="utf8") as stream:
    print(json.dumps(data["body"]), file=stream)
print(json.dumps({"accepted":True}))
""", encoding="utf8")
    save(cfgpath, {**cfg, "transport":str(transport)})

    def native(session, step, *args, reject=False):
        output = run(sys.executable, helper, *args)
        ticket = output.split()[-1]
        cmd = "python " + " ".join("'" + x.replace("'", "''") + "'" for x in [helper.as_posix(), *args])
        logs = home / ".gemini/antigravity/brain" / session / ".system_generated/logs"
        logs.mkdir(parents=True, exist_ok=True)
        call = {"name":"run_command","args":{"CommandLine":cmd}}
        with (logs / "transcript.jsonl").open("a", encoding="utf8") as stream:
            for row in [{"step_index":step-1,"type":"PLANNER_RESPONSE","tool_calls":[call]},
                        {"step_index":step,"type":"GENERIC","content":"Command exited with code 0.\nCommand output:\n"+output}]:
                print(json.dumps(dict(row,source="MODEL",status="DONE")),file=stream)
        run(sys.executable, helper.with_name("win-hook.py"), stdin=json.dumps(
            {"conversationId":session,"stepIdx":step,"toolCall":call}))
        for _ in range(80):
            result = json.loads(run(sys.executable, helper, "status", ticket))
            if result.get("status") != "pending":
                if reject:
                    assert result["status"] == "unconfirmed" and "默认仅限本组" in result["detail"], result
                else:
                    assert result.get("status") != "unconfirmed", result
                return result
            time.sleep(.1)
        raise AssertionError("原生钩子回执超时")

    expected = {}
    for name, (c,d,a) in groups.items():
        expected[name+"-ask"] = [d]
        mcp(c,"magi_ask_dsh",{"question":name+"-ask"})
        assert requests[-1]["session"] == d and requests[-1]["codex_thread"] == c
        expected[name+"-answer"] = [c]
        run("node",repo/"lib/reply.mjs","--thread",requests[-1]["codex_thread"],"--message",name+"-answer")
        marker = name+"-codex-broadcast"
        expected[marker] = [d,a]
        receipt = json.loads(mcp(c,"magi_message",{"broadcast":True,"text":marker}))
        assert receipt["group"] == name
        for dst, action in [(d,"dsh"),(a,"antigravity")]:
            # 从收件箱的原信取得回信编号。
            body = next(json.loads(line) for line in (inbox/dst).read_text(encoding="utf8").splitlines()
                        if marker in json.loads(line).splitlines())
            reply_id = body.split(" reply ")[1].split()[0]
            marker_reply = name+"-"+action+"-reply"
            expected[marker_reply] = [c]
            if action == "dsh":
                run("node",repo/"lib/message.mjs","reply",reply_id,marker_reply,extra={"DSH_SESSION_ID":d})
            else:
                native(a,4,"reply",reply_id,marker_reply)
        expected[name+"-dsh-broadcast"] = [c,a]
        run("node",repo/"lib/message.mjs","broadcast",name+"-dsh-broadcast",extra={"DSH_SESSION_ID":d})
        expected[name+"-ag-broadcast"] = [c,d]
        native(a,8,"broadcast",name+"-ag-broadcast")

    c,d,a = groups["dev"]
    # 同一个 MCP 进程交错处理两个线程的请求，各次调用携带自己的线程元数据。
    concurrent_requests = []
    for i, (name, (thread, target, _)) in enumerate(groups.items(), 1):
        marker = name + "-concurrent"
        expected[marker] = [target]
        concurrent_requests.append({"jsonrpc":"2.0","id":i,"method":"tools/call","params":{
            "name":"magi_ask_dsh","arguments":{"question":marker},"_meta":{"codex/threadId":thread}}})
    responses = run("node",repo/"lib/mcp-server.mjs",
                    stdin="".join(json.dumps(req)+"\n" for req in concurrent_requests))
    assert sorted(json.loads(line)["id"] for line in responses.splitlines()) == [1,2]
    assert all(not json.loads(line)["result"].get("isError") for line in responses.splitlines())
    outsider = str(uuid.uuid4())
    assert "默认仅限本组" in mcp(outsider,"magi_ask_dsh",{"project":project,"question":"outside-ask"},True)
    other_c, other_d, other_a = groups["debug"]
    for args in [{"to":"antigravity/"+other_a}, {"to":"antigravity/"+other_a,"crossGroup":"dev"}]:
        mcp(c,"magi_message",dict(args,text="blocked"),True)
    mcp(c,"magi_ask_dsh",{"project":project,"session":other_d,"question":"blocked"},True)
    expected["cross-ask"] = [other_d]
    mcp(c,"magi_ask_dsh",{"crossGroup":"debug","question":"cross-ask"})
    native(a,10,"send","codex/"+other_c,"native-blocked",reject=True)
    denied = subprocess.run(["node",repo/"lib/message.mjs","send","antigravity/"+other_a,"cli-blocked"],
                            env={**env,"DSH_SESSION_ID":d},capture_output=True,encoding="utf8",timeout=10)
    assert denied.returncode and "默认仅限本组" in denied.stderr
    expected["cross-native"] = [other_c]
    native(a,12,"send-cross","debug","codex/"+other_c,"cross-native")
    expected["cross-send"] = [other_a]
    envelope = json.loads(mcp(c,"magi_message",{"crossGroup":"debug","to":"antigravity/"+other_a,"text":"cross-send"}))
    mcp(other_c,"magi_message",{"replyTo":envelope["id"],"text":"wrong-owner"},True)
    expected["cross-reply"] = [c]
    native(other_a,16,"reply",envelope["id"],"cross-reply")
    mcp(c,"magi_message",{"to":"antigravity/"+other_a,"text":"blocked-again"},True)
    expected["cross-cli"] = [other_a]
    run("node",repo/"lib/message.mjs","send-cross","debug","antigravity/"+other_a,"cross-cli",extra={"DSH_SESSION_ID":d})
    assert "默认仅限本组" in mcp(c,"magi_message",{"to":"antigravity/"+other_a,"text":"blocked"},True)

    assert "没有登记" in mcp(outsider,"magi_message",{"broadcast":True,"text":"outside"},True)
    save(magi/"groups/overlap.json",json.loads(next(iter(originals.values()))))
    for tool, args in [("magi_ask_dsh",{"question":"ambiguous"}),("magi_message",{"broadcast":True,"text":"ambiguous"})]:
        assert "多个三方组" in mcp(c,tool,args,True)
    expected["named-broadcast"] = [d,a]
    mcp(c,"magi_message",{"group":"dev","text":"named-broadcast"})
    seen = Counter()
    for path in inbox.iterdir():
        for line in path.read_text(encoding="utf8").splitlines():
            lines = json.loads(line).splitlines()
            [marker] = [key for key in expected if key in lines]
            seen[(marker,path.name)] += 1
    assert seen == Counter((key,target) for key,targets in expected.items() for target in targets), seen
    assert all(path.read_bytes() == saved for path,saved in originals.items())
    host.shutdown()
    host.server_close()
    print(f"核验 {sum(seen.values())} 条入站，{len(list(inbox.iterdir()))} 个测试收件箱。证据 {home}")


if __name__ == "__main__":
    main()
