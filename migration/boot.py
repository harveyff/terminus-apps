"""Offline Olares agent migration. Only process trusted, quiescent backups."""

import argparse, contextlib, hashlib, json, os, re, shutil, sqlite3, stat, sys, tarfile, tempfile, time, unicodedata, zipfile
from pathlib import Path as P

LIMIT = 5 * 1024**3
MAX_FILES = 100_000
BACKUP_LIMIT = 12 * 1024**3  # includes OpenClaw's duplicate attachments
BACKUP_FILES = 250_000
RESERVE = 1024**3
SCRATCH_LIMIT = 24 * 1024**3
BUNDLE_RESERVE = 256 * 1024**2
FORMAT = 1
AGENT_DB = "agents/main/agent/openclaw-agent.sqlite"


class RuleError(ValueError):
    """Only constant rule names may be passed to require()."""


def require(ok, msg):
    if not ok:
        raise RuleError(msg)


def digest(f):
    h = hashlib.sha256()
    with f.open("rb") as r:
        for b in iter(lambda: r.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def checked(s):
    # Preserve Linux names byte-for-byte. Normalize only comparison keys.
    while s.startswith("./"):
        s = s[2:]
    s = s.removesuffix("/")
    require(
        s and len(s.encode()) < 2048 and not re.search(r"[\\\x00-\x1f\x7f]", s), "invalid archive name"
    )
    for part in s.split("/"):
        require(
            part
            and part not in (".", "..")
            and not re.fullmatch(r"[A-Za-z]:", part)
            and len(part.encode()) <= 255,
            "unsafe archive path",
        )
    return s


def name_key(name):
    return unicodedata.normalize("NFC", name).casefold()


def unpack(src, root, *, bundle=False):
    # Never use extractall. Reject links, ambiguous names, special files and nested traversal.
    seen = set()
    remaining = LIMIT + BUNDLE_RESERVE if bundle else BACKUP_LIMIT
    entries = MAX_FILES + 3 if bundle else BACKUP_FILES

    def put(s, sz, read):
        nonlocal remaining
        s = checked(s)
        require(len(seen) < entries and name_key(s) not in seen, "duplicate or excessive files")
        seen.add(name_key(s))
        if read is None:
            return
        require(0 <= sz <= remaining, "unpacked size limit")
        remaining -= sz
        dest = root / s
        dest.parent.mkdir(parents=True, exist_ok=True)
        with read() as r, dest.open("xb") as w:
            while sz:
                chunk = r.read(min(sz, 1024 * 1024))
                require(chunk, "short archive member")
                w.write(chunk)
                sz -= len(chunk)
            require(not r.read(1), "size mismatch")

    require(not src.is_symlink(), "symlink source")
    if src.is_dir():
        for p in src.rglob("*"):
            require(
                not p.is_symlink()
                and not getattr(p, "is_junction", lambda: False)()
                and (p.is_dir() or p.is_file()),
                "links and special files are not supported",
            )
            put(
                p.relative_to(src).as_posix(),
                p.stat().st_size,
                None if p.is_dir() else lambda: p.open("rb"),
            )
    elif zipfile.is_zipfile(src):
        with zipfile.ZipFile(src) as z:
            for i in z.infolist():
                require(
                    stat.S_IFMT(i.external_attr >> 16) in (0, stat.S_IFREG, stat.S_IFDIR)
                    and not (i.flag_bits & 1),
                    "link, special or encrypted member",
                )
                put(i.filename, i.file_size, None if i.is_dir() else lambda: z.open(i))
    else:
        with tarfile.open(src, "r|*") as t:
            for i in t:
                require(i.isdir() or i.isfile(), "links and special files are not supported")
                if i.isdir() and i.name in (".", "./"):
                    continue
                put(i.name, i.size, None if i.isdir() else lambda: t.extractfile(i))


def allowed(app, name, skills):
    parts = name.split("/")
    if any(
        s.startswith(".")
        or s.lower()
        in (
            "node_modules",
            "venv",
            "__pycache__",
            "credentials",
            "secrets",
            "id_rsa",
            "id_ed25519",
            "auth.json",
            "vault.key",
            "vault.json.enc",
            "config.yaml",
            "openclaw.json",
            "tokens.json",
        )
        or s.lower().endswith((".pem", ".key", ".pfx", ".p12", ".pyc", ".env"))
        for s in parts
    ):
        return False
    if "skills" in [p.lower() for p in parts] and not skills:
        return False
    if name.startswith(("workspace/", "skills/")):
        return True
    if app == "oc":
        return name == AGENT_DB
    return (
        name in ("state.db", "SOUL.md", "USER.md", "MEMORY.md", "AGENTS.md")
        or name.startswith("memories/")
        and name.endswith((".txt", ".md"))
    )


# Runtime queues belong to the source gateway, including completed work that
# still owes a delivery. Never replay them or carry their payloads to a new owner.
HERMES_RUNTIME = {
    "async_delegations": {"delegation_id", "state", "delivery_state"},
    "resumable_subagents": {"subagent_id", "state", "record_json"},
    "delivery_obligations": {"obligation_id", "state", "content"},
}


def check_runtime_store(c, table):
    row = c.execute(
        "SELECT type, sql FROM sqlite_master WHERE name=? COLLATE NOCASE", (table,)
    ).fetchone()
    if row is None:
        return False
    require(row[0] == "table" and row[1].lstrip().upper().startswith("CREATE TABLE"),
            "unsupported background store")
    require(not c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='trigger' AND tbl_name=? COLLATE NOCASE",
        (table,),
    ).fetchone(), "unsupported background trigger")
    return True


