import json
import sys
import time
import uuid
from pathlib import Path

sys.dont_write_bytecode = True
from antigravity_provenance import digest, failure_ticket, global_request

outbox = Path(__file__).resolve().parents[1] / "outbox"
receipts = outbox / "receipts"


def status(ticket):
    result = receipts / (ticket + ".result")
    if result.is_file():
        return json.loads(result.read_text(encoding="utf8"))
    # Older releases saved only the internal failure; match its host-issued step.
    for record in outbox.glob("*.result"):
        try:
            data = json.loads(record.read_text(encoding="utf8"))
            if data.get("status") not in ("unconfirmed", "rejected"):
                continue
            proof = data.get("proof")
            if proof is None:
                proof = json.loads(record.with_suffix(".json").read_text(encoding="utf8"))["proof"]
            key = str(uuid.uuid5(uuid.NAMESPACE_URL, "magi:" + proof["session"] + ":" + str(proof["step"])))
            if record.stem == key and failure_ticket(proof) == ticket:
                return {"status":data["status"], "detail":data.get("detail", data.get("reason", "核验失败"))}
        except (OSError, ValueError, TypeError, KeyError):
            continue
    issued = receipts / (ticket + ".issued")
    if issued.exists() and time.time() - issued.stat().st_mtime < 120:
        return {"status":"pending"}
    return {"status":"unconfirmed", "detail":"未找到该编号的最终回执；请核对宿主钩子和目标入站记录"}


args = sys.argv[1:]
if len(args) == 2 and args[0] == "status":
    print(json.dumps(status(str(uuid.UUID(args[1]))), ensure_ascii=False))
else:
    signature = digest(global_request(args))
    receipts.mkdir(parents=True, exist_ok=True)
    ticket = str(uuid.uuid4())
    (receipts / (ticket + ".issued")).touch(exist_ok=False)
    print(signature)
    print("MAGI-RECEIPT", ticket)
