"""Offline Hermes retry, queue isolation and rollback on a synthetic snapshot."""
import contextlib
import json
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path("migration").resolve()))
import boot
import recovery
import snapshot


def receipt(source):
    import hashlib
    cron = source == "cron"
    owner = "cron-owner" if cron else "uid:1000"
    rid = "cron:daily:abc" if cron else "kanban:board:task:run"
    identity = json.dumps(["/opt/data", owner, rid], separators=(",", ":"))
    sid = "local-" + hashlib.sha256(identity.encode()).hexdigest()
    request = (dict(cron_job=dict(id="daily", name="Daily", prompt="private payload"),
                    request_id=rid, extra_prompt=None)
               if cron else dict(source="kanban", board="board", task_id="task", run_id="run", cwd="/old"))
    return dict(profile_id="/opt/data", principal_id=owner, session_id=sid, request_id=rid,
                route="local:" + sid, entry=dict(session_id=sid, yolo=True, resume_pending=True),
                policy=dict(source=source, platform="cron" if cron else "cli", safe_mode=True,
                            toolsets=["terminal", "kanban"], credential_ref="drop",
                            kanban_json='{"accept_hooks":true}' if not cron else None,
                            request_json=json.dumps(request)))


def insert_receipt(c, record):
    c.execute("INSERT INTO state_meta VALUES (?,?)",
              ("gateway.local_policy.v1:" + record["session_id"], json.dumps(record)))


def fixture(path):
    with contextlib.closing(sqlite3.connect(path)) as c:
        c.executescript("""
            CREATE TABLE sessions(id TEXT PRIMARY KEY);
            INSERT INTO sessions VALUES ('chat');
            CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT REFERENCES sessions(id), content TEXT);
            INSERT INTO messages VALUES (7, 'chat', 'keep this message');
            CREATE TABLE state_meta(key TEXT PRIMARY KEY, value TEXT);
            INSERT INTO state_meta VALUES
                ('loop:chat','{"status":"active","prompt":"prompt A","interval_seconds":30,"awaiting_response":true,"queued_turn":"old"}'),
                ('heartbeat:chat','{"status":"active","prompt":"prompt B","interval_seconds":60}'),
                ('goal:chat','{"status":"active","goal":"goal C","waiting_on_pid":22,"waiting_until":456}'),
                ('loop:old','{"prompt":"old default"}'),
                ('goal:done','{"status":"done"}'),
                ('heartbeat:paused','{"status":"paused"}'),
                ('loop:cleared','{"status":"cleared"}'),
                ('other:key','not JSON');
            CREATE TABLE session_admissions(admission_id TEXT PRIMARY KEY, status, outcome, payload_json);
            INSERT INTO session_admissions VALUES
                ('local','queued',NULL,'local input'),('api','queued',NULL,'api input'),
                ('channel','queued',NULL,'channel input'),('cron','terminal','success','history'),
                ('started','started',NULL,'in progress'),('uncertain','unknown',NULL,'old');
            CREATE TABLE worker_executions(execution_id TEXT PRIMARY KEY, status);
            INSERT INTO worker_executions VALUES ('e1','running'), ('e2','terminal');
            CREATE TABLE worker_receipts(execution_id REFERENCES worker_executions(execution_id), result_json);
            INSERT INTO worker_receipts VALUES ('e2','{}');
            CREATE TABLE gateway_routing(scope, session_key, entry_json);
            INSERT INTO gateway_routing VALUES ('local','chat','{"resume_pending":true,"active_turn_token":"old"}');
            CREATE TABLE async_delegations(delegation_id TEXT PRIMARY KEY,state,delivery_state);
            INSERT INTO async_delegations VALUES ('a','completed','pending'),('b','running','pending');
            CREATE TABLE resumable_subagents(subagent_id TEXT PRIMARY KEY,state,record_json);
            INSERT INTO resumable_subagents VALUES ('c','resumable','{}'),('d','claimed','{}');
            CREATE TABLE delivery_obligations(obligation_id TEXT PRIMARY KEY,state,content);
            INSERT INTO delivery_obligations VALUES ('e','delivered','private payload'),
                ('f','pending','retry'),('g','attempting','retry'),('h','failed','retry');
        """)


def denied(path, reason, clean=True):
    try:
        boot.validate_db("hermes", path, clean, {} if clean else None)
    except (boot.RuleError, boot.PreflightError) as exc:
        assert snapshot.diagnostic(exc)["reason"] == reason, exc
    else:
        raise AssertionError(reason)