def pause_hermes_inputs(c, skipped):
    # Preserve the admission ledger, including started/unknown turns and cron history.
    if check_runtime_store(c, "session_admissions") and c.execute(
        "SELECT 1 FROM session_admissions WHERE status='queued' LIMIT 1"
    ).fetchone():
        require(skipped is not None, "queued input in staged profile")
        skipped["session_admissions"] = c.execute(
            "UPDATE session_admissions SET status='terminal', outcome='cancelled' WHERE status='queued'"
        ).rowcount

    if "handoff_state" in {r[1] for r in c.execute("PRAGMA table_info(sessions)")}:
        pending = "handoff_state IN ('pending','running')"
        if c.execute("SELECT 1 FROM sessions WHERE " + pending + " LIMIT 1").fetchone():
            require(skipped is not None, "unfinished handoff in staged profile")
            # A new profile has no session-list subscribers. Suppress triggers
            # for this one offline write, including Hermes' list revision hook.
            flag = sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER
            enabled = c.getconfig(flag)
            c.setconfig(flag, False)
            try:
                skipped["handoff"] = c.execute(
                    "UPDATE sessions SET handoff_state='failed' WHERE " + pending
                ).rowcount
            finally:
                c.setconfig(flag, enabled)

    if not check_runtime_store(c, "state_meta"):
        return
    for kind in ("loop", "heartbeat", "goal"):
        rows = c.execute("SELECT key, value FROM state_meta WHERE key GLOB ?", (kind + ":*",))
        for key, raw in rows:
            if raw in (None, "", b""):
                continue
            try:
                entry = json.loads(raw)
                if not isinstance(entry, dict):
                    raise ValueError
                # Older records can omit status. Hermes loads those as active.
                status = entry.get("status", "active")
                if status in ("paused", "done", "cleared"):
                    continue
                if status not in ("active", None, ""):
                    raise ValueError
                require(skipped is not None, "active automation in staged profile")
                entry["status"] = "paused"
                if kind == "loop":
                    entry.update(paused_reason="migration", awaiting_response=False, queued_turn="")
                elif kind == "goal":
                    entry.update(paused_reason="migration", waiting_on_pid=None, waiting_on_session=None,
                                 waiting_until=0.0, waiting_on_delegations=0, waiting_reason=None,
                                 waiting_since=0.0)
                value = json.dumps(entry, allow_nan=False)
            except RuleError:
                raise
            except (TypeError, ValueError, RecursionError):
                raise PreflightError(
                    "invalid-automation-state", kind=kind,
                    action=f"Back up the original profile. Check the {kind} record with support before retrying.",
                ) from None
            c.execute("UPDATE state_meta SET value=? WHERE key=?", (value, key))
            skipped[kind] = skipped.get(kind, 0) + 1


def hermes_runtime(c, skipped=None):
    # Only capture passes a counter, and only for its private snapshot. Activation
    # and the post-VACUUM pass must verify the empty queues without fixing them.
    stores = {**HERMES_RUNTIME, "hosted_room_owed_revokes": {"room_id", "member_id", "grant_digest"}}
    for table in ("hosted_rooms", *stores):
        if not check_runtime_store(c, table):
            continue
        if not c.execute("SELECT 1 FROM " + table + " LIMIT 1").fetchone():
            continue
        if table == "hosted_rooms":
            raise PreflightError(
                "hosted-rooms-require-standalone-profile",
                action="Use a standalone profile. Hermes Desktop group chats, including retained dissolved rooms, cannot be imported.",
            )
        require(skipped is not None, "background work in staged profile")
        columns = {r[1] for r in c.execute("PRAGMA table_info(" + table + ")")}
        require(stores[table] <= columns, "unsupported background schema")
        require(not c.execute(
            """SELECT 1 FROM sqlite_master AS m JOIN pragma_foreign_key_list(m.name) AS f
               WHERE m.type='table' AND f."table"=? COLLATE NOCASE LIMIT 1""",
            (table,),
        ).fetchone(), "unsupported background dependency")
        skipped[table] = c.execute("DELETE FROM " + table).rowcount
    pause_hermes_inputs(c, skipped)


def session_policy(c, tables, clean):
    # Only single-user Olares local records are rebound. Reject unknown policy formats.
    if "state_meta" not in tables:
        return

    def passive(entry):
        for k in ("yolo", "yolo_toggle", "resume_pending"):
            if k in entry:
                entry[k] = False
        for k in ("active_turn_token", "active_turn_started_at", "resume_reason"):
            if k in entry:
                entry[k] = None

    if clean:
        c.execute("delete from state_meta where key glob 'gateway.admission.result.*'")
        if "gateway_routing" in tables:
            for scope, key, s in c.execute(
                "select scope,session_key,entry_json from gateway_routing"
            ).fetchall():
                entry = json.loads(s)
                passive(entry)
                c.execute(
                    "update gateway_routing set entry_json=? where scope=? and session_key=?",
                    (json.dumps(entry), scope, key),
                )
    for k, val in c.execute(
        "select key,value from state_meta where key glob 'gateway.local_policy.*'"
    ).fetchall():
        require(k.startswith("gateway.local_policy.v1:"), "unsupported local policy")
        rec = json.loads(val)
        pol = rec["policy"]
        source, platform = pol.get("source"), pol.get("platform")
        cron = (rec["principal_id"], source, platform) == ("cron-owner", "cron", "cron")
        require(
            (cron or rec["principal_id"] in ("uid:1000", "uid:10000"))
            and rec["profile_id"] in ("/opt/data", "/opt/data/live"),
            "different profile owner",
        )
        # Keep Hermes' original creation label. In particular, oneshot and
        # tool are internal runs and must not become interactive CLI chats.
        surfaces = {"cli": "cli", "oneshot": "cli", "tool": "cli", "kanban": "cli",
                    "tui": "tui", "gui": "desktop", "acp": "acp"}
        if not cron and not (isinstance(source, str) and (
            (source in surfaces and platform == surfaces[source])
            or (source == "local" and platform in surfaces.values())
        )):
            raise PreflightError(
                "unsupported-session-source",
                action="Keep the original profile. Check the Hermes local session source before retrying.",
            )
        original = json.dumps(rec, sort_keys=True)
        passive(rec["entry"])
        # Historical profile and principal form the native session ID. Preserve both.
        cwd = "/opt/data/live/workspace"
        terminal = dict(
            TERMINAL_ENV="ssh",
            TERMINAL_CWD="/home/sandbox/workspace",
            TERMINAL_SSH_HOST="sandbox",
            TERMINAL_SSH_PORT="2222",
            TERMINAL_SSH_USER="sandbox",
            TERMINAL_SSH_KEY="/remote/id",
        )
        request = dict(cwd=cwd, row_cwd="", source=source)
        if cron:
            # Cron history is bound to a frozen request, not a new CLI launch.
            request = json.loads(pol["request_json"])
            job = request.get("cron_job") if isinstance(request, dict) else None
            jid = job.get("id") if isinstance(job, dict) else None
            rid = rec.get("request_id")
            require(isinstance(jid, str) and jid and isinstance(rid, str)
                    and rid == request.get("request_id") and rid.startswith(f"cron:{jid}:")
                    and len(rid) > len(f"cron:{jid}:") and "extra_prompt" in request,
                    "invalid cron history")
            request = {k: request[k] for k in ("cron_job", "request_id", "extra_prompt")}
        elif source == "kanban":
            # Preserve provenance, never restore workspace hooks or board credentials.
            old = json.loads(pol["request_json"])
            request.update({k: old[k] for k in ("board", "task_id", "run_id") if k in old})
        pol.update(
            cwd=cwd,
            model="default-chat",
            config_json="{}",
            client_env_json="{}",
            client_env_remote=False,
            credential_ref=None,
            config_secret_ref=None,
            editor_mcp_json=None,
            edit_approval_policy="ask",
            ignore_user_config=pol.get("safe_mode") is True,
            kanban_json=None,
            skills_prompt=None,
            terminal_json=json.dumps(terminal),
            request_json=json.dumps(request),
        )
        pol["toolsets"] = [
            x
            for x in pol["toolsets"]
            if x in ("file", "terminal", "session_search", "memory", "skills", "clarify", "todo")
        ]
        value = json.dumps(rec, sort_keys=True)
        if clean:
            c.execute("update state_meta set value=? where key=?", (value, k))
        else:
            require(original == value, "old local policy not allowed")


