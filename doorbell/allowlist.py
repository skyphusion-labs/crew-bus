"""Load the private doorbell allowlist without a public fallback roster."""
import json
import os
from pathlib import Path
import re
import stat


class AllowlistError(ValueError):
    pass


def read_private(path, limit=8192):
    """Read a caller-owned private file through one descriptor, or return None.

    A symlink raises OSError. Ownership, mode, type and size are checked on the
    open descriptor, so the file that is checked is the file that is read.
    """
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or
                info.st_mode & 0o077 or info.st_size > limit):
            return None
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(limit + 1)
        return data if len(data) <= limit else None
    finally:
        os.close(fd)


def listed_actor(actors, actor_id, login):
    """True only for a listed numeric ID that carries its own non-empty login."""
    return (type(actor_id) is int and isinstance(login, str) and login != "" and
            str(actor_id) in actors and actors[str(actor_id)] == login)


def load_allowlist(path):
    try:
        path = Path(path)
        if not path.is_absolute():
            raise AllowlistError("private allowlist is missing or unsafe")
        raw = read_private(path)
        if not raw:
            raise AllowlistError("private allowlist is missing or unsafe")
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) != {"actors", "senders"}:
            raise AllowlistError("private allowlist is invalid")
        actors, senders = data["actors"], data["senders"]
        if (not isinstance(actors, dict) or not actors or not isinstance(senders, list) or
                not senders or len(senders) != len(set(senders)) or
                any(not isinstance(key, str) or not re.fullmatch(r"[1-9][0-9]*", key) or
                    not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,100}", value)
                    for key, value in actors.items()) or
                any(not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value)
                    for value in senders)):
            raise AllowlistError("private allowlist is invalid")
        return data
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError) as exc:
        raise AllowlistError("private allowlist is unreadable or invalid") from exc
