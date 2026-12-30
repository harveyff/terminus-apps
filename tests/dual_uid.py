"""Use distinct receive and validator containers with one ephemeral test volume."""
from pathlib import Path
import json
import os
import sys
if len(sys.argv) == 1:
    print("SKIP dual UID handoff (requires two containers, see README)")
    raise SystemExit()
assert sys.argv[1] in ("receive", "validate")
sys.path.insert(0, "/checks/migration")
import recovery as r

token, code = "3"*32, "4"*64
for failure in ("cross-app", "native"):
    box = Path("/tmp") / failure
    if sys.argv[1] == "receive":
        assert os.getuid() == 1000 and os.getgid() == 10000
        box.mkdir(mode=0o770)
        box.chmod(0o770)
        req = box / ("invalid-" + "d"*32 if failure == "cross-app" else "import.request")
        r.save(req, token)
        assert req.stat().st_mode & 0o777 == 0o600
        r.save(box / "result.json", json.dumps(dict(status="REJECTED", phase=failure,
               reason="TimeoutError", id=code)), 0o644)
        r.save(box / "import-receipt.json", json.dumps(dict(id=code, request=token)), 0o640)
        r.share_handoff(box)
        assert req.stat().st_mode & 0o777 == 0o640
    else:
        assert os.getuid() == 10000 and os.getgid() == 10000
        base = box / "state"
        base.mkdir()
        prev = base / ("live" if failure == "cross-app" else "previous")
        prev.mkdir()
        (prev / "config.yaml").write_text("{}")
        if failure == "cross-app":
            r.retry(base, box, "hermes")
        else:
            rejected = base / "rejected"
            rejected.mkdir()
            (rejected / ".offline-id").write_text(code)
            (rejected / ".migration.json").write_text(json.dumps(dict(id=code)))
            r.recover(base, box, "hermes")
        out = json.loads(r.read(box / "result.json"))
        assert out["status"] == "FRESH"
        assert (base / "live/config.yaml").read_text() == "{}"
        assert json.loads(r.read(box / out["record"]))["reason"] == "TimeoutError"
        print("PASS 0600 => 0640 and evidence retained", failure)