def validate_db(app, p, clean, skipped=None):
    # Work on a private, disposable file. Never touch original backups.
    with contextlib.closing(sqlite3.connect(p, timeout=3)) as c:
        c.execute("PRAGMA trusted_schema=OFF")
        require(
            c.execute("pragma quick_check").fetchall() == [("ok",)], "database integrity failure"
        )
        tables = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
        core = ("session_nodes", "transcript_events") if app == "oc" else ("sessions", "messages")
        require(set(core) <= tables, "unsupported session database")
        counts = {t: c.execute("select count(*) from " + t).fetchone()[0] for t in core}
        for t in (
            "standing_intents",
            "session_pending_inputs",
            "pending_approvals",
            "cron_jobs",
            "scheduled_jobs",
        ):
            if t in tables:
                require(
                    not c.execute("select 1 from " + t + " limit 1").fetchone(),
                    "pending actions must be resolved before migration",
                )
        strip = ("auth_profile_state", "auth_profile_store")
        if clean:
            c.execute("pragma secure_delete=ON")
            for t in strip:
                if t in tables:
                    c.execute("delete from " + t)
            if app == "hermes":
                hermes_runtime(c, skipped)
                session_policy(c, tables, True)
            c.commit()
            c.execute("vacuum")
        for t in strip:
            if t in tables:
                require(
                    not c.execute("select 1 from " + t + " limit 1").fetchone(),
                    "credentials in database",
                )
        require(c.execute("pragma quick_check").fetchall() == [("ok",)], "database recheck failed")
        require(
            counts == {t: c.execute("select count(*) from " + t).fetchone()[0] for t in core},
            "changed history",
        )
        if app == "hermes":
            hermes_runtime(c)
            session_policy(c, tables, False)
        return counts


# Legacy input is handed off only inside the private migration transaction.
def additional(app):
    if app == "oc":
        return (
            ["openclaw.json", ".env", "agents/main/agent/auth-profiles.json", "cron/jobs.json"],
            ["skills", "workspace/skills", "cron/runs"],
            "state/openclaw.sqlite",
        )
    return (
        [
            "config.yaml",
            "gateway.json",
            ".env",
            "auth.json",
            "cron/jobs.json",
            "skills/.bundled_manifest",
        ],
        ["skills", "workspace/skills", "cron/output"],
        "cron/executions.db",
    )


def side_source(app, name):
    files, trees, db = additional(app)
    if name in files or name in (db, db + "-wal", db + "-journal"):
        return True
    if name.startswith(("skills/", "workspace/skills/")):
        return allowed(app, name, True) and not name.lower().endswith(
            (
                ".so",
                ".exe",
                ".dll",
                ".dylib",
                ".class",
                ".o",
                ".node",
                ".wasm",
                ".zip",
                ".tar.gz",
                ".whl",
                ".bin",
            )
        )
    return name.startswith(("cron/runs/", "cron/output/")) and name.endswith(
        (".jsonl", ".txt", ".md")
    )


def read_rows(c, table, limit=10000):
    if not c.execute(
        "select 1 from sqlite_master where type='table' and name=?", (table,)
    ).fetchone():
        return []
    cur = c.execute("select * from " + table + " limit " + str(limit + 1))
    fields = [r[0] for r in cur.description]
    result = [dict(zip(fields, r)) for r in cur]
    require(len(result) <= limit, "too many task rows")
    return result


