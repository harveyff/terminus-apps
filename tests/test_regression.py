"""Regression coverage for rejected requests, rejoining an import and local grants."""
import contextlib
import io
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch
from collections import Counter

boot = Path("migration/boot.py").read_text()
for app in ("oc", "hermes"):
    for interruption in ("none", "saved", "archived", "seeded"):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            d = Path(tmp)
            box, vol, scratch, old = (d / n for n in ("requests", "volume", "scratch", "legacy"))
            for p in (box, vol, scratch, old):
                p.mkdir()
            seed = d / "seed"
            seed.write_text("{}")
            live, previous, archive = (vol / n for n in ("live", "previous", "rolled-back"))
            g = {"__name__": "test"}
            exec(boot, g)
            g.update(volume=vol, legacy=old, scratch=scratch, inbox=box, live=live,
                     previous=previous, archive=archive,
                     P=lambda s: seed if str(s)=="/boot/seed" else Path(s))
            code = "a" * 64
            for p in (live, previous):
                g["seed"](app, p)
            (live / ".offline-id").write_text(code)
            (live / ".verified").write_text("ok")
            (live / ".migration.json").write_text(json.dumps(dict(id=code)))
            marker = live / "workspace/demo"
            marker.write_text("original")
            def start(name=None, content=None):
                if name:
                    (box / name).write_text(content or name.replace("-", " ", 1))
                g["dispatch"](app, "receive")
                g["dispatch"](app, "activate")
                command = scratch / "action"
                if command.exists() and command.read_text().startswith("rollback-"):
                    (box / command.read_text()).unlink(missing_ok=True)
            def get(name):
                return json.loads((box / (name+".json")).read_text())
            start("backup")
            h = get("backup")["sha256"]
            req = "restore-" + h
            for name, body in [("restore-typo", None), ("restore-"+"f"*64, None),
                               ("rollback-"+"b"*64, None), ("rollback-"+code,"bad")]:
                start(name, body)
                assert get("request-error")["status"] == "REJECTED"
                assert not (box/name).exists() and marker.read_text()=="original"
                start()
            (box/"backup").write_text("backup")
            start(req)
            assert not (box/"backup").exists() and not (box/req).exists()
            assert get("request-error")["requests"] == ["backup","restore"]
            marker.write_text("later")
            start("rollback-"+code)
            marker.write_text("clean")
            (archive/".offline-id").write_text("c"*64)
            start(req)
            assert get("request-error")["reason"]=="wrong profile generation"
            assert marker.read_text()=="clean" and not (box/req).exists()
            (archive/".offline-id").write_text(code)
            sync = g["sync_dir"]
            def fail(path):
                sync(path)
                if not (vol/".restore-transaction.json").exists():
                    return
                if ((interruption=="saved" and not live.exists()) or
                    (interruption=="archived" and not archive.exists() and not previous.exists()) or
                    (interruption=="seeded" and previous.exists())):
                    raise InterruptedError(interruption)
            g["sync_dir"] = fail
            try:
                start(req)
                assert interruption=="none"
            except InterruptedError:
                assert interruption!="none"
                g["sync_dir"]=sync
                start()
            assert marker.read_text()=="original" and not archive.exists()
            assert get("restore")["status"]=="RESTORED"
            for field, expected in (("retained","later"),("saved","clean")):
                assert (vol / get("restore")[field] / "workspace/demo").read_text()==expected
            start("rollback-"+code)
            assert get("result")["status"]=="ROLLED_BACK" and not marker.exists()
            start(req)
            assert marker.read_text()=="original"
    print("PASS quarantine, mismatched identity, restore after undo and three interruptions",app)

s = {}
exec(Path("migration/shared.py").read_text(),s)
for name, token in (("telegram","1234567:"+"x"*34),("discord","x"*20+".abcde."+"a"*30)):
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        local = name.upper()+"_ALLOWED_USERS"
        for key in (local,"GATEWAY_ALLOWED_USERS"):
            (d/".env").write_text(name.upper()+"_BOT_TOKEN="+token+"\n"+key+"=12345\n")
            for flag, managed, enabled, persisted in (("", "", True, True), ("false","",True,True),
                    ("0","",True,True), ("true","",False,False), ("false","12345",True,False),
                    ("false","2468",False,False)):
                vals, cfg, review = [], {}, []
                with patch.dict(os.environ,{"MIGRATE_GATEWAY_ALLOW_ALL_USERS":flag,
                                            "MIGRATE_"+key:managed},clear=True):
                    s["channels"](cfg,[{}],s["environment"](d/".env"),Counter(),
                                  False,{},d,review,vals)
                assert cfg["platforms"][name]["enabled"] is enabled
                assert (local+"=12345\n" in vals) is persisted
                assert bool(review) is not enabled
items=[dict(kind="job",id="daily",reason="paused",message="secret"),
       dict(kind="skill",reason="conflict",path=".migration-review/skills/tool"),
       dict(kind="job",id="secret-key",reason="unsupported")]
public=s["public_review"](items)
assert len(public)==3 and public[1]["reference"]=="tool" and "secret" not in json.dumps(public)
print("PASS 24 Hermes grant combinations and redacted jobs and skills")
