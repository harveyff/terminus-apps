OC = False


def hermes_auth(root, src, report):
    from hermes_cli.auth import AUTH_STORE_VERSION

    old = read_json(src / "auth.json")
    pool = {}
    providers = {}

    def compatible(provider, d):
        return (
            provider in ("openai-codex", "anthropic", "nous", "google-gemini-cli", "xai-oauth")
            and all(key_ok(d.get(n)) for n in ("access_token", "refresh_token"))
            and valid_until(d.get("expires_at_ms") or d.get("expires_at"))
        )

    for name, entries in (old.get("credential_pool") or {}).items():
        if not ident(name) or not isinstance(entries, list):
            continue
        for d in maps(*entries):
            if (
                d.get("auth_type") == "api_key"
                and key_ok(d.get("access_token"))
                or d.get("auth_type") == "oauth"
                and compatible(name, d)
            ) and (not d.get("base_url") or endpoint(d["base_url"])):
                cred = fields(d, "id label auth_type priority access_token base_url")
                if d["auth_type"] == "oauth":
                    cred.update(fields(d, "refresh_token expires_at expires_at_ms last_refresh"))
                cred.update(source="manual")
                pool.setdefault(name, []).append(cred)
                report["authImported"] += 1
            else:
                report["authSkipped"] += 1
    for name, d in (old.get("providers") or {}).items():
        if type(d) != dict:
            continue
        t = d.get("tokens", d)
        if isinstance(t, dict) and compatible(name, t):
            clean = fields(
                t, "access_token refresh_token expires_at expires_at_ms token_type scope"
            )
            providers[name] = dict(tokens=clean) if "tokens" in d else clean
            report["authImported"] += 1
        else:
            report["authSkipped"] += 1
    if providers or pool:
        put(
            root / "auth.json",
            dict(version=AUTH_STORE_VERSION, providers=providers, credential_pool=pool),
        )


def hermes_jobs(root, src, meta, report, review, stopped=False):
    old = read_json(src / "cron/jobs.json")
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    jobs = []
    ids = set()
    active = {
        r.get("job_id")
        for r in meta["history"]
        if r.get("status") in ("running", "claimed") or r.get("handoff_pending")
    }
    enabled = set()
    for j in old if type(old) == list else old.get("jobs", []):
        if (
            type(j) != dict
            or not ident(j.get("id"))
            or j.get("id") in ids
            or not isinstance(j.get("schedule"), dict)
            or j.get("no_agent")
            or j.get("script")
            or not (j.get("prompt") or j.get("skill") or j.get("skills"))
        ):
            reject_job(root, j, review, report)
            continue
        ids.add(j["id"])
        job = fields(
            j,
            "id name prompt skills skill schedule repeat schedule_display created_at last_run_at last_status last_error timezone model provider",
        )
        job.update(
            enabled=False,
            state="paused",
            paused_at=now,
            paused_reason="Migrated. Check paths and delivery before resuming.",
            next_run_at=None,
            skip_missed_on_resume=True,
            deliver="local",
            origin=None,
        )
        if "prompt" in job:
            job["prompt"] = rewrite(job["prompt"], False)
        if j.get("workdir"):
            path = rewrite(j["workdir"], False)
            if (
                isinstance(path, str)
                and P(path).is_relative_to(root / "workspace")
                and ".." not in P(path).parts
            ):
                job["workdir"] = path
            else:
                reject_job(root, j, review, report)
                continue
        if j.get("deliver", "local") != "local" or j.get("origin") or j.get("failure_deliver"):
            put(
                root / ".migration-review/delivery" / (j["id"] + ".json"),
                fields(j, "deliver origin failure_deliver"),
            )
            report["deliveryReview"] += 1
        reason, nxt = decide(j, False, root, stopped, active)
        if not reason and job.get("workdir") and not P(job["workdir"]).is_dir():
            reason = "missing-workdir"
        if not reason:
            job.update(
                enabled=True, state="scheduled", next_run_at=nxt, paused_at=None, paused_reason=None
            )
            job.pop("skip_missed_on_resume", None)
            job["enabled_toolsets"] = j.get("enabled_toolsets") or []
            enabled.add(job["id"])
        else:
            job["paused_reason"] = "Migration: " + reason
            if reason == "originally-inactive" and j.get("state") in ("completed", "cancelled"):
                job["state"] = j["state"]
        note_task(j, reason, report, review)
        jobs.append(job)
    if jobs:
        put(root / "cron/jobs.json", dict(jobs=jobs, updated_at=now))
        from cron.jobs import list_jobs

        if {j["id"] for j in list_jobs(False)} != enabled or len(list_jobs(True)) != len(jobs):
            raise ValueError("task state")
    if meta["history"]:
        from cron.executions import _connect

        with contextlib.closing(_connect()) as c, c:
            for row in meta["history"]:
                if row.get("status") not in (
                    "completed",
                    "failed",
                    "unknown",
                    "cancelled",
                    "missed",
                ) or not row.get("finished_at"):
                    report["historySkipped"] += 1
                    continue
                r = fields(row, "id job_id source status claimed_at started_at finished_at error")
                r.update(pid=0, process_id="migration", handoff_pending=0)
                c.execute("delete from executions where id=?", (r["id"],))
                insert_row(c, "executions", r)
                report["historyImported"] += 1
    history_files(root, src, report)