def collect_extra(app, raw, db, before):
    _, _, side = additional(app)
    side_db = raw / side
    aux = {"jobs": [], "profiles": [], "history": [], "sqliteWal": False}

    @contextlib.contextmanager
    def sqlite(path):
        with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as c:
            c.execute("pragma trusted_schema=off")
            require(
                c.execute("pragma quick_check").fetchall() == [("ok",)], "invalid secondary store"
            )
            yield c

    require(not before.get(side + "-journal", (0, 0))[1], "secondary journal pending")
    wal = P(str(side_db) + "-wal")
    if wal.exists():
        require(side_db.is_file(), "orphaned secondary WAL")
        snapshot(side_db, wal)
        aux["sqliteWal"] = True
    if app == "oc" and db in before:
        with sqlite(raw / db) as c:
            aux["profiles"] = [
                r["store_json"]
                for r in read_rows(c, "auth_profile_store", 32)
                if r.get("store_key") == "primary"
            ]
            aux["jobs"] += read_rows(c, "cron_jobs")
    if side_db.is_file():
        with sqlite(side_db) as c:
            if app == "oc":
                aux["jobs"] += read_rows(c, "cron_jobs")
                aux["history"] = read_rows(c, "cron_run_receipts", 50000)
                if c.execute(
                    "select 1 from sqlite_master where type='table' and name='config_machine_state'"
                ).fetchone():
                    aux["profiles"] += [
                        r[0]
                        for r in c.execute(
                            "select value_json from config_machine_state where state_key='authProfiles.store'"
                        )
                    ]
            else:
                aux["history"] = read_rows(c, "executions", 50000)
    if app == "oc" and aux["jobs"] and db in before:
        # A few older layouts used the agent DB. Never carry over a runnable queue.
        with contextlib.closing(sqlite3.connect(raw / db)) as c:
            c.execute("pragma trusted_schema=OFF")
            if c.execute(
                "select 1 from sqlite_master where type='table' and name='cron_jobs'"
            ).fetchone():
                c.execute("delete from cron_jobs")
                c.commit()
    incoming = raw / ".transfer"
    incoming.mkdir(mode=0o700)
    (incoming / "metadata.json").write_text(json.dumps(aux), encoding="utf-8")
    chosen = [".transfer/metadata.json"]
    executable = []
    for n in before:
        if n in (side, side + "-wal", side + "-journal", db + "-wal", db + "-journal"):
            continue
        if side_source(app, n):
            dest = incoming / n
            dest.parent.mkdir(parents=True, exist_ok=True)
            (raw / n).rename(dest)
            if (
                n.startswith(("skills/", "workspace/skills/"))
                and "/scripts/" in n
                and before[n][-1] & 0o111
            ):
                executable.append(n)
            chosen.append(".transfer/" + n)
        else:
            chosen.append(n)
    return chosen, executable


"""Run only in the non-root migration init containers. /legacy is mounted read-only."""
legacy = P("/legacy")
volume = P("/volume")
scratch = P("/scratch")
inbox = P("/inbox")
live, previous, archive = (volume / n for n in ("live", "previous", "rolled-back"))


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic(path, content, mode=0o640):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        try:
            f.write(content)
            os.fchmod(f.fileno(), mode)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            P(f.name).unlink(missing_ok=True)
    sync_dir(path.parent)


def report(status, **kw):
    text = json.dumps(dict(status=status, **kw), sort_keys=True)
    atomic(inbox / "result.json", text + "\n", 0o644)
    print(text, flush=True)


def safe_tree(app, root, generated_acl=(0, 0)):
    # Traverse only the supported profile, never follow links into other state.
    db = AGENT_DB if app == "oc" else "state.db"
    singles = [db, db + "-wal", db + "-journal"]
    dirs = ["workspace"]
    if app == "hermes":
        singles += ["SOUL.md", "USER.md", "MEMORY.md", "AGENTS.md"]
        dirs += ["memories"]
    files, trees, side = additional(app)
    singles += files + [side, side + "-wal", side + "-journal"]
    dirs += trees
    found = {}
    seen = set()
    size = 0

    def visit(name, tree):
        nonlocal size
        item = root / name
        try:
            st = item.lstat()
        except FileNotFoundError:
            return
        if stat.S_ISLNK(st.st_mode):
            require(tree and name not in dirs, "linked profile root")
            return
        if tree and stat.S_ISDIR(st.st_mode):
            for child in item.iterdir():
                if child.name.startswith(".") or child.name.lower() in (
                    "skills",
                    "node_modules",
                    "__pycache__",
                    "venv",
                    "secrets",
                    "credentials",
                ):
                    continue
                visit(name + "/" + child.name, True)
            return
        require(stat.S_ISREG(st.st_mode), "unexpected file type")
        if not side_source(app, name) and (
            name.startswith(("cron/", "skills/", "workspace/skills/"))
            or name not in singles
            and not allowed(app, name, False)
        ):
            return
        require(checked(name) == name and name_key(name) not in seen, "ambiguous path")
        size += st.st_size
        # A generated ACL sidecar is not a user file. Its original input was
        # already charged by the ZIP preflight.
        acl = generated_acl if ".env" in found or name == ".env" else (0, 0)
        capacity("migration", size - acl[0], len(found) + 1 - acl[1])
        seen.add(name_key(name))
        found[name] = (st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode)

    for path in singles + dirs:
        for q in (root / path).parents:
            if q == root:
                break
            require(not q.is_symlink(), "linked profile parent")
    for n in singles:
        visit(n, False)
    for d in dirs:
        visit(d, True)
    return found


def snapshot(db, wal):
    with wal.open("rb") as f:
        hdr = f.read(32)
    page = int.from_bytes(hdr[8:12], "big")
    require(
        len(hdr) == 32
        and hdr[:4] in (bytes.fromhex("377f0682"), bytes.fromhex("377f0683"))
        and 512 <= page <= 65536
        and page & (page - 1) == 0
        and (wal.stat().st_size - 32) % (24 + page) == 0,
        "invalid WAL",
    )
    copy = db.with_suffix(".snapshot")
    with contextlib.closing(
        sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
    ) as c, contextlib.closing(sqlite3.connect(copy)) as out:
        c.execute("PRAGMA trusted_schema=OFF")
        require(c.execute("pragma journal_mode").fetchone()[0] == "wal", "unexpected WAL mode")
        c.backup(out)
        require(out.execute("pragma quick_check").fetchall() == [("ok",)], "invalid snapshot")
    wal.unlink(missing_ok=True)
    P(str(db) + "-shm").unlink(missing_ok=True)
    os.replace(copy, db)


class PreflightError(ValueError):
    def __init__(self, reason, **details):
        super().__init__(reason)
        self.details = dict(reason=reason, **details)


def capacity(area, size, count):
    # Reserve space for the manifest. Never silently drop user files.
    max_size = BACKUP_LIMIT if area == "backup" else LIMIT
    max_files = BACKUP_FILES if area == "backup" else MAX_FILES
    if size > max_size or count > max_files:
        raise PreflightError(
            "profile-size-limit" if size > max_size else "profile-file-limit",
            area=area, observedBytes=size, observedFiles=count,
            limitBytes=max_size, limitFiles=max_files,
            action="Back up externally, move large or excess workspace files out and retry.",
        )