with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    boot.volume, boot.scratch, boot.inbox, boot.legacy = (root / n for n in ("volume", "scratch", "box", "legacy"))
    for directory in (boot.volume, boot.scratch, boot.inbox, boot.legacy):
        directory.mkdir()
    boot.live, boot.previous, boot.archive = (boot.volume / n for n in ("live", "previous", "rolled-back"))
    boot.live.mkdir()
    (boot.live / "config.yaml").write_text("original: true")
    source = root / "source.db"
    fixture(source)
    with contextlib.closing(sqlite3.connect(source)) as c:
        c.executescript("""
            ALTER TABLE sessions ADD COLUMN handoff_state TEXT;
            UPDATE sessions SET handoff_state='pending';
            CREATE TRIGGER list_change AFTER UPDATE OF id ON sessions BEGIN SELECT 1; END;
            CREATE TABLE hosted_room_owed_revokes(room_id,member_id,grant_digest);
            INSERT INTO hosted_room_owed_revokes VALUES ('room','member','digest');
        """)
        for label in ("cron", "kanban"):
            insert_receipt(c, receipt(label))
        c.commit()
    original = boot.digest(source)
    denied(source, "background-work-in-staged-profile", False)
    for name, sql, reason in (
        ("bad-loop", "UPDATE state_meta SET value='{' WHERE key='loop:chat';", "invalid-automation-state"),
        ("bad-heartbeat", "UPDATE state_meta SET value='[]' WHERE key='heartbeat:chat';", "invalid-automation-state"),
        ("bad-goal", "UPDATE state_meta SET value='{\"status\":\"unexpected\"}' WHERE key='goal:chat';", "invalid-automation-state"),
        ("queue-hook", "CREATE TRIGGER t AFTER UPDATE ON session_admissions BEGIN DELETE FROM messages; END;",
         "unsupported-background-trigger"),
        ("rooms", "CREATE TABLE hosted_rooms(id);INSERT INTO hosted_rooms VALUES (1);",
         "hosted-rooms-require-standalone-profile"),
        ("schema", "ALTER TABLE async_delegations RENAME COLUMN delivery_state TO unknown;",
         "unsupported-background-schema"),
        ("hook", "CREATE TRIGGER t AFTER DELETE ON delivery_obligations BEGIN DELETE FROM messages; END;",
         "unsupported-background-trigger"),
        ("dependency", "CREATE TABLE linked(id REFERENCES async_delegations(delegation_id));",
         "unsupported-background-dependency"),
        ("approval", "CREATE TABLE pending_approvals(id);INSERT INTO pending_approvals VALUES (1);",
         "pending-actions-must-be-resolved-before-migration"),
        ("view", "DROP TABLE delivery_obligations;CREATE VIEW delivery_obligations AS SELECT * FROM messages;",
         "unsupported-background-store"),
    ):
        test = root / (name + ".db")
        fixture(test)
        with contextlib.closing(sqlite3.connect(test)) as c:
            c.executescript(sql)
        denied(test, reason)
        with contextlib.closing(sqlite3.connect(test)) as c:
            assert c.execute("SELECT count(*) FROM async_delegations").fetchone() == (2,)
            assert c.execute("SELECT count(*) FROM messages").fetchone() == (1,)
            assert c.execute("SELECT count(*) FROM session_admissions WHERE status='queued'").fetchone() == (3,)

    token = "a" * 32
    snap = boot.inbox / ("snapshot-" + token + ".zip")
    jobs = '{"jobs":[{"id":"local","enabled":true},{"id":"external","deliver":"discord"}]}'
    with zipfile.ZipFile(snap, "w") as z:
        z.write(source, "home/state.db")
        z.writestr("home/cron/jobs.json", jobs)
        z.writestr("home/cron/dispatch_held.json", '{"since":1,"last":64801}')
        z.writestr("home/cron/deliveries.db", b"source-only")
        z.writestr("home/workspace/report.csv", "n\n42")
    snapshot_hash = boot.digest(snap)
    result = boot.inbox / "result.json"
    failure = {"status":"REJECTED","phase":"cross-app",
               "reason":"export-a-standalone-profile-without-background-deliveries"}
    result.write_text(json.dumps(failure))
    (boot.inbox / ("invalid-" + token)).write_text(token)
    recovery.retry(boot.volume, boot.inbox, "hermes")
    fresh = json.loads(result.read_text())
    assert fresh["status"] == "FRESH" and json.loads((boot.inbox / fresh["record"]).read_text()) == failure
    assert not (boot.inbox / "import.request").exists()
    snapshot.extract(snap, boot.legacy, "home", "state.db")
    with tempfile.TemporaryDirectory(dir=boot.scratch) as work:
        code = boot.capture("hermes", Path(work))
    assert boot.digest(boot.legacy / "state.db") == original
    assert not (boot.legacy / "cron/deliveries.db").exists()
    assert not (boot.legacy / "cron/dispatch_held.json").exists()
    real_seed = boot.seed
    def seed_profile(app, dest):
        dest.mkdir(exist_ok=True)
        if not (dest / "config.yaml").exists():
            (dest / "config.yaml").write_text("new: true")
        real_seed(app, dest)

    action = boot.scratch / "action"
    action.write_text("import-" + code)
    boot.live.rename(boot.previous)
    with patch.object(boot, "seed", seed_profile):
        boot.activate("hermes")
    assert (boot.live / ".transfer/cron/jobs.json").read_text() == jobs
    assert (boot.live / "workspace/report.csv").read_text() == "n\n42"
    assert json.loads(result.read_text())["backgroundSkipped"] == {
        "async_delegations": 2, "resumable_subagents": 2, "delivery_obligations": 4,
        "handoff": 1, "hosted_room_owed_revokes": 1, "session_admissions": 3, "loop": 2, "heartbeat": 1, "goal": 1}
    assert "private payload" not in result.read_text()
    for _ in range(2):
        assert boot.validate_db("hermes", boot.live / "state.db", False) == {"sessions":1, "messages":1}
        with contextlib.closing(sqlite3.connect(boot.live / "state.db")) as c:
            assert c.execute("SELECT * FROM messages").fetchall() == [(7, "chat", "keep this message")]
            assert not c.execute("PRAGMA foreign_key_check").fetchall()
            assert not json.loads(c.execute("SELECT entry_json FROM gateway_routing").fetchone()[0])["resume_pending"]
            rows = {k: (status, outcome, payload) for k, status, outcome, payload in
                    c.execute("SELECT * FROM session_admissions")}
            for key in ("local", "api", "channel"):
                assert rows[key] == ("terminal", "cancelled", key + " input")
            assert rows["cron"] == ("terminal", "success", "history")
            assert rows["started"] == ("started", None, "in progress")
            assert rows["uncertain"] == ("unknown", None, "old")
            assert c.execute("SELECT * FROM worker_executions ORDER BY execution_id").fetchall() == [
                ("e1", "running"), ("e2", "terminal")]
            assert c.execute("SELECT * FROM worker_receipts").fetchall() == [("e2","{}")]
            meta = dict(c.execute("SELECT key,value FROM state_meta"))
            assert c.execute("SELECT handoff_state FROM sessions").fetchall() == [("failed",)]
            assert not c.execute("SELECT * FROM hosted_room_owed_revokes").fetchall()
            for label in ("cron", "kanban"):
                old = receipt(label)
                new = json.loads(meta.pop("gateway.local_policy.v1:" + old["session_id"]))
                pol = new["policy"]
                request = json.loads(pol["request_json"])
                assert new["principal_id"] == old["principal_id"] and new["entry"]["session_id"] == old["session_id"]
                assert not new["entry"]["yolo"] and not new["entry"]["resume_pending"]
                assert pol["ignore_user_config"] and pol["toolsets"] == ["terminal"]
                assert pol["credential_ref"] is None and pol["kanban_json"] is None
                assert json.loads(pol["terminal_json"])["TERMINAL_ENV"] == "ssh"
                if label == "cron":
                    assert request == json.loads(old["policy"]["request_json"])
                else:
                    assert request["task_id"] == "task" and request["cwd"] != "/old"
            assert meta.pop("other:key") == "not JSON"
            meta = {k: json.loads(v) for k,v in meta.items()}
            assert all(meta[k]["status"] == "paused" for k in ("loop:chat", "heartbeat:chat", "goal:chat", "loop:old"))
            assert meta["loop:chat"]["awaiting_response"] is False and meta["loop:chat"]["queued_turn"] == ""
            assert meta["loop:chat"]["prompt"] == "prompt A" and meta["loop:chat"]["interval_seconds"] == 30
            assert meta["heartbeat:chat"]["prompt"] == "prompt B" and meta["heartbeat:chat"]["interval_seconds"] == 60
            assert meta["goal:chat"]["goal"] == "goal C" and not meta["goal:chat"]["waiting_until"]
            assert meta["goal:chat"]["waiting_on_pid"] is None
            assert meta["goal:done"] == {"status":"done"} and meta["loop:cleared"] == {"status":"cleared"}
            assert meta["heartbeat:paused"] == {"status":"paused"}
            for table in boot.HERMES_RUNTIME:
                assert c.execute("SELECT count(*) FROM " + table).fetchone() == (0,)
    # Activation must reject residual work, not silently sanitize a second time.
    for key in ("loop", "heartbeat", "goal", "admission"):
        staged = root / (key + ".staged.db")
        staged.write_bytes((boot.live / "state.db").read_bytes())
        with contextlib.closing(sqlite3.connect(staged)) as c:
            if key == "admission":
                c.execute("UPDATE session_admissions SET status='queued' WHERE admission_id='api'")
                reason = "queued-input-in-staged-profile"
            else:
                c.execute("UPDATE state_meta SET value=? WHERE key=?", ('{"status":"active"}',key + ":chat"))
                reason = "active-automation-in-staged-profile"
            c.commit()
        before = boot.digest(staged)
        denied(staged, reason, False)
        assert boot.digest(staged) == before
    action.write_text("rollback-" + code)
    boot.activate("hermes")
    assert json.loads(result.read_text())["status"] == "ROLLED_BACK"
    assert (boot.live / "config.yaml").read_text() == "original: true"
    assert boot.digest(source) == original and boot.digest(snap) == snapshot_hash
