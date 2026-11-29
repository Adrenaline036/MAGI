
import json, os, subprocess, sys, uuid
from multiprocessing.connection import Client, Listener
from pathlib import Path

root = Path(__file__).resolve().parents[1]
pipe = r"\\.\pipe\magi-antigravity-windows"
key = (root / "pipe.key").read_bytes()
app = Path(json.loads((root / "native-paths.json").read_text(encoding="utf8"))["language_server"])

def process(raw):
    data = json.loads(raw)
    cid = data["session"]
    body = data["body"]
    if str(uuid.UUID(cid)) != cid or not isinstance(body, str) or not 0 < len(body.encode()) <= 65536:
        raise ValueError("会话或正文无效")
    command = subprocess.run([str(app), "agentapi", "send-message", cid, body],
                             capture_output=True, timeout=25, creationflags=subprocess.CREATE_NO_WINDOW)
    response = json.loads(command.stdout)
    return {"accepted": command.returncode == 0 and bool(response.get("response")) and not response.get("error")}

if sys.argv[1:] == ["client"]:
    with Client(pipe, family="AF_PIPE", authkey=key) as conn:
        conn.send_bytes(sys.stdin.buffer.read(131073))
        print(conn.recv_bytes(4096).decode())
else:
    if not os.environ.get("ANTIGRAVITY_LS_ADDRESS"):
        raise RuntimeError("需要 Antigravity Sidecar 宿主环境")
    with Listener(pipe, family="AF_PIPE", authkey=key) as server:
        while True:
            try:
                with server.accept() as conn:
                    reply = {"accepted": False}
                    try:
                        reply = process(conn.recv_bytes(131072))
                    except (OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired):
                        pass
                    conn.send_bytes(json.dumps(reply).encode())
            except (OSError, EOFError, __import__("multiprocessing").AuthenticationError):
                continue