def history_counts(app, path, clean, skipped=None):
    if path.exists():
        return validate_db(app, path, clean, skipped)
    tables = ("session_nodes", "transcript_events") if app == "oc" else ("sessions", "messages")
    return dict.fromkeys(tables, 0)


def space(path, needed, area):
    free = shutil.disk_usage(path).free
    # Keep headroom for the rest of the device in addition to the work estimate.
    if free < needed:
        raise PreflightError(
            "insufficient-space", area=area, requiredBytes=needed, availableBytes=free
        )


def preflight(app, db, files):
    # Inspect headers without opening the read-only source with SQLite (no SHM writes).
    side = additional(app)[2]
    # A configured profile may have never had a session. Never create a
    # placeholder database. The native runtime owns its initial schema.
    if db not in files and not files:
        raise PreflightError("unrecognized-profile")
    for key in (db, side):
        if files.get(key + "-journal", (0, 0))[1]:
            raise PreflightError("pending-journal")
        if key not in files:
            if files.get(key + "-wal", (0, 0))[1]:
                raise PreflightError("orphan-wal")
            continue
        with os.fdopen(
            os.open(legacy / key, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
        ) as f:
            head = f.read(100)
        page = int.from_bytes(head[16:18], "big")
        if page == 1:
            page = 65536
        if (
            len(head) != 100
            or not head.startswith(b"SQLite format 3\0")
            or not 512 <= page <= 65536
            or page & (page - 1)
            or files[key][1] % page
        ):
            raise PreflightError(
                "invalid-sqlite-header", store="history" if key == db else "secondary"
            )
    # Snapshot, WAL replay, and an uncompressed archive. Include metadata headroom.
    size = sum(x[1] for x in files.values()) + len(files) * 4096
    reserve = RESERVE
    database = sum(files.get(n, (0, 0))[1] for n in (db, side, db + "-wal", side + "-wal"))
    work = max(2 * size, size + 2 * database) + reserve
    target = size + reserve
    if work > SCRATCH_LIMIT:
        raise PreflightError("scratch-limit", requiredBytes=work)
    space(scratch, work, "scratch")
    space(volume, target, "profile")
    if scratch.stat().st_dev == volume.stat().st_dev:
        space(volume, work + target, "shared")
    print(
        "Migration preflight passed", len(files), "files, estimated bytes", work, target, flush=True
    )


def capture(app, work, generated_acl=(0, 0)):
    db = AGENT_DB if app == "oc" else "state.db"
    before = safe_tree(app, legacy, generated_acl)
    preflight(app, db, before)
    raw = work / "raw"
    for n, stamp in before.items():
        if n.endswith(("-journal", "-wal")) and not stamp[1]:
            continue
        dest = raw / n
        dest.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(
            os.open(legacy / n, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
        ) as r, dest.open("xb") as w:
            st = os.fstat(r.fileno())
            require(
                stat.S_ISREG(st.st_mode)
                and stamp == (st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode),
                "source changed",
            )
            shutil.copyfileobj(r, w, 1024 * 1024)
            require(w.tell() == st.st_size, "short read")
    require(before == safe_tree(app, legacy, generated_acl), "source changed during snapshot")
    wal = raw / (db + "-wal")
    used = wal.exists()
    if used:
        snapshot(raw / db, wal)
    # Inspect the private, WAL-consistent history before converting any assets.
    if db in before:
        with contextlib.closing(sqlite3.connect(raw / db)) as c:
            c.execute("pragma trusted_schema=off")
            if c.execute("pragma integrity_check(1)").fetchone() != ("ok",):
                raise PreflightError("invalid-history")
    chosen, execs = collect_extra(app, raw, db, before)
    skipped = {}
    counts = history_counts(app, raw / db, True, skipped)
    hashes = {n: digest(raw / n) for n in chosen}
    payload_size = sum((raw / n).stat().st_size for n in chosen)
    # Metadata and manifest are internal files, outside the user quota.
    metadata_size = (raw / ".transfer/metadata.json").stat().st_size
    capacity("migration", payload_size - metadata_size - generated_acl[0], len(chosen) - 1 - generated_acl[1])
    meta = dict(app=app, execs=execs, counts=counts, sha256=hashes, wal=used, format=FORMAT)
    if skipped:
        meta["backgroundSkipped"] = skipped
    bundle = scratch / "bundle.zip"
    with zipfile.ZipFile(bundle, "x", zipfile.ZIP_STORED) as z:
        manifest = json.dumps(meta, sort_keys=True)
        if len(manifest) + metadata_size > BUNDLE_RESERVE:
            raise PreflightError("manifest-size-limit", limitBytes=BUNDLE_RESERVE,
                                 action="Move large or excess workspace files out and retry.")
        z.writestr("manifest.json", manifest)
        for n in hashes:
            z.write(raw / n, "payload/" + n)
    bundle.chmod(0o640)
    return digest(bundle)


def request_action(app):
    requests = [
        p
        for p in inbox.iterdir()
        if p.name.startswith(("rollback-", "restore-")) or p.name == "backup"
    ]
    if not requests:
        return False
    p = requests[0]
    require(
        len(requests) == 1
        and (p.name == "backup" or re.fullmatch(r"(?:rollback|restore)-[0-9a-f]{64}", p.name)),
        "invalid request",
    )
    with os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        st = os.fstat(f.fileno())
        require(
            stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_size <= 96, "unsafe request"
        )
        require(f.read(97).strip() == p.name.replace("-", " ", 1).encode(), "confirmation mismatch")
    if p.name == "backup":
        # Owned by Files, writable by the active agent group only while staging.
        tmp = inbox / ".backup.pending"
        tmp.unlink(missing_ok=True)
        with tmp.open("xb") as f:
            os.fchown(f.fileno(), -1, os.getgid())
            os.fchmod(f.fileno(), 0o660)
    atomic(scratch / "action", p.name)
    return True


def check_profile(app, root):
    cfg = root / ("openclaw.json" if app == "oc" else "config.yaml")
    require(cfg.is_file() and not cfg.is_symlink() and cfg.stat().st_size, "incomplete profile")
    require(
        not (root / ".validating").exists() and not (root / ".transfer").exists(),
        "profile not verified",
    )
    for db in (
        [root / AGENT_DB, root / "state/openclaw.sqlite"] if app == "oc" else [root / "state.db"]
    ):
        if not db.exists():
            continue
        require(
            db.is_file() and not db.is_symlink() and root in db.resolve().parents,
            "bad profile database",
        )
        with contextlib.closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as c:
            c.execute("PRAGMA trusted_schema=off")
            require(
                c.execute("PRAGMA quick_check").fetchall() == [("ok",)],
                "profile database check failed",
            )


def export_profile(app):
    check_profile(app, live)
    tmp = inbox / ".backup.pending"
    require(tmp.is_file() and not tmp.is_symlink() and tmp.stat().st_nlink == 1, "backup staging")
    selected = []
    used = 0
    names = set()
    skipped = 0
    for p in sorted(live.rglob("*")):
        mode = p.lstat().st_mode
        if stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode):
            skipped += 1
            continue
        name = checked(p.relative_to(live).as_posix())
        require(name_key(name) not in names and p.stat().st_nlink == 1, "ambiguous backup file")
        names.add(name_key(name))
        used += p.stat().st_size
        capacity("backup", used, len(selected) + 1)
        selected.append((p, name))
    space(inbox, used + RESERVE, "backup")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW), "wb") as f:
        with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as z:
            for p, n in selected:
                z.write(p, n)
        f.flush()
        os.fsync(f.fileno())
    h = digest(tmp)
    target = inbox / ("profile-" + h + ".zip")
    if target.exists():
        require(not target.is_symlink() and digest(target) == h, "different export")
        tmp.unlink()
    else:
        tmp.rename(target)
    receipt = dict(
        status="BACKED_UP",
        application=app,
        sha256=h,
        files=len(selected),
        skippedSpecial=skipped,
        archive=target.name,
    )
    atomic(volume / (".export-" + h), json.dumps(receipt), 0o600)
    atomic(inbox / "backup.json", json.dumps(receipt) + "\n", 0o644)
    (inbox / "backup").unlink(missing_ok=True)


