"""Merge the restricted transfer set before the new gateway starts."""

import re, os, json, stat, sqlite3, tempfile, contextlib, shutil, hashlib, time, datetime, sys
from pathlib import Path as P
from urllib.parse import urlsplit
from collections import Counter


def read_json(path, default=None):
    if not path.is_file():
        return {} if default is None else default
    return json.loads(path.read_text("utf-8-sig"))


def put(path, data, as_json=True):
    path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    if path.is_symlink():
        raise ValueError("link")
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        if as_json:
            json.dump(data, f, ensure_ascii=False, allow_nan=False)
        else:
            f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def key_ok(s):
    return (
        isinstance(s, str)
        and 0 < len(s) <= 16384
        and s.strip() == s
        and not any(x in s for x in ("\n", "\r", "\x00", "\x24{", "://", "<redacted>"))
        and s not in ("olares", "default", "REDACTED", "***", "__OPENCLAW_REDACTED__")
    )


def ident(s):
    return (
        isinstance(s, str)
        and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,80}", s)
        and s.lower()
        not in (
            "__proto__",
            "constructor",
            "prototype",
            "olares",
            "router",
            "default-chat",
            "custom",
        )
    )


def endpoint(url):
    if not isinstance(url, str):
        return False
    try:
        u = urlsplit(url)
    except ValueError:
        return False
    return (
        u.scheme == "https"
        and u.hostname
        and not u.username
        and not u.password
        and not u.query
        and not u.fragment
        and not any(x in url for x in ("\n", "\r", "\x24{"))
    )


API_KEYS = (
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "OPENROUTER_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "MINIMAX_API_KEY",
    "GROQ_API_KEY",
    "MISTRAL_API_KEY",
    "DEEPSEEK_API_KEY",
    "XAI_API_KEY",
    "TOGETHER_API_KEY",
    "DASHSCOPE_API_KEY",
    "ZAI_API_KEY",
    "TAVILY_API_KEY",
    "BRAVE_API_KEY",
    "FIRECRAWL_API_KEY",
    "EXA_API_KEY",
    "PERPLEXITY_API_KEY",
    "MOONSHOT_API_KEY",
    "COHERE_API_KEY",
)
BOT_KEYS = (
    "TELEGRAM_BOT_TOKEN",
    "DISCORD_BOT_TOKEN",
    "SLACK_BOT_TOKEN",
    "SLACK_APP_TOKEN",
    "FEISHU_APP_SECRET",
    "FEISHU_APP_ID",
    "WHATSAPP_TOKEN",
)


def environment(path, old=None):
    options = {}
    if path.exists():
        for line in path.read_text("utf-8-sig").splitlines():
            m = re.fullmatch(r"\s*(?:export\s+)?(\w+)\s*=\s*(.*)", line)
            if not m:
                continue
            k, v = m.groups()
            v = v.strip()
            if v and v[:1] in ("'", '"') and v.endswith(v[:1]):
                v = v[1:-1]
            else:
                v = v.split(" #", 1)[0].strip()
            if key_ok(v):
                options[k] = v
    if type(old) == dict:
        for src in (old.get("vars"), old):
            if type(src) == dict:
                options.update({k: v for k, v in src.items() if key_ok(v)})
    return {k: v for k, v in options.items() if k in API_KEYS + BOT_KEYS}


def rewrite(value, oc):
    if not isinstance(value, str):
        return value
    start = "/home/node/.openclaw" if oc else "/opt/data"
    return re.sub(
        r"(?<![\w.-])" + re.escape(start) + r"/(?!live/)(workspace|memories|skills)(?=/|\s|$)",
        start + r"/live/\1",
        value,
    )


