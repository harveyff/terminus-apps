OC = True


def oc_profiles(c, src, meta, report):
    stores = [read_json(src / "agents/main/agent/auth-profiles.json")] + [
        json.loads(s) for s in meta["profiles"]
    ]
    profiles = {}
    for store in maps(*stores):
        for k, item in store.get("profiles", {}).items():
            ok = False
            if (
                type(item) == dict
                and re.fullmatch(r"[\w.-]+:[\w.@+-]{1,200}", k)
                and ident(item.get("provider"))
                and k.split(":")[0] == item["provider"]
            ):
                if item.get("type") == "api_key" and key_ok(item.get("key")):
                    profiles[k] = fields(item, "type provider key")
                    ok = True
                elif (
                    item.get("type") == "oauth"
                    and item["provider"] in ("openai-codex", "anthropic", "google-gemini-cli")
                    and all(key_ok(item.get(n)) for n in ("access", "refresh"))
                    and type(item.get("expires")) in (int, float)
                    and item["expires"] > 1e12
                    and valid_until(item["expires"])
                ):
                    profiles[k] = fields(
                        item, "type provider access refresh expires email accountId"
                    )
                    ok = True
            if not ok:
                report["authSkipped"] += 1
    if profiles:
        # This is a clean store. Native readers fall back to legacy-main
        # when auth.sharedStore has not been published by the first gateway.
        c.execute(
            "insert or replace into config_machine_state(state_key,value_json,updated_at_ms) values(?,?,?)",
            ("auth.sharedStore", json.dumps(dict(location="state-db")), int(time.time() * 1000)),
        )
        c.execute(
            "insert or replace into config_machine_state(state_key,value_json,updated_at_ms) values(?,?,?)",
            (
                "authProfiles.store",
                json.dumps(dict(version=1, profiles=profiles)),
                int(time.time() * 1000),
            ),
        )
    report["authImported"] = len(profiles)


def oc_jobs(c, root, src, meta, report, review):
    binding = c.execute(
        "select value_json from config_machine_state where state_key='cron.defaultStoreKey'"
    ).fetchone()
    partitions = [r[0] for r in c.execute("select distinct store_key from cron_jobs")]
    if not binding and len(partitions) > 1:
        raise ValueError("ambiguous store")
    store = json.loads(binding[0]) if binding else (partitions or [str(root / "cron/jobs.json")])[0]
    if not isinstance(store, str) or not store:
        raise ValueError("invalid binding")
    builtin = {
        r[0]
        for r in c.execute(
            "select name from cron_jobs where store_key=? and name='Memory Dreaming Promotion'",
            (store,),
        )
    }
    stopped = globally_stopped(read_json(src / "openclaw.json"), src)
    active = {r.get("job_id") for r in meta["history"] if r.get("status") == "running"}
    jobs = []
    for r in meta["jobs"]:
        j = json.loads(r["job_json"])
        if "enabled" in r and r["enabled"] != 1:
            j["enabled"] = False
        if r.get("state_json"):
            j["state"] = json.loads(r["state_json"])
        jobs.append(j)
    legacy = read_json(src / "cron/jobs.json")
    jobs.extend(legacy if type(legacy) == list else legacy.get("jobs", []))
    ids = set()
    for j in jobs:
        if (
            type(j) != dict
            or not ident(j.get("id"))
            or j.get("agentId", "main") != "main"
            or type(j.get("payload")) != dict
            or j["payload"].get("kind") not in ("agentTurn", "systemEvent")
            or type(j.get("schedule")) != dict
            or j["schedule"].get("kind") not in ("at", "every", "cron")
            or j.get("sessionTarget") not in ("isolated", "main")
            or not j.get("name")
        ):
            reject_job(root, j, review, report)
            continue
        if j["id"] in ids:
            continue
        if (
            j.get("pluginCommand")
            or j.get("owner")
            or j.get("declarationKey")
            or j["name"] in builtin
        ):
            reject_job(root, j, review, report)
            continue
        ids.add(j["id"])
        data = fields(
            j,
            "id agentId name description deleteAfterRun createdAtMs updatedAtMs schedule sessionTarget wakeMode",
        )
        reason, nxt = decide(j, True, root, stopped, active)
        data["enabled"] = not reason
        note_task(j, reason, report, review)
        payload = data["payload"] = fields(
            j["payload"], "kind message text model thinking timeoutSeconds lightContext"
        )
        if not reason:
            payload["toolsAllow"] = j["payload"].get("toolsAllow", [])
        elif payload["kind"] == "agentTurn":
            payload["toolsAllow"] = []
        for k in ("message", "text"):
            if k in payload:
                payload[k] = rewrite(payload[k], True)
        data["delivery"] = {"mode": "none"}
        if (j.get("delivery") or {}).get("mode", "none") != "none":
            put(root / ".migration-review/delivery" / (j["id"] + ".json"), j["delivery"])
            report["deliveryReview"] += 1
        state = fields(
            j.get("state") or {},
            "lastRunAtMs lastRunStatus lastStatus lastDurationMs lastError consecutiveErrors lastDelivered lastDeliveryStatus",
        )
        if nxt:
            state["nextRunAtMs"] = nxt
        updated = data.pop("updatedAtMs", None) or int(time.time() * 1000)
        c.execute("delete from cron_jobs where store_key=? and job_id=?", (store, j["id"]))
        insert_row(
            c,
            "cron_jobs",
            dict(
                store_key=store,
                job_id=j["id"],
                name=data["name"],
                enabled=int(data["enabled"]),
                agent_id="main",
                payload_kind=payload["kind"],
                job_json=json.dumps(data),
                state_json=json.dumps(state),
                sort_order=len(ids) - 1,
                updated_at=updated,
                runtime_updated_at_ms=updated,
            ),
        )
    for row in meta["history"]:
        if (
            row.get("status") not in ("ok", "error", "skipped", "interrupted", "superseded")
            or row.get("finished_at_ms") is None
        ):
            report["historySkipped"] += 1
            continue
        r = fields(
            row,
            "receipt_id job_id config_revision agent_id status started_at_ms finished_at_ms error_text",
        )
        r.update(store_key=store, owner_pid=0, cursor_id=report["historyImported"] + 1)
        c.execute("delete from cron_run_receipts where receipt_id=?", (r["receipt_id"],))
        insert_row(c, "cron_run_receipts", r)
        report["historyImported"] += 1


