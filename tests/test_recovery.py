"""Exercise the real receive/activate boundary, including a replacement Pod."""
import io, contextlib, json, tempfile, os
from pathlib import Path as P
from unittest.mock import patch

src = P("migration/boot.py").read_text()
for app in ("oc", "hermes"):
    for edge in ("clean", "prepared", "saved", "promoted", "receipt", "consumed"):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            root = P(tmp)
            old, vol, box, scratch = [root / n for n in ("old", "volume", "inbox", "scratch")]
            for path in (old, vol, box, scratch, old / "workspace"):
                path.mkdir()
            seed = root / "seed"
            seed.write_text("{}")
            live = vol / "live"
            def load():
                g = {"__name__": "test"}
                exec(src, g)
                g.update(legacy=old, volume=vol, inbox=box, scratch=scratch, live=live,
                         archive=vol/"rolled-back", previous=vol/"previous",
                         P=lambda s:seed if str(s)=="/boot/seed" else P(s))
                return g
            g = load()
            def run():
                g["receive"](app)
                g["activate"](app)
            db = old / (g["AGENT_DB"] if app == "oc" else "state.db")
            db.parent.mkdir(exist_ok=True, parents=True)
            (old/("openclaw.json" if app == "oc" else "config.yaml")).write_text("{}")
            (old/"workspace/a").write_text("A")
            wal = P(str(db)+"-wal")
            wal.write_text("orphan")
            try:
                run()
            except g["PreflightError"] as ex:
                assert ex.details["reason"]=="orphan-wal"
            else:
                raise AssertionError("orphaned history accepted")
            wal.unlink()
            run()
            r = json.loads((box/"result.json").read_text())
            assert r["historyStatus"]=="NO_DATABASE" and not any(r["history"].values())
            assert not db.exists() and not (live/db.relative_to(old)).exists()
            import shutil
            shutil.rmtree(live/".transfer")
            (live/".verified").write_text("ok")
            (box/"backup").write_text("backup")
            run()
            h=json.loads((box/"backup.json").read_text())["sha256"]
            request=box/("restore-"+h)
            marker=live/"workspace/a"
            receipt=box/"restore.json"
            journal=vol/".restore-transaction.json"
            marker.write_text("B")
            request.write_text("restore "+h)
            run()
            first=json.loads(receipt.read_text())
            assert marker.read_text()=="A"
            marker.write_text("C")
            request.write_text("restore "+h)
            g["receive"](app)
            original=g["sync_dir"]
            def sync(path):
                original(path)
                if not journal.exists():return
                tx=json.loads(journal.read_text())
                stage=vol/(".restore-"+tx["operation"])
                done=json.loads(receipt.read_text())["operation"]!=first["operation"]
                if {"prepared":stage.exists() and live.exists(),
                    "saved":not live.exists(),
                    "promoted":not stage.exists() and live.exists() and not done,
                    "receipt":done and request.exists(),
                    "consumed":done and not request.exists()}.get(edge):
                    raise InterruptedError(edge)
            g["sync_dir"]=sync
            try:g["activate"](app)
            except InterruptedError:
                assert edge!="clean"
                g=load()
                (scratch/"action").unlink(missing_ok=True)
                run()
            else:assert edge=="clean"
            second=json.loads(receipt.read_text())
            assert second["operation"]!=first["operation"]
            assert not request.exists() and not journal.exists()
            assert marker.read_text()=="A"
            assert [ (vol/x["saved"]/"workspace/a").read_text() for x in (first,second)]==["B","C"]
            assert len(list(vol.glob("before-restore-*")))==2
            assert not list(vol.glob(".restore-*"))
            run()
            assert marker.read_text()=="A" and json.loads(receipt.read_text())==second
    for area in ("backup", "migration"):
        size_limit, count_limit = (12*1024**3,250000) if area == "backup" else (5*1024**3,100000)
        for size,count,reason in ((size_limit+1,1,"profile-size-limit"),(0,count_limit+1,"profile-file-limit")):
            try:g["capacity"](area,size,count)
            except g["PreflightError"] as ex:
                assert ex.details["reason"]==reason and ex.details["action"]
            else:raise AssertionError("limit not enforced")
    print("PASS repeated restore, five interruption points, orphan WAL, no history and limits",app)