def skill_hash(root):
    h = hashlib.md5(usedforsecurity=False)
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(root)).encode())
            with p.open("rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
    return h.hexdigest()


def skill_name(path):
    text = path.read_text("utf-8-sig", errors="replace")[:16384]
    name = re.search(r"(?m)^name:\s*([^\r\n]+)", text)
    return (name.group(1).strip().strip("\"'") if name else path.parent.name).casefold()


def skills(root, src, oc, report, review):
    bundled = P("/app/skills" if oc else "/opt/hermes/skills")
    known = {
        k for f in bundled.rglob("SKILL.md") for k in (f.parent.name.casefold(), skill_name(f))
    }
    manifest = {}
    mf = src / "skills/.bundled_manifest"
    if mf.is_file() and not oc:
        for line in mf.read_text().splitlines():
            k, _, v = line.partition(":")
            if k:
                manifest[k] = v
    for prefix in ("workspace/skills", "skills"):
        start = src / prefix
        for md in sorted(start.rglob("SKILL.md")):
            folder = md.parent
            if folder == start:
                continue
            rel = folder.relative_to(start)
            if any((p / "SKILL.md").is_file() for p in folder.parents if p.is_relative_to(start)):
                continue
            name = skill_name(md)
            key = folder.name
            if not oc and manifest.get(key) and manifest[key] == skill_hash(folder):
                report["bundledSkipped"] += 1
                continue
            reason = ""
            if not ident(name) or name in known or key.casefold() in known:
                reason = "conflict"
            elif key.startswith("olares-"):
                reason = "platform"
            elif any(
                re.search(
                    rb"(?i)\b(?:docker|podman|linuxbrew|brew)\b|/var/run/docker\.sock",
                    read_prefix(f),
                )
                for f in folder.rglob("*")
                if f.is_file() and f.stat().st_size < 2097152
            ):
                reason = "dependency"
            dest = root / (prefix if oc else "skills") / rel
            if reason:
                dest = root / ".migration-review" / prefix / rel
                review.append(
                    {"kind": "skill", "reason": reason, "path": str(dest.relative_to(root))}
                )
                report["skillsReview"] += 1
            else:
                known.update((name, key.casefold()))
                report["skillsInstalled"] += 1
            if dest.exists():
                if skill_hash(folder) != skill_hash(dest):
                    raise ValueError("skill conflict on retry")
            else:
                dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
                    work = P(tmp) / "skill"
                    shutil.copytree(folder, work)
                    work.rename(dest)


def public_review(items):
    """Summarize only known fields. Never export prompts, arguments or environment values."""
    result = []
    for index, item in enumerate(items, start=1):
        kind = item.get("kind")
        row = {"kind": kind, "index": index, "reason": item.get("reason", "review")}
        if kind in ("channel", "setting"):
            row.update({k: item[k] for k in ("channel", "action", "path", "setting") if k in item})
        elif kind in ("job", "skill"):
            label = str(item.get("id") or P(item.get("path", "")).name)
            if re.fullmatch(r"[A-Za-z0-9_.-]{1,48}", label) and not re.search(
                r"(?i)(?:^sk-|token|key|secret|password|[A-Za-z0-9]{24,})", label
            ):
                row["reference"] = label
            row["action"] = ("Check schedule, permissions and delivery before enabling"
                             if kind == "job" else "Check conflicts and dependencies before enabling")
        else:
            continue
        result.append(row)
    return result


def restore_assets(root, details):
    src = root / ".transfer"
    if not src.is_dir():
        if "assets" not in details and not (root / ".verified").is_file():
            raise ValueError("missing transfer")
        return
    meta = read_json(src / "metadata.json")
    report = Counter()
    review = []
    skills(root, src, OC, report, review)
    native(root, src, meta, report, review)
    put(root / ".migration-review/index.json", dict(counts=dict(report), items=review))
    details.update(assets=dict(report), secondaryWal=meta["sqliteWal"])
    details["review"] = public_review(review)
    put(root / ".migration.json", details)
    shutil.rmtree(src)


def insert_row(c, table, row):
    allowed = {col[1] for col in c.execute("pragma table_info(" + table + ")")}
    keys = sorted(k for k in row if k in allowed and re.fullmatch("[a-z_]+", k))
    c.execute(
        "insert into "
        + table
        + " ("
        + ",".join(keys)
        + ") values ("
        + ",".join("?" for k in keys)
        + ")",
        [row[k] for k in keys],
    )


def fields(d, names):
    return {k: d[k] for k in names.split() if k in d}


def maps(*items):
    return [d for d in items if type(d) == dict]


def valid_until(value):
    if isinstance(value, str) and not value.isdigit():
        try:
            return (
                datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
                > time.time() + 60
            )
        except (ValueError, OverflowError, OSError):
            return False
    if not isinstance(value, (int, float, str)) or not str(value).split(".")[0].isdigit():
        return False
    n = float(value)
    return n > (time.time() + 60) * (1000 if n > 1e11 else 1)


def history_files(root, src, report):
    for path in (src / "cron").rglob("*"):
        if path.is_file() and path.name != "jobs.json":
            dest = root / ".migration-review" / path.relative_to(src)
            if not dest.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dest)
                dest.chmod(0o600)
            report["historyFiles"] += 1


