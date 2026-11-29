"""从已安装的 MAGI 包验证 Windows 发件、来源校验和回执。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread


def main():
    package = Path(sys.argv[1]).resolve(strict=True)
    home = Path(tempfile.mkdtemp(prefix="magi-native-"))
    env = {**os.environ, "USERPROFILE": str(home), "HOME": str(home),
           "DSH_HOME": str(home / ".dsh"), "PYTHONUTF8": "1"}
    session = str(uuid.uuid4())
    target = "session-" + str(uuid.uuid4())
    messages = []

    class Host(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == "/ask"
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            messages.append(payload)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"ok": True, "session_id": target}).encode())

        def log_message(self, *args):
            pass

    host = ThreadingHTTPServer(("127.0.0.1", 0), Host)
    Thread(target=host.serve_forever, daemon=True).start()
    (home / ".dsh").mkdir()
    (home / ".dsh/magi.json").write_text(json.dumps({"port": host.server_port, "token": uuid.uuid4().hex}))
    script = package / "tools/setup-antigravity-windows.py"
    hooks = home / ".gemini/config/hooks.json"
    hooks.parent.mkdir(parents=True)
    hooks.write_text('{"existing":{}}')
    install = [sys.executable, str(script), "--session", session]
    subprocess.run(install, env=env, check=True)
    cfg = json.loads((home / ".magi/antigravity-windows.json").read_bytes())
    helper = Path(cfg["helper"])
    assert cfg["sessions"] == [session] and "existing" in json.loads(hooks.read_bytes())
    key = helper.parents[1] / "pipe.key"
    secret = key.read_bytes()
    subprocess.run(install, env=env, check=True)
    assert len(secret) == 32 and key.read_bytes() == secret
    logs = home / ".gemini/antigravity/brain" / session / ".system_generated/logs"
    logs.mkdir(parents=True)
    text = "第一行\n; | <正文> " + "长正文" * 500
    args = ["send", "dsh/" + target, text, str(home)]

    def python(path, *args, stdin=None):
        return subprocess.check_output([sys.executable, str(path), *args], env=env,
                                       input=stdin, encoding="utf8").strip()

    def send(step, mismatch):
        output = python(helper, *args)
        ticket = output.splitlines()[-1].split()[-1]
        command = "python " + " ".join("'" + item.replace("'", "''") + "'" for item in [helper.as_posix(), *args])
        calls = [{"name": "run_command", "args": {"CommandLine": command}}]
        call = {"step_index": step-1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "tool_calls": calls}
        result = {"step_index": step, "source": "MODEL", "type": "GENERIC", "status": "DONE",
                  "content": "Command exited with code 0.\nCommand output:\n" + output}
        for name, rows in [
            ("transcript.jsonl", [dict(call, truncated_fields=["tool_calls"], tool_calls=[]), result]),
            ("transcript_full.jsonl", [call, result]),
        ]:
            with (logs / name).open("a", encoding="utf8") as stream:
                for row in rows:
                    stream.write(json.dumps(row) + "\n")
        event = {"conversationId": session, "stepIdx": step,
                 "toolCall": {"name": "run_command", "args": {"CommandLine": command.replace("第一行", "另一个正文") if mismatch else command}}}
        python(helper.with_name("win-hook.py"), stdin=json.dumps(event))
        until = time.monotonic() + 20
        while time.monotonic() < until:
            status = json.loads(python(helper, "status", ticket))
            if status["status"] != "pending":
                return status
            time.sleep(.1)
        raise AssertionError("回执未完成")

    try:
        assert send(4, False)["status"] == "accepted"
        assert len(messages) == 1 and text in messages[0]["question"]
        assert send(8, True)["status"] == "unconfirmed"
        assert len(messages) == 1
    finally:
        host.shutdown()
        host.server_close()
    print("通过：安装、保留配置、重复安装、完整日志、多行正文和失败回执")


if __name__ == "__main__":
    main()
