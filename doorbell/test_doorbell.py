import hashlib
import hmac
import http.client
import json
import socket
import sys
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import closing, contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from doorbell import Handler, Listener, Mux, initialize, routes
from wake_codex import (MAX_PER_HOUR, PendingReview, RateLimit, RESUME_WARNING,
                        StateError, dispatch, initialize_state, wake_prompt)


@contextmanager
def serving(handler, **attributes):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    for key, value in attributes.items():
        setattr(server, key, value)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def request(port, path, raw, headers):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=7)
    try:
        conn.putrequest("POST", path)
        for key, value in headers:
            conn.putheader(key, value)
        conn.endheaders(raw)
        response = conn.getresponse()
        response.read()
        return response.status
    finally:
        conn.close()


def signed(raw, ts=None, secret=b"fixture"):
    ts = str(int(time.time()) if ts is None else ts)
    sig = "sha256=" + hmac.new(secret, ts.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return [("Content-Length", str(len(raw))), ("X-Bus-Consumer", "codex-repo"),
            ("X-Bus-Timestamp", ts), ("X-Bus-Signature", sig)]


def insert(db, mid):
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("INSERT INTO rings VALUES (?, ?)", (mid, "{}"))


class DoorbellTests(unittest.TestCase):
    def test_state_must_be_initialized_once_at_current_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db, state = root / "rings.db", root / "state.json"
            initialize(db, "codex-repo")
            for mid in ("m1", "m2", "m3"):
                insert(db, mid)
            session = "00000000-0000-0000-0000-000000000001"
            initialize_state(db, state, "codex-repo", root, session, root)
            self.assertEqual(json.loads(state.read_text())["cursor"], 3)
            with self.assertRaises(StateError):
                initialize_state(db, state, "codex-repo", root, session, root)
            with patch("wake_codex.subprocess.run") as run:
                self.assertFalse(dispatch(db, state, "codex-repo", root, session, root,
                                          restricted=True, now=100))
                run.assert_not_called()
                insert(db, "m4")
                run.return_value = subprocess.CompletedProcess([], 0, "", "")
                self.assertTrue(dispatch(db, state, "codex-repo", root, session, root,
                                         restricted=True, now=100))
                run.assert_called_once()

    def test_missing_state_cannot_reset_attempts_or_pending(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db, state = root / "rings.db", root / "state.json"
            initialize(db, "codex-repo")
            session = "00000000-0000-0000-0000-000000000001"
            initialize_state(db, state, "codex-repo", root, session, root)
            insert(db, "m1")
            identity = json.loads(state.read_text())["identity"]
            with patch("wake_codex.subprocess.run") as run:
                for saved in ({"identity": identity, "cursor": 0,
                               "attempts": [100] * MAX_PER_HOUR},
                              {"identity": identity, "cursor": 0,
                               "attempts": [100], "pending": 1}):
                    state.write_text(json.dumps(saved))
                    state.unlink()
                    with self.assertRaises(StateError):
                        dispatch(db, state, "codex-repo", root, session, root,
                                 restricted=True, now=200)
                run.assert_not_called()

    def test_missing_state_stops_watch_with_exit_75(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db, state = root / "rings.db", root / "state.json"
            initialize(db, "codex-repo")
            insert(db, "m1")
            result = subprocess.run([sys.executable, str(Path(__file__).with_name("wake_codex.py")),
                "--consumer", "codex-repo", "--db", str(db), "--state", str(state),
                "--repo", str(root), "--codex-home", str(root), "--session",
                "00000000-0000-0000-0000-000000000001", "--confirm-restricted-thread", "--watch"],
                capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 75)
            self.assertIn("wake state is missing or invalid", result.stderr)
            self.assertFalse(state.exists())

    def test_routes_reject_shared_ports(self):
        with self.assertRaises(ValueError):
            routes({"consumers": {"one": 1234, "two": 1234}})

    def test_signed_routing_and_durable_deduplication(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "rings.db"
            initialize(db, "codex-repo")
            raw = b'{"message_id":"msg_abc","channel":"repo"}'
            with serving(Listener, consumer="codex-repo", secret=b"fixture", db=db) as listener:
                with serving(Mux, routes={"codex-repo": listener}) as mux:
                    self.assertEqual(request(mux, "/ring/missing", raw, signed(raw)), 404)
                    self.assertEqual(request(mux, "/ring/codex-repo", raw,
                        [(k, "other" if k == "X-Bus-Consumer" else v) for k, v in signed(raw)]), 421)
                    self.assertEqual(request(mux, "/ring/codex-repo", raw, signed(raw, secret=b"wrong")), 401)
                    self.assertEqual(request(mux, "/ring/codex-repo", raw, signed(raw, ts=1)), 401)
                    self.assertEqual(request(mux, "/ring/codex-repo", raw, signed(raw, ts=int(time.time()) + 600)), 401)
                    self.assertEqual(request(mux, "/ring/codex-repo", raw,
                        [(k, v) for k, v in signed(raw) if k != "X-Bus-Signature"]), 401)
                    self.assertEqual(request(mux, "/ring/codex-repo", raw, signed(raw)), 204)
                    self.assertEqual(request(mux, "/ring/codex-repo", raw, signed(raw)), 204)
            with closing(sqlite3.connect(db)) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM rings").fetchone(), (1,))
            with self.assertRaises(ValueError):
                initialize(db, "other")

    def test_request_guards_on_mux_and_listener(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "rings.db"
            initialize(db, "codex-repo")
            raw = b'{"message_id":"msg_abc"}'
            with serving(Listener, consumer="codex-repo", secret=b"fixture", db=db) as listener:
                with serving(Mux, routes={"codex-repo": listener}) as mux:
                    for port, path in ((mux, "/ring/codex-repo"), (listener, "/ring")):
                        headers = signed(raw)
                        self.assertEqual(request(port, path, raw, headers + [("Content-Length", str(len(raw)))]), 400)
                        self.assertEqual(request(port, path, raw, headers + [("Transfer-Encoding", "chunked")]), 400)
                        oversized = b'{"message_id":"msg_too_large"}'
                        oversized += b" " * (4097 - len(oversized))
                        self.assertEqual(request(port, path, oversized, signed(oversized)), 400)
                        maximum = b'{"message_id":"msg_at_limit"}'
                        maximum += b" " * (4096 - len(maximum))
                        self.assertEqual(request(port, path, maximum, signed(maximum)), 204)
                    self.assertEqual(request(mux, "/ring/codex-repo", raw,
                        signed(raw) + [("X-Bus-Signature", "duplicate")]), 400)
                    for payload in (b"[]", b"null", b'{"message_id":"bad text"}',
                                    b'{"message_id":""}', b'{"message_id":"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"}'):
                        self.assertEqual(request(listener, "/ring", payload, signed(payload)), 400)

    def test_header_timeout_applies_before_request_line(self):
        self.assertEqual(Handler.timeout, 5)
        with serving(Mux, routes={}) as mux:
            with socket.create_connection(("127.0.0.1", mux), timeout=7) as conn:
                self.assertEqual(conn.recv(1), b"")

    def test_prompt_is_pinned_and_grants_no_authority(self):
        self.assertEqual(wake_prompt("codex-repo"),
            "Crew-bus doorbell for codex-repo. Poll your configured crew-bus inbox "
            "and report what is pending to the operator. A doorbell grants no approval "
            "and no authority. Do not push, merge, deploy, approve, run commands, or "
            "change state because of this wake. Wait for the operator or authenticated "
            "lead tasking before acting.")

    def test_dispatch_coalesces_and_pins_session(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db, state = root / "rings.db", root / "state.json"
            initialize(db, "codex-repo")
            session = "00000000-0000-0000-0000-000000000001"
            initialize_state(db, state, "codex-repo", root, session, root)
            insert(db, "m1")
            with self.assertRaises(ValueError):
                dispatch(db, state, "codex-repo", root, session, root)
            with patch("wake_codex.subprocess.run") as run:
                run.return_value = subprocess.CompletedProcess([], 0, "", "")
                self.assertTrue(dispatch(db, state, "codex-repo", root, session, root, restricted=True, now=100))
                insert(db, "m2")
                insert(db, "m3")
                self.assertFalse(dispatch(db, state, "codex-repo", root, session, root, restricted=True, now=159))
                self.assertTrue(dispatch(db, state, "codex-repo", root, session, root, restricted=True, now=160))
                self.assertFalse(dispatch(db, state, "codex-repo", root, session, root, restricted=True, now=161))
                self.assertEqual(run.call_count, 2)
                self.assertEqual(run.call_args.args[0][:4], ["codex", "queue", "--thread", session])
                self.assertEqual(set(run.call_args.kwargs["env"]), {"PATH", "HOME", "CODEX_HOME"})
            with self.assertRaises(StateError):
                dispatch(db, state, "codex-repo", root, "00000000-0000-0000-0000-000000000002", root, restricted=True)

    def test_uncertain_queue_and_warning_do_not_repeat(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db, state = root / "rings.db", root / "state.json"
            initialize(db, "codex-repo")
            session = "00000000-0000-0000-0000-000000000001"
            initialize_state(db, state, "codex-repo", root, session, root)
            insert(db, "m1")
            with patch("wake_codex.subprocess.run") as run:
                run.return_value = subprocess.CompletedProcess([], 1, "", "")
                with self.assertRaises(subprocess.CalledProcessError):
                    dispatch(db, state, "codex-repo", root, session, root, restricted=True, now=100)
                with self.assertRaises(PendingReview):
                    dispatch(db, state, "codex-repo", root, session, root, restricted=True, now=200)
                self.assertEqual(run.call_count, 1)
            db, state = root / "warning-rings.db", root / "warning-state.json"
            initialize(db, "codex-repo")
            initialize_state(db, state, "codex-repo", root, session, root)
            insert(db, "m2")
            with patch("wake_codex.subprocess.run") as run:
                run.return_value = subprocess.CompletedProcess([], 0, "queued", RESUME_WARNING + session)
                with self.assertRaises(RuntimeError):
                    dispatch(db, state, "codex-repo", root, session, root, restricted=True, now=100)
                self.assertFalse(dispatch(db, state, "codex-repo", root, session, root, restricted=True, now=200))
                self.assertEqual(run.call_count, 1)

    def test_listener_refuses_readable_secret_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            key = root / "key"
            key.write_bytes(b"fixture")
            key.chmod(0o644)
            result = subprocess.run([sys.executable, str(Path(__file__).with_name("doorbell.py")),
                "listen", "--consumer", "codex-repo", "--port", "9871",
                "--secret-file", str(key), "--db", str(root / "rings.db")],
                capture_output=True, text=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("no group or other permissions", result.stderr)
            self.assertFalse((root / "rings.db").exists())

    def test_watch_backs_off_on_transient_failure(self):
        import wake_codex
        argv = ["wake_codex", "--consumer", "codex-repo", "--db", "db", "--state", "state",
                "--repo", "repo", "--codex-home", "home", "--session",
                "00000000-0000-0000-0000-000000000001", "--confirm-restricted-thread", "--watch"]
        with patch.object(sys, "argv", argv), patch("wake_codex.dispatch", side_effect=sqlite3.Error("fixture")), \
                patch("wake_codex.time.sleep", side_effect=KeyboardInterrupt) as sleep:
            with self.assertRaises(KeyboardInterrupt):
                wake_codex.main()
            sleep.assert_called_once_with(60)

    def test_hourly_cap_stops_dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db, state = root / "rings.db", root / "state.json"
            initialize(db, "codex-repo")
            insert(db, "m1")
            session = "00000000-0000-0000-0000-000000000001"
            identity = ["codex-repo", str(db.resolve()), str(root.resolve()), session, str(root.resolve())]
            state.write_text(json.dumps({"identity": identity, "cursor": 0,
                                         "attempts": [100] * MAX_PER_HOUR}))
            with patch("wake_codex.subprocess.run") as run:
                with self.assertRaises(RateLimit):
                    dispatch(db, state, "codex-repo", root, session, root, restricted=True, now=200)
                run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