def hermes_providers(old):
    # Legacy save_config rewrites custom_providers to a mapping on restart.
    saved = old.get("providers")
    if isinstance(saved, dict):
        for key, d in saved.items():
            if not isinstance(d, dict) or not ident(key):
                continue
            url = d.get("base_url") or d.get("api")
            if not endpoint(url):
                continue
            model = d.get("default_model") or d.get("model")
            item = dict(name=key, base_url=url, api_key=d.get("api_key"))
            if isinstance(model, str) and model.strip():
                item["model"] = model
            yield item
    custom = old.get("custom_providers")
    if isinstance(custom, list):
        yield from maps(*custom)


def native(root, src, meta, report, review):
    old = {}
    if (src / "config.yaml").exists():
        from ruamel.yaml import YAML

        old = YAML(typ="safe", pure=True).load((src / "config.yaml").read_text("utf-8-sig")) or {}
    path = root / "config.yaml"
    cfg = read_json(path)
    env = environment(src / ".env")
    values = []
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        if not os.getenv("MIGRATE_" + key):
            continue
        if env.get(key) and env[key] != os.environ["MIGRATE_" + key]:
            review.append(dict(kind="setting", setting=key, reason="prefer-managed-secret"))
        env.pop(key, None)
        report["managedKeys"] += 1
    for key in (
        "API_SERVER_ENABLED",
        "HERMES_API_SERVER_KEY",
        "API_SERVER_CORS_ORIGINS",
        "API_SERVER_MODEL_NAME",
    ):
        if os.getenv("MIGRATE_" + key, "").lower() not in ("", "0", "false", "no", "off"):
            review.append(dict(kind="setting", setting=key, reason="retired-private-api"))
    for k, v in env.items():
        if k in API_KEYS and re.fullmatch(r"[a-zA-Z0-9_=.:+/~-]+", v):
            values.append(k + "=" + v + "\n")
            report["apiKeys"] += 1
    gateway = read_json(src / "gateway.json")
    gw = old.get("gateway") or {}
    channels(
        cfg,
        [gateway.get("platforms"), gw.get("platforms"), old.get("platforms"), gw],
        env,
        report,
        False,
        old,
        src,
        review,
        values,
    )
    pending_channels(
        root,
        [gateway.get("platforms"), gw.get("platforms"), old.get("platforms")],
        env,
        review,
        report,
    )
    if values:
        put(root / ".env", "".join(values), False)
    seen = set()
    for d in hermes_providers(old):
        if (
            not ident(d.get("name"))
            or d["name"].lower() in seen
            or not endpoint(d.get("base_url"))
            or not key_ok(d.get("api_key"))
        ):
            continue
        seen.add(d["name"].lower())
        cfg.setdefault("custom_providers", []).append(fields(d, "name base_url api_key model"))
        report["providers"] += 1
    put(path, cfg)
    hermes_auth(root, src, report)
    hermes_jobs(root, src, meta, report, review, globally_stopped(old, src))


"""Migrate the staged session DB with this exact Hermes runtime. Don't start tools."""
import os, sys, json, tempfile, sqlite3, contextlib, shutil
from pathlib import Path

base = Path("/opt/data")
live = base / "live"
if not live.is_dir() or live.is_symlink():
    raise SystemExit("Profile unavailable. Check migration/result.json and restart the app.")
marker = live / ".offline-id"


