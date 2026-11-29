"""为当前 Windows 用户安装 MAGI 的 Antigravity Sidecar、工具钩子与本地路由。"""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import sys
import uuid


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf8")


def existing(path):
    return json.loads(path.read_text("utf-8-sig")) if path.exists() else {}


def install(home, node, server, sessions):
    package = Path(__file__).resolve().parents[1]
    version = json.loads((package / "package.json").read_bytes())["version"]
    magi = home / ".magi"
    runtime = magi / "runtime" / ("windows-native-" + version)
    lib = runtime / "lib"
    config = home / ".gemini/config"
    hooks_path = config / "hooks.json"
    router_path = config / "sidecars/magi-windows-router/sidecar.json"
    address_path = magi / "antigravity-windows.json"
    python = str(Path(sys.executable).resolve(strict=True))
    transport = str(lib / "win-transport.py")
    hook = str(lib / "win-hook.py")
    paths = {"python": python, "node": str(node), "language_server": str(server)}
    changes = {
        runtime / "package.json": encode({"name": "magi", "version": version, "type": "module", "private": True}),
        runtime / "native-paths.json": encode(paths),
    }
    for name in ("message.mjs", "session-binding.mjs", "session-group.mjs", "codex-desktop-delivery.mjs", "home.mjs"):
        changes[lib / name] = (package / "lib" / name).read_bytes()
    for name in ("win-transport.py", "win-hook.py", "win-send.py", "antigravity-outbox.py", "antigravity_provenance.py"):
        changes[lib / name] = (package / "tools/windows-native" / name).read_bytes()
    key = runtime / "pipe.key"
    if not key.exists():
        changes[key] = secrets.token_bytes(32)
    elif len(key.read_bytes()) != 32:
        raise ValueError("现有管道密钥长度异常")
    hooks = existing(hooks_path)
    hooks["MAGI Windows 用户级发件"] = {"PostToolUse": [{"matcher": "run_command", "hooks": [
        {"type": "command", "command": f'"{python}" "{hook}"', "timeout": 5}]}]}
    router = existing(router_path)
    router.update(command=python, args=[transport], restart_policy="always", display_name="MAGI Windows 会话路由")
    address = existing(address_path)
    members = address.get("sessions", [])
    if not isinstance(members, list) or not all(isinstance(s, str) for s in members):
        raise ValueError("现有会话登记格式异常")
    address.update(python=python, transport=transport, helper=(lib / "win-send.py").as_posix(),
                   sessions=list(dict.fromkeys([*members, *sessions])))
    for path, obj in [(hooks_path, hooks), (router_path, router), (address_path, address)]:
        changes[path] = encode(obj)
    for path in changes:
        if path.resolve() != path or not path.is_relative_to(home) or (path.exists() and not path.is_file()):
            raise ValueError(f"目标路径异常：{path}")
    previous = {p: p.read_bytes() if p.exists() else None for p in changes}
    changed = [p for p in changes if previous[p] != changes[p]]
    saved = [p for p in changed if previous[p] is not None]
    if saved:
        backup = magi / "rollback" / ("windows-native-" + uuid.uuid4().hex)
        for p in saved:
            dest = backup / p.relative_to(home)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as f:
                f.write(previous[p])
            if dest.read_bytes() != previous[p]:
                raise OSError("备份校验失败")
        print("备份目录", backup)
    for p in changed:
        p.parent.mkdir(parents=True, exist_ok=True)
        if previous[p] is not None and p.read_bytes() != previous[p]:
            raise RuntimeError(f"文件在安装期间发生变化：{p}")
        with p.open("xb" if previous[p] is None else "wb") as f:
            f.write(changes[p])
        if p.read_bytes() != changes[p]:
            raise OSError(f"写入校验失败：{p}")
    print(f"MAGI {version}，变更 {len(changed)} 个文件，已登记 {len(address['sessions'])} 个会话。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", type=Path, default=shutil.which("node"))
    parser.add_argument("--language-server", type=Path,
                        default=Path(os.environ.get("LOCALAPPDATA", ".")) / "Programs/antigravity/resources/bin/language_server.exe")
    parser.add_argument("--session", action="append", type=uuid.UUID, default=[])
    args = parser.parse_args()
    if sys.platform != "win32" or not args.node:
        parser.error("需要 Windows、Python 3.10+ 和 Node.js")
    for exe, name in [(args.node, "node.exe"), (args.language_server, "language_server.exe")]:
        if not exe.is_file() or exe.name.lower() != name:
            parser.error(f"请指定本机 {name} 的实际路径")
    install(Path.home().resolve(), args.node.resolve(), args.language_server.resolve(), [str(s) for s in args.session])


if __name__ == "__main__":
    main()
