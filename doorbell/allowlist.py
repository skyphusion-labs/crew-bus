"""Load the private doorbell allowlist without a public fallback roster."""
import json
import os
from pathlib import Path
import re
import stat


class AllowlistError(ValueError):
    pass


def load_allowlist(path):
    try:
        path = Path(path)
        if not path.is_absolute() or path.is_symlink() or not path.is_file():
            raise AllowlistError("private allowlist is missing or unsafe")
        info = path.stat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or
                info.st_mode & 0o077 or not 0 < info.st_size <= 8192):
            raise AllowlistError("private allowlist is missing or unsafe")
        data = json.loads(path.read_text())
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
