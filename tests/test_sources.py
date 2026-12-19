"""Local session provenance survives import, revalidation and export."""
import json
import runpy
import sqlite3
from pathlib import Path

engine = runpy.run_path(str(Path(__file__).resolve().parents[1] / "migration/boot.py"))
check = engine["session_policy"]
db = sqlite3.connect(":memory:")
db.execute("CREATE TABLE state_meta (key TEXT PRIMARY KEY, value TEXT)")
tables = {"state_meta"}


def fixture(source):
    return dict(principal_id="uid:1000", profile_id="/opt/data",
                entry=dict(yolo=True, resume_pending=True),
                policy=dict(source=source, platform={"gui": "desktop", "acp": "acp", "tui": "tui"}.get(str(source), "cli"),
                            credential_ref="drop", config_json="unsafe",
                            toolsets=["terminal", "unknown"], terminal_json="local"))


def insert(label, data):
    db.execute("INSERT INTO state_meta VALUES (?,?)",
               ("gateway.local_policy.v1:" + label, json.dumps(data)))


labels = ("cli", "oneshot", "tool", "tui", "gui", "acp", "local")
for label in labels:
    insert(label, fixture(label))
check(db, tables, True)
check(db, tables, False)
for key, value in db.execute("SELECT key, value FROM state_meta"):
    record = json.loads(value)
    policy = record["policy"]
    assert key.split(":")[-1] == policy["source"] == json.loads(policy["request_json"])["source"]
    assert not any(record["entry"].values())
    assert policy["credential_ref"] is None and policy["config_json"] == "{}"
    assert policy["toolsets"] == ["terminal"]
    assert json.loads(policy["terminal_json"])["TERMINAL_ENV"] == "ssh"
for label in ("not-a-local-source", None, ["cli"], "invalid-pair"):
    bad = fixture(label)
    if label == "invalid-pair":
        bad["policy"].update(source="oneshot", platform="desktop")
    insert("bad", bad)
    try:
        check(db, tables, True)
    except engine["PreflightError"] as exc:
        assert exc.details["reason"] == "unsupported-session-source"
        assert "not-a-local-source" not in str(exc.details)
    else:
        raise AssertionError("unsupported source accepted")
    db.execute("DELETE FROM state_meta WHERE key='gateway.local_policy.v1:bad'")
insert("foreign", dict(fixture("oneshot"), principal_id="uid:0"))
try:
    check(db, tables, True)
except ValueError as exc:
    assert str(exc) == "different profile owner"
else:
    raise AssertionError("foreign owner accepted")
db.close()
print("PASS local labels, sanitized policy, unknown sources and owner isolation")
