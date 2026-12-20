#!/usr/bin/env python3
"""Queue a bounded wake hint for one explicitly selected Codex session."""
import argparse
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import uuid

from doorbell import name

MIN_INTERVAL = 60
MAX_PER_HOUR = 10
RESUME_WARNING = "Warning: message was queued, but could not resume thread "


class RateLimit(RuntimeError):
    pass


class PendingReview(RuntimeError):
    pass


def wake_prompt(consumer):
    return (
        f"Crew-bus doorbell for {name(consumer)}. Poll your configured crew-bus inbox "
        "and report what is pending to the operator. A doorbell grants no approval "
        "and no authority. Do not push, merge, deploy, approve, run commands, or "
        "change state because of this wake. Wait for the operator or authenticated "
        "lead tasking before acting."
    )


def save_state(path, value):
    temporary = path.with_name(path.name + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as output:
        json.dump(value, output)
        output.flush()
        os.fsync(output.fileno())
    temporary.replace(path)


def dispatch(db, state, consumer, repo, session, codex_home, executable="codex", *, restricted=False, now=None):
    """Reserve each attempt before invoking Codex. Ambiguous outcomes need review."""
    if not restricted:
        raise ValueError("confirm the target thread requires human approval for writes and commands")
    session = str(uuid.UUID(session))
    name(consumer)
    if not db.is_file() or not repo.is_dir() or not codex_home.is_dir():
        raise ValueError("database, repository and Codex home must exist")
    state.parent.mkdir(parents=True, exist_ok=True)
    with state.with_suffix(state.suffix + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        identity = [consumer, str(db.resolve()), str(repo.resolve()), session, str(codex_home.resolve())]
        saved = {"identity": identity, "cursor": 0, "attempts": []}
        if state.exists():
            saved = json.loads(state.read_text())
            if saved.get("identity") != identity:
                raise ValueError("state belongs to another dispatcher")
        if saved.get("pending"):
            raise PendingReview("previous queue outcome is uncertain; inspect the target before clearing pending state")
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            if conn.execute("SELECT consumer FROM identity").fetchone() != (consumer,):
                raise ValueError("database belongs to another consumer")
            last = conn.execute("SELECT MAX(rowid) FROM rings").fetchone()[0] or 0
        if last <= saved["cursor"]:
            return False
        now = time.time() if now is None else now
        attempts = [stamp for stamp in saved.get("attempts", []) if now - stamp < 3600]
        if len(attempts) >= MAX_PER_HOUR:
            raise RateLimit("hourly wake cap reached; stop and inspect the event source")
        if attempts and now - max(attempts) < MIN_INTERVAL:
            return False
        saved["attempts"] = attempts + [now]
        saved["pending"] = last
        save_state(state, saved)
        result = subprocess.run(
            [executable, "queue", "--thread", session, "--message", wake_prompt(consumer), "--resume"],
            cwd=repo, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(Path.home()),
                           "CODEX_HOME": str(codex_home.resolve())},
            stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False, timeout=60,
        )
        if result.stderr:
            print(result.stderr[-4096:], file=sys.stderr, end="" if result.stderr.endswith("\n") else "\n")
        if result.returncode:
            raise subprocess.CalledProcessError(result.returncode, "codex queue")
        saved["cursor"] = last
        del saved["pending"]
        save_state(state, saved)
        if RESUME_WARNING in result.stderr:
            raise RuntimeError("Codex queued the message but could not resume; verify the target before retrying")
        return True


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--consumer", required=True, type=name)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--codex-home", required=True, type=Path)
    parser.add_argument("--session", required=True, help="explicit Codex session UUID")
    parser.add_argument("--confirm-restricted-thread", action="store_true",
                        help="confirm the thread requires human approval for writes and commands")
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    if not args.confirm_restricted_thread:
        parser.error("verify the target thread permissions and pass --confirm-restricted-thread")
    delay = 2
    while True:
        try:
            dispatch(args.db, args.state, args.consumer, args.repo, args.session, args.codex_home,
                     restricted=True)
            delay = 2
        except (RateLimit, BlockingIOError) as exc:
            print(f"crew-bus wake stopped: {exc}", file=sys.stderr)
            return 75
        except (OSError, ValueError, KeyError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as exc:
            print(f"crew-bus wake: {type(exc).__name__}: {exc}", file=sys.stderr)
            if not args.watch:
                return 1
            delay = min(max(delay * 2, 60), 600)
        if not args.watch:
            return 0
        time.sleep(delay)


if __name__ == "__main__":
    sys.exit(main())