def start_restore(app, h, journal):
    # The digest identifies an archive, never an invocation. A new request
    # always has a distinct operation and a distinct saved profile.
    request = inbox / ("restore-" + h)
    stamp = request.lstat()
    require(stat.S_ISREG(stamp.st_mode) and stamp.st_nlink == 1, "unsafe restore request")
    proof = volume / (".export-" + h)
    require(
        proof.is_file() and not proof.is_symlink()
        and json.loads(proof.read_text())["application"] == app,
        "unknown backup",
    )
    source = inbox / ("profile-" + h + ".zip")
    require(live.is_dir() and not live.is_symlink(), "active profile required")
    require(source.is_file() and not source.is_symlink()
            and source.stat().st_size <= BACKUP_LIMIT + BUNDLE_RESERVE, "invalid backup")
    op = os.urandom(16).hex()
    stage = volume / (".restore-" + op)
    with tempfile.TemporaryDirectory(prefix=".restore-check-", dir=volume) as scratch_dir:
        local = P(scratch_dir) / "input.zip"
        space(volume, source.stat().st_size + RESERVE, "restore-input")
        shutil.copyfile(source, local)
        require(digest(local) == h, "backup checksum mismatch")
        ready = P(scratch_dir) / "data"
        ready.mkdir(mode=0o700)
        with zipfile.ZipFile(local) as z:
            size = sum(i.file_size for i in z.infolist())
            capacity("backup", size, len(z.infolist()))
            space(volume, size + RESERVE, "restore")
            unpack(local, ready)
            for item in z.infolist():
                p = ready / checked(item.filename)
                if p.is_file():
                    p.chmod(0o700 if (item.external_attr >> 16) & 0o100 else 0o600)
                    with p.open("rb") as f:
                        os.fsync(f.fileno())
        # A rollback preserves the original, verified profile. Use it as
        # the authority only when restoring its own pre-rollback export.
        rejoin = archive.exists() and (ready / ".offline-id").is_file()
        authority = archive if rejoin else live
        if rejoin:
            require(archive.is_dir() and not archive.is_symlink()
                    and not previous.exists() and not (live / ".offline-id").exists()
                    and (archive / ".verified").is_file(), "invalid rollback state")
            require(check_id(archive) == check_id(ready), "wrong profile generation")
            details = json.loads((ready / ".migration.json").read_text())
            require(details["id"] == check_id(archive), "wrong restore receipt")
        for marker in (".offline-id", ".verified"):
            old = authority / marker
            restored = ready / marker
            require(
                old.exists() == restored.exists()
                and (not old.exists() or old.read_bytes() == restored.read_bytes()),
                "wrong profile generation",
            )
        (ready / "workspace").mkdir(exist_ok=True)
        check_profile(app, ready)
        for root, _, _ in os.walk(ready, topdown=False):
            sync_dir(root)
        ready.rename(stage)
        sync_dir(volume)
        tx = dict(application=app, sha256=h, operation=op, old=live.stat().st_ino,
                  new=stage.stat().st_ino, request=[stamp.st_ino, stamp.st_mtime_ns])
        if rejoin:
            tx["rejoin"] = archive.stat().st_ino
        atomic(journal, json.dumps(tx), 0o600)
    return tx


def matches_dir(path, inode):
    return not path.is_symlink() and path.is_dir() and path.stat().st_ino == inode