def native(root, src, meta, report, review):
    path = root / "openclaw.json"
    cfg = read_json(path)
    old = read_json(src / "openclaw.json")
    env = environment(src / ".env", old.get("env"))
    for k, v in env.items():
        if k in API_KEYS:
            cfg.setdefault("env", {}).setdefault("vars", {})[k] = v
            report["apiKeys"] += 1
    channels(cfg, [old.get("channels")], env, report, True, old, src, review)
    pending_channels(root, [old.get("channels")], env, review, report)
    cfg.setdefault("cron", {})["skipMissedJobs"] = True
    for k, d in old.get("models", {}).get("providers", {}).items():
        if (
            not ident(k)
            or type(d) != dict
            or not endpoint(d.get("baseUrl"))
            or not key_ok(d.get("apiKey"))
            or d.get("api")
            not in (
                "openai-completions",
                "openai-responses",
                "anthropic-messages",
                "google-generative-ai",
            )
        ):
            continue
        models = [
            fields(m, "id name")
            for m in maps(*d.get("models", []))
            if key_ok(m.get("id")) and key_ok(m.get("name"))
        ]
        if not models:
            continue
        cfg["models"]["providers"][k] = dict(fields(d, "baseUrl apiKey api"), models=models)
        report["providers"] += 1
    put(path, cfg)
    with contextlib.closing(sqlite3.connect(root / "state/openclaw.sqlite")) as c, c:
        oc_profiles(c, src, meta, report)
        oc_jobs(c, root, src, meta, report, review)
    history_files(root, src, report)


def discord_available(home):
    """Use OpenClaw's own installed-plugin index, never an extracted legacy package."""
    if P("/app/dist/extensions/discord/index.js").is_file():
        return True
    try:
        db = (home / "state/openclaw.sqlite").as_uri() + "?mode=ro"
        with contextlib.closing(sqlite3.connect(db, uri=True, timeout=0.5)) as c:
            row = c.execute(
                "select value_json from config_machine_state where state_key='plugins.installedIndex'"
            ).fetchone()
        if not row:
            return False
        index = json.loads(row[0])["index"]
        for item in index["plugins"]:
            if item.get("pluginId") != "discord" or item.get("packageName") != "@openclaw/discord":
                continue
            source = P(item["source"])
            if source.is_file() and source.resolve().is_relative_to((home / "npm").resolve()):
                return True
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError):
        pass
    return False