def reject_job(root, item, review, report):
    report["jobsReview"] += 1
    dest = root / ".migration-review/jobs" / (str(report["jobsReview"]) + ".json")
    put(dest, item)
    review.append(dict(kind="job", reason="unsupported", path=str(dest.relative_to(root))))


"""Carry forward effective state without reissuing old grants."""


def acl_env(src):
    values = {}
    f = src / ".env"
    if f.is_file():
        for line in f.read_text("utf-8-sig").splitlines():
            m = re.fullmatch(
                r"\s*(?:export\s+)?((?:TELEGRAM|DISCORD|GATEWAY|OPENCLAW)_[A-Z_0-9]+)\s*=\s*(.*)",
                line,
            )
            if not m:
                continue
            k, v = m.groups()
            v = v.split(" #", 1)[0].strip()
            if v and v[0] in ("'", '"') and v.endswith(v[0]):
                v = v[1:-1]
            values[k] = v
    return values


def allowed_ids(raw):
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list) or not raw or len(raw) > 1024:
        return []
    ids = [str(x).strip() for x in raw]
    if not all(re.fullmatch(r"[1-9]\d{0,19}", v, re.ASCII) for v in ids):
        return []
    return list(dict.fromkeys(ids))


def channel_acl(oc, name, d, old, flags, conf, values):
    if oc:
        if set(d) - set(
            "enabled token botToken name dmPolicy allowFrom groupPolicy groupAllowFrom dm streaming historyLimit dmHistoryLimit textChunkLimit".split()
        ):
            return "custom-settings"
        if (
            old.get("bindings")
            or old.get("commands", {}).get("allowFrom")
            or old.get("channels", {}).get("defaults")
        ):
            return "inherited-policy"
        plugins = old.get("plugins") or {}
        if (
            plugins.get("enabled") is False
            or name in (plugins.get("deny") or [])
            or plugins.get("allow")
            and name not in plugins["allow"]
            or (plugins.get("entries", {}).get(name) or {}).get("enabled") is False
        ):
            return "plugin-disabled"
        dm = d.get("dm") or {}
        if (
            not isinstance(dm, dict)
            or set(dm) - {"policy", "enabled", "allowFrom"}
            or dm.get("enabled", True) is not True
        ):
            return "nested-policy"
        if dm and ("dmPolicy" in d or "allowFrom" in d):
            return "conflicting-policy"
        ids = allowed_ids(d.get("allowFrom", dm.get("allowFrom")))
        if d.get("dmPolicy", dm.get("policy")) != "allowlist" or not ids:
            return "recipient-policy"
        gp = d.get("groupPolicy", "allowlist")
        if gp not in ("allowlist", "disabled"):
            return "group-policy"
        groups = allowed_ids(d.get("groupAllowFrom"))
        if d.get("groupAllowFrom") and not groups:
            return "group-policy"
        conf.update(dmPolicy="allowlist", allowFrom=ids, groupPolicy=gp)
        if groups:
            conf["groupAllowFrom"] = groups
        for k in ("name", "historyLimit", "dmHistoryLimit", "textChunkLimit"):
            if k in d:
                conf[k] = d[k]
    else:
        if (
            set(d) - {"enabled", "token", "extra", "home_channel"}
            or d.get("extra")
            or d.get("home_channel")
        ):
            return "adapter-settings"
        if old.get(name) or (old.get("gateway") or {}).get("profiles"):
            return "inherited-policy"
        prefix = name.upper() + "_"
        local = prefix + "ALLOWED_USERS"
        for k, v in flags.items():
            if (
                k.startswith((prefix, "GATEWAY_"))
                and k not in (local, prefix + "BOT_TOKEN", "GATEWAY_ALLOWED_USERS")
                and v.lower() not in ("", "0", "false", "no", "off")
            ):
                if any(
                    s in k
                    for s in (
                        "ALLOW",
                        "HOME_CHANNEL",
                        "PROXY",
                        "POLICY",
                        "ROLE",
                        "REQUIRE",
                        "GUILD",
                        "WEBHOOK",
                        "PROFILE",
                        "GROUP",
                        "CHAT_ID",
                    )
                ):
                    return "additional-access"
        users = []
        for k in (local, "GATEWAY_ALLOWED_USERS"):
            if flags.get(k):
                ids = allowed_ids(flags[k])
                if not ids:
                    return "recipient-policy"
                users.extend(ids)
        if not users:
            return "no-allowlist"
        values.append(local + "=" + ",".join(dict.fromkeys(users)) + "\n")
    return None