def restore_profile(app, h=None):
    journal = volume / ".restore-transaction.json"
    require(not journal.is_symlink(), "unsafe restore transaction")
    if journal.exists():
        tx = json.loads(journal.read_text())
        require(tx["application"] == app and h in (None, tx["sha256"]), "restore mismatch")
    else:
        # A retry of activate in the same Pod after acknowledgement has
        # no outstanding request. Never infer completion from an old receipt.
        if h is None or not (inbox / ("restore-" + h)).exists():
            require(live.is_dir(), "missing active profile")
            return
        tx = start_restore(app, h, journal)
    op, h = tx["operation"], tx["sha256"]
    require(re.fullmatch("[0-9a-f]{32}", op) and re.fullmatch("[0-9a-f]{64}", h),
            "invalid restore transaction")
    stage = volume / (".restore-" + op)
    before = volume / ("before-restore-" + h + "-" + op)
    require(not any(p.is_symlink() for p in (live, stage, before)), "unsafe restore path")
    # Recover both rename boundaries and the interval before the receipt.
    if not before.exists():
        require(matches_dir(live, tx["old"]) and matches_dir(stage, tx["new"]),
                "unexpected restore source")
        live.rename(before)
        sync_dir(volume)
    require(matches_dir(before, tx["old"]), "previous profile changed")
    if not live.exists():
        require(matches_dir(stage, tx["new"]), "restore stage changed")
        stage.rename(live)
        sync_dir(volume)
    require(matches_dir(live, tx["new"]) and not stage.exists(), "unexpected active profile")
    check_profile(app, live)
    result = dict(status="RESTORED", sha256=h, operation=op, saved=before.name)
    if "rejoin" in tx:
        retained = volume / ("before-rejoin-" + op)
        if not retained.exists():
            require(matches_dir(archive, tx["rejoin"]), "rollback source changed")
            archive.rename(retained)
            sync_dir(volume)
        require(matches_dir(retained, tx["rejoin"]) and not archive.exists()
                and check_id(retained) == check_id(live), "unexpected rollback source")
        # A subsequent undo must still lead to a clean profile. Both old
        # profiles remain untouched, separately from the new rollback target.
        seed(app, previous)
        sync_dir(volume)
        result["retained"] = retained.name
    atomic(inbox / "restore.json", json.dumps(result) + "\n", 0o644)
    request = inbox / ("restore-" + h)
    if request.exists():
        stamp = request.lstat()
        if [stamp.st_ino, stamp.st_mtime_ns] == tx["request"]:
            request.unlink()
    sync_dir(inbox)
    journal.unlink()
    sync_dir(volume)


def quarantine_requests(exc, expected=None):
    candidates = [p for p in inbox.iterdir()
                  if p.name == "backup" or p.name.startswith(("restore-", "rollback-"))]
    if expected is not None:
        candidates = [p for p in candidates if p.name == expected]
    if not candidates:
        return False
    safe = {"unknown backup", "invalid backup", "backup checksum mismatch",
            "wrong profile generation", "invalid request", "confirmation mismatch",
            "incorrect rollback id", "unsafe request", "unexpected rollback",
            "missing rollback candidate", "no migration id", "active profile required"}
    reason = str(exc) if str(exc) in safe else "invalid request or archive"
    if isinstance(exc, PreflightError):
        reason = exc.details["reason"]
    op = os.urandom(16).hex()
    kinds = sorted({p.name.split("-", 1)[0] for p in candidates})
    receipt = dict(status="REJECTED", reason=reason, requests=kinds, operation=op,
                   action="Check the request and backup. Use a new request to retry.")
    # The import receipt and all profile data remain untouched.
    for i, p in enumerate(candidates):
        p.rename(inbox / ("rejected-" + op + "-" + str(i)))
    atomic(inbox / "request-error.json", json.dumps(receipt) + "\n", 0o644)
    print("Rejected file request", reason, op, flush=True)
    return True


def receive(app):
    # Only init and the sandbox signer see this public-key handoff.
    trust = P("/trust")
    for d in ((inbox, volume, trust) if trust.is_dir() else (inbox, volume)):
        require(d.stat().st_uid == os.getuid(), "check Olares volume owner")
        os.chown(d, -1, os.getgid())
        d.chmod(0o770 if app == "hermes" else 0o700)
    for n in ("action", "bundle.zip"):
        (scratch / n).unlink(missing_ok=True)
    for p in (live, previous, archive):
        require(not p.is_symlink(), "invalid state")
    if (volume / ".restore-transaction.json").exists():
        atomic(scratch / "action", "resume")
        return
    try:
        if request_action(app):
            return
    except (ValueError, FileNotFoundError) as exc:
        # No switch is in progress. Do not let typos or conflicting requests
        # permanently prevent the regular, validated bootstrap.
        if not quarantine_requests(exc):
            raise
        (scratch / "action").unlink(missing_ok=True)
    if live.exists() or archive.exists():
        print("Existing profile; skip legacy scan")
        return
    if not any(legacy.iterdir()):
        require(
            not previous.exists() and not (volume / "rejected").exists(),
            "missing legacy profile during recovery",
        )
        print("Fresh installation")
        return
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        code = capture(app, P(tmp))
        atomic(scratch / "action", "import-" + code)
        print("Legacy snapshot ready", code)


def seed(app, dest):
    dest.mkdir(mode=0o700, exist_ok=True)
    require(not dest.is_symlink() and dest.stat().st_uid == os.getuid(), "invalid state owner")
    dest.chmod(0o700)
    w = dest / "workspace"
    require(not w.is_symlink(), "invalid workspace")
    w.mkdir(exist_ok=True)
    cfg = dest / ("openclaw.json" if app == "oc" else "config.yaml")
    require(not cfg.is_symlink(), "invalid config")
    if not cfg.exists():
        atomic(cfg, P("/boot/seed").read_text(), 0o600)
    require(cfg.is_file() and cfg.stat().st_size, "empty config")


def check_id(p):
    f = p / ".offline-id"
    require(f.is_file() and not f.is_symlink(), "no migration id")
    code = f.read_text()
    require(re.fullmatch("[0-9a-f]{64}", code), "invalid migration id")
    return code


def dispatch(app, phase):
    if phase == "receive":
        return receive(app)
    cmd = scratch / "action"
    action = cmd.read_text() if cmd.is_file() else ""
    if action != "backup" and not action.startswith(("restore-", "rollback-")):
        return activate(app)
    try:
        return activate(app)
    except (ValueError, FileNotFoundError, zipfile.BadZipFile,
            sqlite3.DatabaseError, KeyError) as exc:
        # Never suppress transaction failures, a partially switched rollback
        # or damage to the live profile. Those require normal retry/recovery.
        if (volume / ".restore-transaction.json").exists() or not live.is_dir():
            raise
        check_profile(app, live)
        if not quarantine_requests(exc, action):
            raise
        cmd.unlink(missing_ok=True)
        return activate(app)


