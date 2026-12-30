"""Checks shared by both Olares cross-app importers. Never execute submitted paths."""
import errno
import json
import sqlite3
import struct
import os
import re
import shutil
import stat
import zipfile

import boot

ZIP_BYTES = 5 * 1024**3
ZIP_ENTRIES = 500_000
DIRECTORY_BYTES = 96 * 1024**2
RESERVE = boot.RESERVE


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


def inspect_directory(stream):
    """Bound memory before ZipFile creates ZipInfo objects. Pinned CPython 3.13."""
    end = zipfile._EndRecData(stream)
    boot.require(end is not None, "invalid-zip")
    bound("zip-entries", end[zipfile._ECD_ENTRIES_TOTAL], ZIP_ENTRIES)
    remaining = end[zipfile._ECD_SIZE]
    bound("zip-directory-bytes", remaining, DIRECTORY_BYTES)
    # Verify the actual number too. An entry count in the footer alone is untrusted.
    start = end[zipfile._ECD_OFFSET]
    boot.require(start + remaining == end[zipfile._ECD_LOCATION], "invalid-zip")
    stream.seek(start)
    count = 0
    while remaining:
        header = stream.read(46)
        boot.require(len(header) == 46 and header.startswith(b"PK\x01\x02"), "invalid-zip")
        skip = sum(struct.unpack_from("<HHH", header, 28))
        remaining -= 46 + skip
        boot.require(remaining >= 0, "invalid-zip")
        stream.seek(skip, 1)
        count += 1
        bound("zip-entries", count, ZIP_ENTRIES)
    stream.seek(0)


def requirements(total, count, database, extra):
    estimate = total + count * 4096
    # Peak is either three file sets or two sets plus SQLite VACUUM and journal.
    scratch = max(3 * estimate, 2 * estimate + 2 * database) + RESERVE
    return scratch, estimate + extra + RESERVE


def extract(snapshot, dest, folder, database):
    app = "oc" if folder == "config" else "hermes"
    reserved = "workspace/" + ("olares-inbound-transfer" if app == "oc"
                               else "olares-attachment-transfer")
    side = boot.additional(app)[2]
    with os.fdopen(os.open(snapshot, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        stamp = os.fstat(stream.fileno())
        boot.require(stat.S_ISREG(stamp.st_mode), "invalid-snapshot")
        bound("zip-bytes", stamp.st_size, ZIP_BYTES)
        inspect_directory(stream)
        with zipfile.ZipFile(stream) as z:
            chosen, seen = [], set()
            invalid = duplicates = total = databases = attachments = 0
            for entry in z.infolist():
                parts = entry.filename.rstrip("/").split("/")
                boot.require(parts[0] == folder and not {"", ".", ".."}.intersection(parts)
                             and "\\" not in entry.filename and entry.orig_filename == entry.filename,
                             "unsafe-path")
                if entry.is_dir():
                    continue
                name = "/".join(parts[1:])
                boot.require(name != reserved and not name.startswith(reserved + "/"),
                             "reserved-transfer-path")
                if not selected(app, name, database):
                    continue
                kind = stat.S_IFMT(entry.external_attr >> 16)
                if kind == stat.S_IFLNK:
                    continue
                boot.require(kind in (0, stat.S_IFREG) and len(parts) > 1, "invalid-entry")
                try:
                    boot.checked(name)
                except boot.RuleError:
                    invalid += 1
                    continue
                key = boot.name_key(name)
                if key in seen:
                    duplicates += 1
                    continue
                seen.add(key)
                total += entry.file_size
                if name in (database, side, database + "-wal", side + "-wal"):
                    databases += entry.file_size
                if app == "hermes" or name.startswith("media/inbound/"):
                    attachments += entry.file_size + 4096
                chosen.append((entry, name))
                boot.capacity("migration", total, len(chosen))
            if invalid or duplicates:
                raise boot.PreflightError("invalid-filenames" if invalid else "ambiguous-path",
                                          invalidFiles=invalid, duplicateFiles=duplicates)
            boot.require(any(name == database and e.file_size for e, name in chosen), "missing-history")
            scratch, target = requirements(total, len(chosen), databases, attachments)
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
    if isinstance(error, boot.RuleError):
        return {"reason": re.sub("[^a-z0-9]+", "-", str(error).lower()).strip("-")}
    if isinstance(error, zipfile.BadZipFile):
        return {"reason": "invalid-zip"}
    if isinstance(error, sqlite3.DatabaseError):
        return {"reason": "database-check"}
    if isinstance(error, OSError) and error.errno in (errno.ENOSPC, errno.EDQUOT):
        return {"reason": "insufficient-space"}
    if isinstance(error, json.JSONDecodeError):
        return {"reason": "invalid-json"}
    if isinstance(error, ValueError):
        return {"reason": "invalid-input"}
    return {"reason": type(error).__name__}
