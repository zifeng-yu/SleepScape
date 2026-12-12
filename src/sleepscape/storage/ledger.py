"""Shared file operations for the private collection, model and maintenance ledgers."""

import fcntl
import json
import os
import stat
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4


def ledger_time(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError
    return parsed.astimezone(UTC)


def private_directory(path, *, create=False):
    absolute = Path(path).absolute()
    if any(p.is_symlink() for p in (absolute, *absolute.parents)):
        raise ValueError
    if not absolute.exists():
        if not create:
            return False
        absolute.mkdir(parents=True, mode=0o700)
    mode = absolute.stat().st_mode
    if not stat.S_ISDIR(mode) or stat.S_IMODE(mode) & 0o077:
        raise ValueError
    return True


def _check_private_file(fd):
    mode = os.fstat(fd).st_mode
    if not stat.S_ISREG(mode) or stat.S_IMODE(mode) & 0o077:
        raise ValueError


def _try_lock(fd):
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


@contextmanager
def ledger_lock(data_dir, filename, *, busy, unavailable):
    """Lock one private ledger. Only acquisition failures are translated here."""
    fd = None
    try:
        try:
            private_directory(data_dir, create=True)
            fd = os.open(Path(data_dir) / filename, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            _check_private_file(fd)
            acquired = _try_lock(fd)
        except (OSError, ValueError, TypeError):
            raise unavailable from None
        if not acquired:
            raise busy
        yield
    finally:
        if fd is not None:
            os.close(fd)


def _pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError
        obj[key] = value
    return obj


def read_ledger(path, limit, *, missing=None):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return missing
    try:
        _check_private_file(fd)
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(limit + 1)
    finally:
        os.close(fd)
    if len(raw) > limit:
        raise ValueError
    return json.loads(raw, object_pairs_hook=_pairs)


def fsync_directory(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_ledger(path, state, limit):
    if path.is_symlink():
        raise ValueError
    encoded = json.dumps(state, separators=(",", ":"), allow_nan=False).encode()
    if len(encoded) > limit:
        raise ValueError
    temporary = path.parent / f".{path.name}-{uuid4().hex}.tmp"
    try:
        fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        fsync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def lock_busy(path):
    """Probe an existing lock without creating the lock or its directory."""
    if not private_directory(path.parent):
        return False
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError
        return not _try_lock(fd)
    finally:
        os.close(fd)