def defer_discord(home, meta):
    """Publish a truthful, retry-safe receipt if the official adapter is unavailable."""
    path = home / ".migration-review/index.json"
    review = read_json(path)
    item = dict(kind="channel", channel="discord", reason="plugin-unavailable")
    if item not in review["items"]:
        counts = review["counts"]
        counts["channelsEnabled"] -= 1
        for k in ("channelsDisabled", "channelsReview"):
            counts[k] = counts.get(k, 0) + 1
        review["items"].append(item)
        put(path, review)
    meta["assets"] = review["counts"]
    meta["review"] = public_review(review["items"])
    put(home / ".migration.json", meta)
    cfg = read_json(home / "openclaw.json")
    cfg["channels"]["discord"]["enabled"] = False
    put(home / "openclaw.json", cfg)
    print("Discord plugin unavailable, retained disabled for review", flush=True)


def await_discord(home, proc):
    # The health endpoint becomes ready before the official plugin install transaction commits.
    if (
        home != live
        or read_json(home / "openclaw.json").get("channels", {}).get("discord", {}).get("enabled")
        is not True
    ):
        return
    if any(
        x.get("reason") == "plugin-unavailable" and x.get("channel") == "discord"
        for x in read_json(home / ".migration-review/index.json")["items"]
    ):
        return False
    end = time.monotonic() + 85
    while time.monotonic() < end:
        if proc.poll() is not None:
            raise RuntimeError("gateway stopped during plugin preparation")
        if discord_available(home):
            print("Discord adapter indexed before activation", flush=True)
            return True
        time.sleep(1)
    return False


"""Prove a new OpenClaw store can open before accepting its import."""
from pathlib import Path as P
import json, os, signal, shutil, subprocess, tempfile, urllib.request, time

base = P("/home/node/.openclaw")
live = base / "live"
if not live.is_dir() or live.is_symlink():
    raise SystemExit("Profile unavailable. Check migration/result.json and restart the app.")
receipt = live / ".offline-id"
if not receipt.is_file():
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


def ready(home):
    env = dict(
        os.environ,
        npm_config_cache="/tmp/agent-cache/npm",
        OPENCLAW_SKIP_CHANNELS="1",
        OPENCLAW_SKIP_CRON="1",
        OPENCLAW_STATE_DIR=str(home),
        OPENCLAW_CONFIG_PATH=str(home / "openclaw.json"),
        HOME="/home/node",
        XDG_CACHE_HOME="/tmp/cache",
        XDG_CONFIG_HOME="/tmp/config",
    )
    proc = subprocess.Popen(
        ["node", "/app/openclaw.mjs", "gateway", "run"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(140):
            if proc.poll() is not None:
                raise RuntimeError("exit " + str(proc.returncode))
            try:
                with urllib.request.urlopen("http://127.0.0.1:18789/readyz", timeout=2) as f:
                    if f.status == 200:
                        break
            except OSError:
                pass
            time.sleep(0.5)
        else:
            raise TimeoutError()
        return await_discord(home, proc)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(40)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise


def check():
    if not (live / "state/openclaw.sqlite").is_file():
        print("Initializing clean global store", flush=True)
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            temp = P(tmp)
            cfg = json.loads((live / "openclaw.json").read_text())
            cfg["agents"]["defaults"]["workspace"] = str(temp / "workspace")
            (temp / "openclaw.json").write_text(json.dumps(cfg))
            ready(temp)
            if not (temp / "state/openclaw.sqlite").is_file():
                raise RuntimeError("missing global DB")
            (temp / "client").rename(live / "client")
            (temp / "state").rename(live / "state")
    restore_assets(live, details)
    print("Opening migrated history", flush=True)
    if ready(live) is False:
        defer_discord(live, details)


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
    check()
    print("PASS migrated gateway ready")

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