def activate(app):
    tmp = (P("/runtime") if scratch == P("/scratch") and P("/runtime").is_dir() else scratch) / "private"
    tmp.mkdir(exist_ok=True, mode=0o700)
    tmp.chmod(0o700)
    for d in (live, previous, archive):
        require(not d.is_symlink(), "invalid profile path")
    cmd = scratch / "action"
    action = cmd.read_text() if cmd.is_file() else ""
    if action == "recover-native":
        # The native validator runs as the owner, including on init retries.
        return
    if action == "resume":
        return restore_profile(app)
    if action == "backup":
        return export_profile(app)
    if action.startswith("restore-"):
        return restore_profile(app, action[8:])
    if archive.exists():
        code = check_id(archive)
        require(not action or action == "rollback-" + code, "unexpected rollback")
        if not live.exists() and previous.exists():
            previous.rename(live)
        require(
            live.is_dir() and not previous.exists() and not (live / ".offline-id").exists(),
            "incomplete rollback",
        )
        report("ROLLED_BACK", id=code)
        return
    if action.startswith("rollback-"):
        candidate = live if live.exists() else volume / "rejected"
        require(candidate.is_dir() and not candidate.is_symlink(), "missing rollback candidate")
        code = check_id(candidate)
        require(code == action[9:] and previous.is_dir(), "incorrect rollback id")
        if candidate != live:
            candidate.rename(archive)
            previous.rename(live)
            report("ROLLED_BACK", id=code)
            return
        if (live / ".transfer").is_dir() and not (live / ".transfer").is_symlink():
            shutil.rmtree(live / ".transfer")
        live.rename(archive)
        previous.rename(live)
        report("ROLLED_BACK", id=code)
        return
    if live.exists():
        require(not action, "profile already exists")
        if previous.exists():
            check_id(live)
        seed(app, live)
        print("Keep existing profile")
        return
    if not action:
        require(not previous.exists(), "missing import after interruption")
        seed(app, live)
        report("FRESH")
        return
    code = action[7:]
    bundle = scratch / "bundle.zip"
    require(action.startswith("import-") and digest(bundle) == code, "snapshot checksum mismatch")
    space(volume, bundle.stat().st_size + RESERVE, "profile")
    with tempfile.TemporaryDirectory(prefix=".stage-", dir=volume) as dirname:
        stage = P(dirname)
        unpack(bundle, stage, bundle=True)
        meta = json.loads((stage / "manifest.json").read_text())
        require(meta["format"] == FORMAT and meta["app"] == app, "format")
        data = stage / "payload"
        paths = {p.relative_to(data).as_posix() for p in data.rglob("*") if p.is_file()}
        require(paths and paths == set(meta["sha256"]), "manifest mismatch")
        for n in paths:
            ok = (
                allowed(app, n, False)
                or n == ".transfer/metadata.json"
                or n.startswith(".transfer/")
                and side_source(app, n[10:])
            )
            require(ok and digest(data / n) == meta["sha256"][n], "payload mismatch")
            if n.startswith(".transfer/") and n[10:] in meta["execs"]:
                (data / n).chmod(0o700)
            else:
                (data / n).chmod(0o600)
        db = AGENT_DB if app == "oc" else "state.db"
        counts = history_counts(app, data / db, False)
        require(counts == meta["counts"], "history count mismatch")
        (data / ".transfer").chmod(0o700)
        seed(app, data)
        seed(app, previous)
        atomic(data / ".offline-id", code, 0o600)
        details = dict(id=code, files=len(paths), history=counts, wal=meta["wal"])
        if app == "hermes" and meta.get("backgroundSkipped"):
            details["backgroundSkipped"] = meta["backgroundSkipped"]
        if db not in paths:
            details["historyStatus"] = "NO_DATABASE"
        atomic(data / ".migration.json", json.dumps(details), 0o600)
        report("VERIFYING", **details)
        data.rename(live)
        with contextlib.suppress(PermissionError):
            bundle.unlink()


if __name__ == "__main__":
    os.umask(0o077)
    phase, app = sys.argv[1:]
    try:
        require(phase in ("receive", "activate") and app in ("oc", "hermes"), "invalid mode")
        dispatch(app, phase)
        if phase == "activate":
            action = scratch / "action"
            if action.is_file() and action.read_text().startswith("rollback-"):
                (inbox / action.read_text()).unlink(missing_ok=True)
            target = P("/native")
            if target.is_dir():
                atomic(target / "recovery.py", P("/migration/recovery.py").read_text(), 0o500)
                if (scratch / "check-retry").is_file():
                    atomic(target / "check-retry", "manual-only")
                modules = [P("/migration/shared.py"), P("/migration/" + app + ".py")]
                atomic(target / "validate.py", "\n".join(p.read_text() for p in modules), 0o500)
                if app == "oc" and P("/migration/ttyd").is_file():
                    for name in ("ttyd", "supervise.py"):
                        with tempfile.NamedTemporaryFile(dir=target, delete=False) as out:
                            try:
                                out.write((P("/migration") / name).read_bytes())
                                os.fchmod(out.fileno(), 0o500)
                                out.close()
                                os.replace(out.name, target / name)
                            finally:
                                P(out.name).unlink(missing_ok=True)
    except Exception as exc:
        failure = (
            exc.details if isinstance(exc, PreflightError) else dict(reason=type(exc).__name__)
        )
        if isinstance(exc, RuleError):
            failure["reason"] = re.sub("[^a-z0-9]+", "-", str(exc).lower()).strip("-")
        if isinstance(exc, sqlite3.DatabaseError):
            failure["reason"] = "database-check"
        with contextlib.suppress(Exception):
            report("REJECTED", phase=phase, recovery="repair-and-restart", **failure)
        sys.exit("Migration halted: " + failure["reason"])