print("PASS Hermes background isolation, staged verification, retry and rollback")

with contextlib.closing(sqlite3.connect(":memory:")) as c:
    c.executescript("""
        CREATE TABLE state_meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE sessions(handoff_state TEXT);
        INSERT INTO sessions VALUES ('running'),('done'),(NULL);
    """)
    for kind in ("loop", "heartbeat", "goal"):
        for i, value in enumerate((None, "", '{"status":null}', '{"status":""}')):
            c.execute("INSERT INTO state_meta VALUES (?,?)", (f"{kind}:{i}", value))
    counts = {}
    boot.hermes_runtime(c, counts)
    assert counts == dict(loop=2, heartbeat=2, goal=2, handoff=1)
    boot.hermes_runtime(c)
    assert list(c.execute("SELECT handoff_state FROM sessions")) == [("failed",), ("done",), (None,)]
    assert c.execute("SELECT count(*) FROM state_meta WHERE value IS NULL OR value=''").fetchone() == (6,)
    c.execute("UPDATE sessions SET handoff_state='running' WHERE handoff_state='failed'")
    try:
        boot.hermes_runtime(c)
    except boot.RuleError as exc:
        assert "unfinished handoff" in str(exc)
    else:
        raise AssertionError("staged handoff accepted")
    c.execute("CREATE TRIGGER bad AFTER UPDATE OF handoff_state ON sessions BEGIN DELETE FROM state_meta; END")
    counts = {}
    boot.hermes_runtime(c, counts)
    assert counts == {"handoff": 1} and c.getconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER)
    assert c.execute("SELECT count(*) FROM state_meta").fetchone() == (12,)
    assert c.execute("SELECT handoff_state FROM sessions LIMIT 1").fetchone() == ("failed",)
    for owner, source, platform in (("cron-owner", "cli", "cli"), ("cron-owner", "cron", "cli"),
                                    ("uid:1000", "cron", "cron"), ("uid:0", "kanban", "cli"),
                                    ("uid:1000", "bot_room", "bot_room"), ("cron-owner", "cron", "cron")):
        c.execute("DELETE FROM state_meta")
        record = receipt("cron")
        record.update(principal_id=owner, request_id="cron:wrong:xyz")
        record["policy"].update(source=source, platform=platform)
        insert_receipt(c, record)
        try:
            boot.session_policy(c, {"state_meta"}, True)
        except (boot.RuleError, boot.PreflightError):
            pass
        else:
            raise AssertionError((owner, source, platform))
print("PASS automation edge cases, handoff guards and policy mismatch rejection")
