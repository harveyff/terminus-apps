"""Exercise recovery across every rename and test disk, names and cache quotas."""
from pathlib import Path
import json
import os
import stat
import sys
import tempfile
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path("migration").resolve()))
import boot
import recovery as r
import snapshot as s

token, code = "a"*32, "b"*64
for app in ("hermes", "oc"):
    cfg = "config.yaml" if app == "hermes" else "openclaw.json"
    for cut in range(1, 10):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            box = base / "inbox"
            bad = base / ("rejected" if cut % 2 else "live")
            prev = base / "previous"
            for p in (box, bad, prev):
                p.mkdir()
            (bad / ".offline-id").write_text(code)
            (bad / ".migration.json").write_text(json.dumps(dict(id=code)))
            (bad / ".validating").touch()
            (prev / cfg).write_text("valid")
            (box / "import.request").write_text(token)
            (box / "import-receipt.json").write_text(json.dumps(dict(request=token, id=code)))
            (box / ("rollback-" + code)).write_text("rollback " + code)
            (box / "result.json").write_text(json.dumps(dict(id=code, phase="native",
                status="REJECTED", reason="TimeoutError")))
            state = []
            def crash(p):
                state.append(p)
                if len(state) == cut:
                    raise InterruptedError()
            with patch.object(r, "sync", crash):
                try:
                    r.recover(base, box, app)
                except InterruptedError:
                    pass
            r.recover(base, box, app)
            r.recover(base, box, app)
            assert (base / "live" / cfg).read_text() == "valid"
            assert (base / ("failed-" + token) / ".offline-id").read_text() == code
            assert not (box / "import.request").exists()
            report = json.loads((box / "result.json").read_text())
            assert report["failedReason"] == "TimeoutError"
            assert json.loads((box / report["record"]).read_text())["reason"] == "TimeoutError"
            assert report["recovery"] == "previous-restored"
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        box = base / "inbox"
        box.mkdir()
        (base / "live").mkdir()
        (base / "live" / cfg).write_text("{}")
        (box / ("invalid-" + "c"*32)).write_text(token)
        (box / "result.json").write_text(json.dumps(dict(status="REJECTED", phase="cross-app")))
        (box / "import-receipt.json").write_text(json.dumps(dict(request=token, id=code)))
        r.retry(base, box, app)
        assert not (box / "import-receipt.json").exists()
        assert json.loads((box / "result.json").read_text())["status"] == "FRESH"
        boot.volume = base
        dest = base / "out"
        dest.mkdir()
        folder, db = ("home", "state.db") if app == "hermes" else ("config", boot.AGENT_DB)
        zpath = box / "input.zip"
        with zipfile.ZipFile(zpath, "w") as z:
            z.writestr(folder + "/" + db, b"qa")
            entry = zipfile.ZipInfo(folder + "/cache/socket")
            entry.external_attr = stat.S_IFSOCK << 16
            z.writestr(entry, b"")
            z.writestr(folder + r"/cache/unit\x2d.txt", b"x")
            for f in ("notes 10:30.md", "aux.txt", "end /file", "cafe\u0301"):
                z.writestr(folder + "/workspace/" + f, b"x")
        s.extract(zpath, dest, folder, db)
        assert (dest / "workspace/notes 10:30.md").read_bytes() == b"x"
        with zipfile.ZipFile(zpath, "a") as z:
            for i in range(2):
                z.writestr(folder + "/workspace/bad\n" + str(i), b"x")
        try:
            s.extract(zpath, dest, folder, db)
        except boot.PreflightError as e:
            assert s.diagnostic(e)["invalidFiles"] == 2
        else:
            raise AssertionError("unsafe names accepted")
    print("PASS recovery, interrupted renames, deleted ZIP, stale receipt, filenames and socket", app)

g = 1024**3
scratch, volume = s.requirements(g, 0, g, g)
assert scratch == 4*g + s.RESERVE and volume == 2*g + s.RESERVE
with patch("shutil.disk_usage") as usage:
    usage.return_value.free = scratch
    boot.space(None, scratch, "import")
    try:
        boot.space(None, scratch+1, "import")
    except boot.PreflightError as e:
        assert e.details["reason"] == "insufficient-space"
    else:
        raise AssertionError("low space accepted")
if os.environ.get("STRESS"):
    with tempfile.TemporaryDirectory() as td:
        base = boot.volume = Path(td)
        zpath = base / "stress.zip"
        with zipfile.ZipFile(zpath, "w") as z:
            z.writestr("home/state.db", b"qa")
            for i in range(200002):
                z.writestr("home/workspace/node_modules/lib/" + str(i), b"")
        del z
        s.extract(zpath, base, "home", "state.db")
        assert not (base / "workspace").exists()
    print("PASS cache above 200,000 entries")