def upgrade_ssh_defaults():
    # Older charts set both options in a runtime source patch.
    # Preserve explicit choices and leave unrelated terminal backends alone.
    from ruamel.yaml import YAML

    cfg = live / "config.yaml"
    if cfg.is_symlink() or not cfg.is_file():
        raise ValueError("invalid Hermes config")
    y = YAML(typ="safe", pure=True)
    data = y.load(cfg.read_text())
    term = data.get("terminal", {}) if isinstance(data, dict) else {}
    if (
        not isinstance(term, dict)
        or term.get("backend") != "ssh"
        or term.get("ssh_host") != "sandbox"
    ):
        return
    missing = [k for k in ("ssh_sync_files", "ssh_passthrough_env") if k not in term]
    if not missing:
        return
    try:
        doc = json.loads(cfg.read_text())
    except json.JSONDecodeError:
        # Round-trip YAML to keep comments and user settings.
        y = YAML()
        doc = y.load(cfg.read_text())
        as_json = False
    else:
        as_json = True
    for k in missing:
        doc["terminal"][k] = False
    with tempfile.NamedTemporaryFile("w", dir=live, delete=False) as f:
        if as_json:
            json.dump(doc, f, ensure_ascii=False, indent=2)
        else:
            y.dump(doc, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, cfg)


upgrade_ssh_defaults()
if not marker.is_file():
    raise SystemExit()
assert (base / "previous").is_dir() and not (base / "rolled-back").exists()
os.umask(0o077)


def publish(status, **details):
    with tempfile.NamedTemporaryFile("w", dir="/inbox", delete=False) as f:
        json.dump(dict(status=status, **details), f, sort_keys=True)
        os.fchmod(f.fileno(), 0o644)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, "/inbox/result.json")


details = json.loads((live / ".migration.json").read_text())
if details["id"] != (live / ".offline-id").read_text():
    raise ValueError("migration id mismatch")
if (live / ".verified").exists():
    if (live / ".transfer").exists():
        shutil.rmtree(live / ".transfer")
    publish("IMPORTED", **details)
    raise SystemExit()
os.environ.update(HOME=str(live), HERMES_HOME=str(live), XDG_CACHE_HOME="/tmp/cache")
sys.path.insert(0, "/opt/hermes")


def stats():
    with contextlib.closing(
        sqlite3.connect((live / "state.db").as_uri() + "?mode=ro", uri=True)
    ) as c:
        if c.execute("pragma quick_check").fetchall() != [("ok",)]:
            raise ValueError("integrity")
        return [
            c.execute("select count(*) from " + t).fetchone()[0] for t in ("sessions", "messages")
        ]


def reject_candidate(exc):
    # No main container has started. Preserve one failed candidate for inspection.
    # Only a new Pod can re-read the immutable original. An init-container retry
    # alone must never publish a blank profile or re-apply partially restored tasks.
    failed = base / "rejected"
    recovery = "inspect"
    if not (live / ".verified").exists() and not failed.exists() and not failed.is_symlink():
        try:
            live.rename(failed)
            recovery = "restart-pod"
        except OSError:
            pass
    publish(
        "REJECTED", phase="native", reason=type(exc).__name__, recovery=recovery, id=details["id"]
    )
    raise SystemExit("Native migration check failed: " + type(exc).__name__)


try:
    (live / ".validating").touch(exist_ok=False)
except OSError as exc:
    reject_candidate(exc)

try:
    restore_assets(live, details)
    if (live / "state.db").exists():
        before = stats()
        config = json.dumps(
            {
                k: v
                for k, v in json.loads((live / "config.yaml").read_text()).items()
                if k not in ("custom_providers", "platforms")
            }
        )
        with contextlib.closing(sqlite3.connect(live / "state.db")) as conn:
            conn.execute("pragma trusted_schema=off")
            for key, val in conn.execute(
                "select key,value from state_meta where key glob 'gateway.local_policy.v1:*'"
            ).fetchall():
                item = json.loads(val)
                item["policy"]["config_json"] = config
                from gateway.session_policy import restore_policy

                restore_policy(item["policy"])
                conn.execute("update state_meta set value=? where key=?", (json.dumps(item), key))
            conn.commit()
        from persistence_assembly import open_persistence, profile_scope

        db = open_persistence(profile_scope(), eager=True)
        db.close()
        if before != stats():
            raise ValueError("history changed")
        print("PASS Hermes native DB migration", before)

    if (live / ".transfer").exists():
        shutil.rmtree(live / ".transfer")
    (live / ".verified").write_text("ok")
    (live / ".validating").unlink(missing_ok=True)
    publish("IMPORTED", **details)
    print("Verified", json.dumps(details, sort_keys=True), flush=True)
except Exception as exc:
    if (live / ".verified").exists():
        raise
    reject_candidate(exc)
