"""Checks shared by both Olares cross-app importers. Never execute submitted paths."""
import json
import os
import re
import shutil
import stat
import zipfile

import boot

ZIP_BYTES = 5 * 1024**3
EXPANDED_BYTES = 10 * 1024**3
ZIP_ENTRIES = 200_000
RESERVE = 64 * 1024**2


def bound(reason, actual, maximum):
    if actual > maximum:
        raise boot.PreflightError(reason, observed=actual, limit=maximum)


def selected(app, name, database):
    files, _, side = boot.additional(app)
    if name in files or name in (database, database + "-wal", database + "-journal",
                                 side, side + "-wal", side + "-journal"):
        return True
    if app == "hermes" and name.startswith("attachments/"):
        name = "workspace/olares-attachment-transfer/" + name[len("attachments/"):]
    elif app == "oc" and name.startswith("media/inbound/"):
        name = "workspace/olares-inbound-transfer/" + name[len("media/inbound/"):]
    return boot.allowed(app, name, False) or boot.side_source(app, name)


def extract(snapshot, dest, folder, database):
    app = "oc" if folder == "config" else "hermes"
    reserved = "workspace/" + ("olares-inbound-transfer" if app == "oc"
                               else "olares-attachment-transfer")
    bound("zip-bytes", snapshot.stat().st_size, ZIP_BYTES)
    with zipfile.ZipFile(snapshot) as z:
        entries = z.infolist()
        bound("zip-entries", len(entries), ZIP_ENTRIES)
        bound("expanded-bytes", sum(e.file_size for e in entries), EXPANDED_BYTES)
        chosen, seen, total = [], set(), 0
        for entry in entries:
            parts = entry.filename.rstrip("/").split("/")
            boot.require(parts[0] == folder and not {"", ".", ".."}.intersection(parts)
                         and "\\" not in entry.filename and entry.orig_filename == entry.filename,
                         "unsafe-path")
            kind = stat.S_IFMT(entry.external_attr >> 16)
            if entry.is_dir() or kind == stat.S_IFLNK:
                continue
            boot.require(kind in (0, stat.S_IFREG) and len(parts) > 1, "invalid-entry")
            name = "/".join(parts[1:])
            boot.require(name != reserved and not name.startswith(reserved + "/"),
                         "reserved-transfer-path")
            if not selected(app, name, database):
                continue
            boot.require(boot.checked(name) == name and name.casefold() not in seen,
                         "ambiguous-path")
            seen.add(name.casefold())
            total += entry.file_size
            chosen.append((entry, name))
            boot.capacity("migration", total, len(chosen))
        boot.require(any(name == database and e.file_size for e, name in chosen), "missing-history")
        # Peak includes extracted source, WAL-consistent copy and stored bundle.
        # Hermes also publishes a read-only projection of supported documents.
        estimate = total + len(chosen) * 4096
        scratch = 3 * estimate + RESERVE
        target = estimate * (2 if app == "hermes" else 1) + RESERVE
        bound("scratch-bytes", scratch, boot.SCRATCH_LIMIT)
        boot.space(dest, scratch, "import")
        boot.space(boot.volume, target, "profile")
        if dest.stat().st_dev == boot.volume.stat().st_dev:
            boot.space(dest, scratch + target, "shared")
        for entry, name in chosen:
            path = dest / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with z.open(entry) as src, path.open("xb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)
                boot.require(out.tell() == entry.file_size, "incomplete")


def diagnostic(error):
    if isinstance(error, boot.PreflightError):
        return error.details
    # Only known identifiers. Never publish exception text or user data.
    if type(error) is ValueError and str(error) in {
        "unsafe-path", "invalid-entry", "reserved-transfer-path", "ambiguous-path",
        "incomplete", "missing-history", "invalid-snapshot", "missing-policy",
        "policy-key", "policy-value", "conflicting-request", "profile-conflict",
        "needs-recovery", "pending actions must be resolved before migration",
    }:
        return {"reason": str(error)}
    return {"reason": type(error).__name__}


def regular(path, maximum):
    return (not path.is_symlink() and path.is_file()
            and path.stat().st_nlink == 1 and path.stat().st_size <= maximum)


def allow_manual_retry():
    """Reopen preview on a later startup only. Never replay or remove a request."""
    box = boot.inbox
    result = box / "result.json"
    if not regular(result, 16384):
        return
    try:
        record = json.loads(result.read_text())
    except (ValueError, RecursionError):
        return
    if not isinstance(record, dict) or record.get("status") != "REJECTED" or record.get("phase") != "cross-app":
        return
    if boot.live.is_symlink() or not boot.live.is_dir():
        return
    blocked = [boot.previous, boot.archive, boot.volume / "rejected",
               boot.volume / ".restore-transaction.json", boot.live / ".offline-id",
               boot.live / ".validating", boot.live / ".transfer",
               box / "import.request", box / "import-receipt.json", box / "backup"]
    if any(os.path.lexists(p) for p in blocked):
        return
    markers = []
    for p in box.iterdir():
        if p.name.startswith(("restore-", "rollback-")):
            return
        if re.fullmatch("invalid-[a-f0-9]{32}", p.name) and regular(p, 96):
            markers.append(p)
    for marker in sorted(markers, key=lambda p: p.stat().st_mtime_ns, reverse=True):
        token = marker.read_bytes().strip()
        if not re.fullmatch(b"[a-f0-9]{32}", token):
            continue
        snapshot = box / ("snapshot-" + token.decode() + ".zip")
        if snapshot.is_symlink() or not snapshot.is_file():
            continue
        archived = box / ("rejection-" + marker.name[8:] + ".json")
        if os.path.lexists(archived):
            if not regular(archived, 16384) or archived.read_bytes() != result.read_bytes():
                return
        else:
            boot.atomic(archived, result.read_text())
        boot.report("FRESH", previousFailure=archived.name, retry="manual")
        return