def accept_settings(src):
    """Honor Olares references without saving the values of platform secrets."""
    effective = acl_env(src)
    present = set()
    conflict = set()
    for k in (
        "TELEGRAM_ALLOWED_USERS",
        "DISCORD_ALLOWED_USERS",
        "GATEWAY_ALLOWED_USERS",
        "GATEWAY_ALLOW_ALL_USERS",
    ):
        v = os.getenv("MIGRATE_" + k, "").strip()
        if not v:
            continue
        present.add(k)
        if effective.get(k) and effective[k].strip() != v:
            conflict.add(k)
        effective[k] = v
    return effective, present, conflict


def pending_channels(root, candidates, env, review, report):
    """Keep unverified adapters dormant, with their configuration separate from live credentials."""
    sources = {}
    for block in maps(*candidates):
        for k, v in block.items():
            if (
                type(k) == str
                and k not in ("defaults", "profiles", "enabled", "gateway", "platforms")
                and (
                    isinstance(v, dict)
                    or k in ("whatsapp", "feishu", "slack", "telegram", "discord")
                )
            ):
                sources.setdefault(k, []).append(v)
    for prefix in ("SLACK", "FEISHU", "WHATSAPP", "DISCORD", "TELEGRAM"):
        if any(k.startswith(prefix + "_") for k in env):
            sources.setdefault(prefix.lower(), [])
    for name, items in sources.items():
        pending = next(
            (x for x in review if x.get("kind") == "channel" and x.get("channel") == name), None
        )
        complex_account = any(type(d) == dict and d.get("accounts") for d in items)
        if (
            pending is None
            and name in ("telegram", "discord")
            and not complex_account
            and all(isinstance(d, dict) for d in items)
        ):
            continue
        label = name if re.fullmatch("[a-zA-Z][a-zA-Z0-9_-]{0,47}", name) else "unrecognized"
        if pending is None:
            reason = {
                "whatsapp": "pairing-required",
                "feishu": "adapter-approval-required",
                "slack": "adapter-approval-required",
            }.get(name, "review-adapter")
            pending = dict(kind="channel", channel=label, reason=reason)
            report["channelsReview"] += 1
            review.append(pending)
        key = hashlib.sha256(name.encode()).hexdigest()[:20]
        pending["path"] = ".migration-review/channels/" + key + ".json"
        pending["action"] = "Check adapter, permissions and credentials before enabling"
        env_refs = {
            k: v for k, v in env.items() if k.startswith(name.upper() + "_") and k in BOT_KEYS
        }
        put(root / pending["path"], dict(channel=name, sources=items, credentials=env_refs))
        report["channelBackups"] += 1


def channels(conf, candidates, env, report, oc, old, src, review, values=None):
    flags, managed, conflicts = accept_settings(src) if not oc else (acl_env(src), set(), set())
    for name in ("telegram", "discord"):
        field = "botToken" if oc and name == "telegram" else "token"
        blocks = [m[name] for m in maps(*candidates) if isinstance(m.get(name), dict)]
        d = {}
        for b in blocks:
            d.update(b)
        env_token = env.get(name.upper() + "_BOT_TOKEN")
        token = d.get(field, env_token)
        if not d and token is None:
            continue
        active = d.get("enabled", bool(token) if oc else bool(env_token))
        reason = None
        safe = {"enabled": False}
        if not key_ok(token):
            reason = "missing-or-external-token"
        else:
            safe[field] = token
            pattern = (
                r"[0-9]{5,16}:[\w-]{30,64}"
                if name == "telegram"
                else r"[\w-]{16,48}\.[\w-]{5,12}\.[\w-]{20,128}"
            )
            if (
                any(field in x and x[field] != token for x in blocks)
                or env_token
                and env_token != token
                or any("enabled" in x and x["enabled"] is not active for x in blocks)
            ):
                reason = "conflicting-source"
            elif not re.fullmatch(pattern, token, flags=re.ASCII):
                reason = "invalid-token-format"
            elif type(active) != bool:
                reason = "unknown-state"
            else:
                try:
                    reason = channel_acl(oc, name, d, old, flags, safe, values)
                except (TypeError, ValueError, AttributeError):
                    reason = "unsupported-policy"
        if not oc:
            local = name.upper() + "_ALLOWED_USERS"
            scope = {local, "GATEWAY_ALLOWED_USERS", "GATEWAY_ALLOW_ALL_USERS"}
            if conflicts & scope:
                reason = "settings-conflict"
            if (
                flags.get(local)
                and flags.get("GATEWAY_ALLOWED_USERS")
                and set(allowed_ids(flags[local]))
                != set(allowed_ids(flags["GATEWAY_ALLOWED_USERS"]))
            ):
                reason = "ambiguous-allowlist"
            if values is not None and (reason or managed & {local, "GATEWAY_ALLOWED_USERS"}):
                # Settings-backed grants stay revocable. Never bake old settings into .env.
                values[:] = [v for v in values if not v.startswith(local + "=")]
        if active is True and not reason:
            safe["enabled"] = True
        conf.setdefault("channels" if oc else "platforms", {})[name] = safe
        report["channelsEnabled" if safe["enabled"] else "channelsDisabled"] += 1
        if reason and active is not False:
            report["channelsReview"] += 1
            review.append(dict(kind="channel", channel=name, reason=reason))
        elif active is False:
            report["channelsKeptOff"] += 1


