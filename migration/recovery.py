"""Run as the profile owner, before every native validation attempt."""
import contextlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import tempfile


def require(ok):
    if not ok:
        raise ValueError("inconsistent-recovery-state")


def exists(p):
    try:
        p.lstat()
    except FileNotFoundError:
        return False
    return True


def directory(p):
    st = p.lstat()
    require(stat.S_ISDIR(st.st_mode))
    return st.st_ino


def read(p, limit=65536):
    with os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        st = os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_size <= limit)
        data = f.read(limit + 1)
        require(len(data) == st.st_size)
        return data.decode()


def sync(p):
    fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(p, text, mode=0o600):
    with tempfile.NamedTemporaryFile("w", dir=p.parent, delete=False) as f:
        f.write(text)
        os.fchmod(f.fileno(), mode)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, p)
    sync(p.parent)


def clean(app, p):
    directory(p)
    cfg = p / ("config.yaml" if app == "hermes" else "openclaw.json")
    st = cfg.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_size)
    for name in (".offline-id", ".transfer", ".validating", ".verified", ".migration.json"):
        require(not exists(p / name))


def receipt(p):
    data = json.loads(read(p, 1024))
    require(isinstance(data, dict) and re.fullmatch("[a-f0-9]{32}", data["request"])
            and re.fullmatch("[a-f0-9]{64}", data["id"]))
    return data["request"], data["id"]


def controls(box):
    return [p for p in box.iterdir() if p.name == "backup" or p.name.startswith(("restore-", "rollback-"))]


def share_request(p):
    # Files uploads may be 0600. Only the uploader can adjust the handoff.
    # Validate the open descriptor, never a user-controlled link.
    with os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        st = os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_size <= 96)
        require(re.fullmatch(b"[a-f0-9]{32}", f.read(97).strip()))
        if st.st_uid == os.getuid() and (st.st_gid != os.getgid() or not st.st_mode & 0o040):
            os.fchown(f.fileno(), -1, os.getgid())
            os.fchmod(f.fileno(), 0o640)
            os.fsync(f.fileno())


def share_handoff(box):
    request = box / "import.request"
    if exists(request):
        share_request(request)
        return
    markers = [p for p in box.iterdir() if re.fullmatch("invalid-[a-f0-9]{32}", p.name)]
    if markers:
        share_request(max(markers, key=lambda p: p.lstat().st_mtime_ns))


def archive_native(box, token, code):
    record = box / ("rejection-" + token + ".json")
    if exists(record):
        data = json.loads(read(record))
        require(isinstance(data, dict) and data.get("id") == code
                and data.get("phase") == "native" and data.get("status") == "REJECTED")
    else:
        data = {}
        try:
            prior = json.loads(read(box / "result.json", 16 << 20))
            if (isinstance(prior, dict) and prior.get("id") == code
                    and prior.get("status") == "REJECTED" and prior.get("phase") == "native"):
                data = prior
        except (FileNotFoundError, ValueError):
            pass
        if not data:
            data = dict(id=code, phase="native", status="REJECTED", reason="validation-interrupted")
        save(record, json.dumps(data), 0o640)
    reason = data.get("reason")
    if not isinstance(reason, str) or not re.fullmatch("[a-zA-Z0-9_-]{1,80}", reason):
        reason = "native-validation"
    return record.name, reason


def retry(base, box, app):
    result = box / "result.json"
    if not exists(result):
        return
    raw = read(result)
    data = json.loads(raw)
    if data.get("status") != "REJECTED" or data.get("phase") != "cross-app":
        return
    if controls(box) or exists(box / "import.request") or any(exists(base / n) for n in (
            "previous", "rejected", "rolled-back", ".restore-transaction.json", ".native-recovery.json")):
        return
    clean(app, base / "live")
    markers = [p for p in box.iterdir() if re.fullmatch("invalid-[a-f0-9]{32}", p.name)]
    if not markers:
        return
    marker = max(markers, key=lambda p: p.lstat().st_mtime_ns)
    token = read(marker, 96).strip()
    require(re.fullmatch("[a-f0-9]{32}", token))
    rec = box / "import-receipt.json"
    if exists(rec):
        require(receipt(rec)[0] == token)
        archived = box / ("stale-" + token + ".json")
        require(not exists(archived))
        rec.rename(archived)
        sync(box)
    record = box / ("rejection-" + marker.name[8:] + ".json")
    if exists(record):
        require(read(record) == raw)
    else:
        save(record, raw, 0o640)
    save(result, json.dumps(dict(status="FRESH", previousFailure="cross-app",
                                 recovery="manual-retry", record=record.name)), 0o644)


