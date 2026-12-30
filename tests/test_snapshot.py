"""Synthetic boundary and retry checks for cross-app import."""
import json
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path("migration").resolve()))
import boot
import recovery
import snapshot as s

for app in ("hermes", "oc"):
    root, db = ("home", "state.db") if app == "hermes" else ("config", boot.AGENT_DB)
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        boot.volume = base / "volume"
        boot.inbox = box = base / "inbox"
        boot.live, boot.previous, boot.archive = (boot.volume / x for x in ("live", "previous", "rolled-back"))
        box.mkdir()
        boot.live.mkdir(parents=True)
        f = box / ("snapshot-" + "a"*32 + ".zip")
        with zipfile.ZipFile(f, "w") as z:
            for name in [db, db+"-wal", ".env", "workspace/user.csv", "cache/test", "workspace/node_modules/library",
                         "skills/test/SKILL.md", "attachments/input.csv" if app == "hermes" else "media/inbound/input.csv"]:
                z.writestr(root+"/"+name, b"sample")
        dest = base / "new"
        dest.mkdir()
        s.extract(f, dest, root, db)
        assert len(list(p for p in dest.rglob("*") if p.is_file())) == 6
        assert not (dest/"cache").exists() and not (dest/"workspace/node_modules").exists()
        with zipfile.ZipFile(f, "a") as z:
            z.writestr(root+"/cache/../oops", b"x")
        try:
            s.extract(f, dest, root, db)
        except ValueError as e:
            assert str(e) == "unsafe-path"
        else:
            raise AssertionError("unsafe entry")
        assert s.diagnostic(ValueError("private")) == {"reason":"invalid-input"}
        (boot.live / ("config.yaml" if app == "hermes" else "openclaw.json")).write_text("{}")
        def manual():
            try:
                recovery.retry(boot.volume, box, app)
            except ValueError:
                pass
        result = box/"result.json"
        boot.report("REJECTED", phase="cross-app", reason="ValueError")
        original = result.read_bytes()
        manual()
        assert result.read_bytes() == original
        (box/("invalid-" + "b"*32)).write_text("a"*32)
        for block in (boot.previous, boot.archive, boot.live/".offline-id", box/"import.request",
                      box/"import-receipt.json", box/"backup", box/"restore-test", box/"rollback-test",
                      boot.volume/"rejected", boot.volume/".restore-transaction.json"):
            block.touch()
            manual()
            assert result.read_bytes() == original
            block.unlink()
        manual()
        manual()
        assert json.loads(result.read_text())["status"] == "FRESH"
        assert next(box.glob("rejection-*")).read_bytes() == original
        assert f.exists() and not (box/"import.request").exists()
    boot.capacity("migration",5*1024**3,100000)
    for maximum in (s.ZIP_ENTRIES,s.ZIP_BYTES,s.DIRECTORY_BYTES):
        s.bound("limit", maximum, maximum)
        try:
            s.bound("limit", maximum+1, maximum)
        except boot.PreflightError as ex:
            assert ex.details["limit"] == maximum
        else:
            raise AssertionError("limit")
    print("PASS", app)