def stamp(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            return dt.timestamp()
    except (ValueError, OverflowError, OSError):
        pass


def task_gate(j, oc, root):
    if j.get("enabled") is False or j.get("state") in (
        "paused",
        "completed",
        "cancelled",
        "disabled",
        "error",
    ):
        return "originally-inactive"
    if j.get("enabled") is not True:
        return "state-unknown"
    if (
        j.get("origin")
        or j.get("failure_deliver")
        or j.get("failureAlert")
        or j.get("failureDestination")
        or j.get("deliver", "local") != "local"
    ):
        return "external-delivery"
    delivery = j.get("delivery")
    if delivery and (
        type(delivery) != dict
        or delivery.get("mode") != "none"
        or any(delivery.get(k) for k in ("to", "accountId", "failureDestination", "webhook"))
    ):
        return "external-delivery"
    if any(
        j.get(k)
        for k in (
            "profile",
            "sessionKey",
            "trigger",
            "condition",
            "activeHours",
            "pluginCommand",
            "owner",
            "createdBy",
            "attach_to_session",
            "context_from",
            "monitor_url",
            "monitor_script",
            "script",
            "no_agent",
            "webhook",
            "base_url",
            "env",
            "access",
            "approvals",
            "sandbox",
            "exec",
            "command",
            "security",
            "toolsAllowExecTarget",
            "toolsAllowExecTargetRequirement",
            "cyberAccessProgram",
            "streamOperatorSource",
            "requiresOperatorSource",
            "pendingOwnerProfileId",
            "ownerTransferPending",
        )
    ):
        return "execution-context"
    if oc:
        p = j["payload"]
        if p.get("kind") != "agentTurn" or j.get("sessionTarget") != "isolated":
            return "shared-session"
        if set(p) - set(
            "kind message model thinking timeoutSeconds lightContext toolsAllow".split()
        ):
            return "unsupported-payload"
        if p.get("model") not in (None, "", "default-chat", "olares/default-chat"):
            return "model-selection"
        tools = p.get("toolsAllow", [])
        if not isinstance(tools, list) or any(
            t not in ("session_status", "memory_search", "memory_get") for t in tools
        ):
            return "tool-access"
        pol = j.get("scheduledToolPolicy")
        if pol and pol != {"version": 1, "mode": "trusted"}:
            return "bound-permissions"
        if (
            j.get("state", {}).get("runningAtMs")
            or j.get("state", {}).get("queuedAtMs")
            or j.get("state", {}).get("autoDisabled")
        ):
            return "in-flight"
        text = p.get("message")
    else:
        if j.get("model") not in (None, "", "default-chat") or j.get("provider") not in (
            None,
            "",
            "custom",
        ):
            return "model-selection"
        ts = j.get("enabled_toolsets")
        if ts is not None and (
            not isinstance(ts, list) or any(t not in ("time", "memory", "web") for t in ts)
        ):
            return "tool-access"
        if j.get("skill") or j.get("skills"):
            return "skill-permissions"
        repeat = j.get("repeat")
        if repeat and (
            not isinstance(repeat, dict)
            or repeat.get("times") is not None
            and repeat.get("completed", 0) >= repeat["times"]
        ):
            return "repeat-finished"
        if j.get("state", "scheduled") != "scheduled":
            return "state-unknown"
        text = j.get("prompt")
    if not isinstance(text, str) or not text.strip():
        return "empty-message"
    text = rewrite(text, oc)
    if re.search(
        r"(?i)(?:\b(?:docker|podman|sudo|chmod|chown|bash|powershell|exec|curl|wget|ssh|webhook|discord|telegram|slack|sendmail|smtp|scp|terminal|shell|python[0-9.]*|(?<!/)node|kubectl|brew)\b|https?://|/var/run|/etc/|/root/|/proc/|/remote/|\.\./|发送|转发|发给|推送|执行命令|运行脚本|密钥|令牌)",
        text,
    ):
        return "command-or-outbound"
    if any(
        not p.startswith(str(root / "workspace") + "/") and p != str(root / "workspace")
        for p in re.findall(r"(?<![\w/])/(?:home|opt|mnt|usr|data)/[^\s]+", text)
    ):
        return "legacy-path"
    return None


def note_task(j, reason, report, review):
    if not reason:
        report["jobsEnabled"] += 1
        return
    report["jobsPaused"] += 1
    if reason == "originally-inactive":
        report["jobsKeptOff"] += 1
    else:
        report["jobsNeedsReview"] += 1
        review.append(dict(kind="job", id=j["id"], reason=reason))


def globally_stopped(old, src):
    flags = acl_env(src)
    cron = old.get("cron") or {}
    return (
        not isinstance(cron, dict)
        or cron.get("enabled", True) is not True
        or any(
            flags.get(k, "").strip().lower() in ("1", "true", "yes", "on")
            for k in ("OPENCLAW_SKIP_CRON", "HERMES_NO_CRON", "HERMES_DISABLE_CRON")
        )
    )


def oc_next(s, created):
    now = int(time.time() * 1000)
    kind = s.get("kind")
    if kind == "at":
        ts = stamp(s.get("at"))
        if ts and ts * 1000 > now:
            return int(ts * 1000)
    if kind == "every":
        ms = s.get("everyMs")
        anchor = s.get("anchorMs", created)
        if (
            type(ms) == int
            and 1000 <= ms <= 315576000000
            and type(anchor) == int
            and 0 <= anchor < 9007199254740991
        ):
            return anchor if anchor > now else anchor + ((now - anchor) // ms + 1) * ms
    if kind == "cron" and isinstance(s.get("expr"), str) and 0 < len(s["expr"]) <= 256:
        import subprocess

        js = """const {Cron}=require('croner');const s=JSON.parse(require('node:fs').readFileSync(0,'utf8'));const c=new Cron(s.expr,{timezone:s.tz||'UTC',paused:true});const d=c.nextRun();console.log(d?d.getTime():0)"""
        r = subprocess.run(
            ["node", "-e", js],
            input=json.dumps(s),
            text=True,
            capture_output=True,
            timeout=4,
            cwd="/app",
        )
        if not r.returncode and r.stdout.strip().isdigit() and int(r.stdout) > now:
            return int(r.stdout)
    return None


def hermes_next(j):
    from cron.jobs import compute_next_run

    s = j["schedule"]
    zone = j.get("timezone")
    if zone:
        from zoneinfo import ZoneInfo

        ZoneInfo(zone)
    kind = s.get("kind")
    if kind not in ("cron", "once", "interval"):
        return None
    if kind == "once" and j.get("last_run_at"):
        return None
    if kind == "interval":
        step = s.get("minutes")
        if type(step) != int or step < 1:
            return None
        upcoming = stamp(j.get("next_run_at"))
        if upcoming:
            if upcoming <= time.time():
                upcoming += ((time.time() - upcoming) // (60 * step) + 1) * 60 * step
            return datetime.datetime.fromtimestamp(upcoming, datetime.timezone.utc).isoformat()
    value = compute_next_run(s, timezone=zone)
    if (stamp(value) or 0) > time.time():
        return value
    return None


def decide(j, oc, root, stopped, active):
    try:
        reason = task_gate(j, oc, root)
        if not reason and stopped:
            reason = "scheduler-off"
        if not reason and j["id"] in active:
            reason = "unfinished-run"
        if reason:
            return reason, None
        nxt = oc_next(j["schedule"], j.get("createdAtMs")) if oc else hermes_next(j)
        if not nxt:
            return "invalid-or-past-schedule", None
        return None, nxt
    except Exception:
        return "incompatible-schedule-or-policy", None


def read_prefix(path):
    with path.open("rb") as stream:
        return stream.read(131072)
