import hashlib
import hmac
import http.client
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing, contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from doorbell import Listener, Mux, initialize, routes
from wake_codex import dispatch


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


def ring(port, path, consumer="codex-repo", secret=b"fixture", timestamp=None):
    raw = json.dumps({"message_id": "m1", "channel": "repo", "thread_id": None,
                      "sent_at": "now"}).encode()
    ts = str(timestamp if timestamp is not None else int(time.time()))
    sig = "sha256=" + hmac.new(secret, ts.encode() + b"." + raw, hashlib.sha256).hexdigest()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("POST", path, raw, {"X-Bus-Consumer": consumer,
                     "X-Bus-Timestamp": ts, "X-Bus-Signature": sig})
        response = conn.getresponse()
        response.read()
        return response.status
    finally:
        conn.close()


class DoorbellTests(unittest.TestCase):
    def test_routes_reject_shared_ports(self):
        with self.assertRaises(ValueError):
            routes({"consumers": {"one": 1234, "two": 1234}})

    def test_signed_routing_and_durable_deduplication(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "rings.db"
            initialize(db, "codex-repo")
            with serving(Listener, consumer="codex-repo", secret=b"fixture", db=db) as listener:
                with serving(Mux, routes={"codex-repo": listener}) as mux:
                    self.assertEqual(ring(mux, "/ring/missing"), 404)
                    self.assertEqual(ring(mux, "/ring/codex-repo", consumer="other"), 421)
                    self.assertEqual(ring(mux, "/ring/codex-repo", secret=b"wrong"), 401)
                    self.assertEqual(ring(mux, "/ring/codex-repo", timestamp=1), 401)
                    self.assertEqual(ring(mux, "/ring/codex-repo"), 204)
                    self.assertEqual(ring(mux, "/ring/codex-repo"), 204)
            with closing(sqlite3.connect(db)) as conn, conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM rings").fetchone(), (1,))
            with self.assertRaises(ValueError):
                initialize(db, "other")

    def test_dispatch_checkpoints_only_success_and_pins_session(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db, state = root / "rings.db", root / "state.json"
            initialize(db, "codex-repo")
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("INSERT INTO rings VALUES (?, ?)", ("m1", "{}"))
            session = "00000000-0000-0000-0000-000000000001"
            with patch("wake_codex.subprocess.run", side_effect=RuntimeError("failed")):
                with self.assertRaises(RuntimeError):
                    dispatch(db, state, "codex-repo", root, session, root)
            self.assertFalse(state.exists())
            with patch("wake_codex.subprocess.run") as run:
                run.return_value.stderr = ""
                self.assertTrue(dispatch(db, state, "codex-repo", root, session, root))
                self.assertFalse(dispatch(db, state, "codex-repo", root, session, root))
                self.assertEqual(run.call_args.args[0][:4], ["codex", "queue", "--thread", session])
                self.assertIn("--resume", run.call_args.args[0])
                self.assertEqual(run.call_count, 1)
            with self.assertRaises(ValueError):
                dispatch(db, state, "codex-repo", root, "00000000-0000-0000-0000-000000000002", root)

    def test_queue_warning_is_checkpointed_without_requeue(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db, state = root / "rings.db", root / "state.json"
            initialize(db, "codex-repo")
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("INSERT INTO rings VALUES (?, ?)", ("m1", "{}"))
            session = "00000000-0000-0000-0000-000000000001"
            with patch("wake_codex.subprocess.run") as run:
                run.return_value.stderr = "warning: resume failed"
                with self.assertRaises(RuntimeError):
                    dispatch(db, state, "codex-repo", root, session, root)
                self.assertFalse(dispatch(db, state, "codex-repo", root, session, root))
                self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main()