def recover(base, box, app):
    journal = base / ".native-recovery.json"
    live, prev, rejected = (base / n for n in ("live", "previous", "rejected"))
    if not exists(journal) and not exists(rejected):
        if not (exists(prev) and exists(live) and exists(live / ".validating")
                and not exists(live / ".verified")):
            return
    require(not exists(base / "rolled-back") and not exists(base / ".restore-transaction.json"))
    rec, req = box / "import-receipt.json", box / "import.request"
    if exists(journal):
        tx = json.loads(read(journal))
        token, code = tx["request"], tx["id"]
        require(re.fullmatch("[a-f0-9]{32}", token) and re.fullmatch("[a-f0-9]{64}", code))
        require(tx["source"] in ("live", "rejected"))
    else:
        token, code = receipt(rec)
        candidate = rejected if exists(rejected) else live
        require(candidate == live or not exists(live))
        tx = dict(request=token, id=code, source=candidate.name, failed=directory(candidate),
                  original=directory(prev))
    parked = base / ("failed-" + token)
    candidate = parked if exists(parked) else base / tx["source"]
    original = prev if exists(prev) else live
    require(directory(candidate) == tx["failed"] and directory(original) == tx["original"])
    require(not exists(candidate / ".verified") and read(candidate / ".offline-id", 96) == code)
    require(json.loads(read(candidate / ".migration.json", 16 << 20))["id"] == code)
    clean(app, original)
    require(not exists(live) or live in (candidate, original))
    require(not exists(rejected) or candidate == rejected)
    rollback = box / ("rollback-" + code)
    for p in controls(box):
        require(p == rollback and read(p, 96).strip() == "rollback " + code)
    moves = [(rec, box / ("failed-" + token + ".json")), (req, box / ("invalid-" + token))]
    for src, dst in moves:
        require(exists(src) != exists(dst) and (exists(journal) or exists(src)))
        p = src if exists(src) else dst
        require(receipt(p) == (token, code) if src == rec else read(p, 96).strip() == token)
    if exists(rollback):
        moves.append((rollback, box / ("cancelled-" + token)))
        require(not exists(moves[-1][1]))
    for name in (["state.db"] if app == "hermes" else ["agents/main/agent/openclaw-agent.sqlite", "state/openclaw.sqlite"]):
        db = original / name
        if not exists(db):
            continue
        require(db.resolve() == db.absolute() and stat.S_ISREG(db.lstat().st_mode))
        with contextlib.closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as c:
            c.execute("pragma trusted_schema=off")
            require(c.execute("pragma quick_check").fetchall() == [("ok",)])
    if not exists(journal):
        require(not exists(parked))
        save(journal, json.dumps(tx))
    record, reason = archive_native(box, token, code)
    for src, dst in [(candidate, parked), (original, live)] + moves:
        if src != dst and exists(src):
            require(not exists(dst))
            src.rename(dst)
            sync(dst.parent)
    save(box / "result.json", json.dumps(dict(status="FRESH", previousFailure="native",
         failedReason=reason, record=record,
         recovery="previous-restored", failedId=code)), 0o644)
    journal.unlink()
    sync(base)


if __name__ == "__main__":
    app = sys.argv[1]
    base = Path("/opt/data" if app == "hermes" else "/home/node/.openclaw")
    box = Path("/inbox")
    recover(base, box, app)
    if exists(Path("/migration/check-retry")):
        try:
            retry(base, box, app)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            print("Manual retry remains disabled. Check migration records.")
