#!/usr/bin/env python3
"""Local crew-bus doorbell transport. No credentials are sent to the mux."""
import argparse
from contextlib import closing
import hashlib
import hmac
import http.client
import json
import re
import os
import sqlite3
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_BODY = 4096
NAME = re.compile(r"[a-zA-Z0-9_-]{1,80}\Z")
REPO = re.compile(r"skyphusion-labs/[a-z0-9._-]{1,100}\Z")
NUMBER = re.compile(r"[1-9][0-9]{0,6}\Z")


def port(value):
    if type(value) is not int or not 1 <= value <= 65535:
        raise ValueError("port must be an integer from 1 to 65535")
    return value


def name(value):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ValueError("invalid consumer name")
    return value


def routes(config):
    consumers = config.get("consumers")
    if not isinstance(consumers, dict) or not consumers:
        raise ValueError("consumers must be a nonempty name to port map")
    result = {name(k): port(v) for k, v in consumers.items()}
    if len(set(result.values())) != len(result):
        raise ValueError("each consumer must have its own listener port")
    return result


class Handler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass

    def reply(self, status, data=b""):
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def body(self):
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1:
            raise ValueError("length")
        if not re.fullmatch(r"[0-9]{1,5}", lengths[0]):
            raise ValueError("length")
        length = int(lengths[0])
        if not 0 < length <= MAX_BODY:
            raise ValueError("length")
        self.connection.settimeout(5)
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError("length")
        return raw


class Mux(Handler):
    def do_POST(self):
        match = re.fullmatch(r"/ring/([a-zA-Z0-9_-]{1,80})", self.path)
        consumer = match.group(1) if match else ""
        target = self.server.routes.get(consumer)
        if target is None:
            return self.reply(404)
        if any(len(self.headers.get_all(key, [])) != 1 for key in self.headers.keys()
               if key.lower().startswith("x-bus-")):
            return self.reply(400)
        if self.headers.get("X-Bus-Consumer") != consumer:
            return self.reply(421)
        try:
            raw = self.body()
        except (ValueError, OSError):
            return self.reply(400)
        headers = {k: v for k, v in self.headers.items()
                   if k.lower().startswith("x-bus-")}
        headers["Content-Type"] = "application/json"
        connection = http.client.HTTPConnection("127.0.0.1", target, timeout=5)
        try:
            connection.request("POST", "/ring", body=raw, headers=headers)
            status = connection.getresponse().status
        except TimeoutError:
            return self.reply(504)
        except (OSError, http.client.HTTPException):
            return self.reply(502)
        finally:
            connection.close()
        self.reply(status)

    def do_GET(self):
        self.reply(200 if self.path == "/health" else 404)


def initialize(db, consumer):
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS identity (consumer TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS rings (message_id TEXT PRIMARY KEY, receipt TEXT NOT NULL)")
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT consumer FROM identity").fetchone()
        if row and row[0] != consumer:
            raise ValueError("database belongs to another consumer")
        if not row:
            conn.execute("INSERT INTO identity VALUES (?)", (consumer,))


class Listener(Handler):
    def do_GET(self):
        self.reply(200 if self.path == "/health" else 404)

    def do_POST(self):
        if self.path != "/ring":
            return self.reply(404)
        if self.headers.get("X-Bus-Consumer") != self.server.consumer:
            return self.reply(421)
        try:
            raw = self.body()
        except (ValueError, OSError):
            return self.reply(400)
        ts = self.headers.get("X-Bus-Timestamp", "")
        signature = self.headers.get("X-Bus-Signature", "")
        if not re.fullmatch(r"[0-9]{1,12}", ts) or abs(time.time() - int(ts)) > 300:
            return self.reply(401)
        expected = "sha256=" + hmac.new(self.server.secret, ts.encode() + b"." + raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature.encode(), expected.encode()):
            return self.reply(401)
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict) or not isinstance(payload.get("message_id"), str) or not NAME.fullmatch(payload["message_id"]):
                raise ValueError("message_id")
            sender = payload.get("from")
            if not isinstance(sender, str) or not NAME.fullmatch(sender):
                raise ValueError("from")
            ref = payload.get("ref")
            if ref is not None and (not isinstance(ref, dict) or set(ref) != {"repo", "number"} or
                    not isinstance(ref["repo"], str) or not REPO.fullmatch(ref["repo"]) or
                    not isinstance(ref["number"], str) or not NUMBER.fullmatch(ref["number"])):
                raise ValueError("ref")
            event_actor = payload.get("event_actor")
            if event_actor is not None and (
                    sender != "github-webhook" or not isinstance(event_actor, dict) or
                    set(event_actor) != {"id", "login"} or
                    type(event_actor["id"]) is not int or not 0 < event_actor["id"] <= 9007199254740991 or
                    not isinstance(event_actor["login"], str) or
                    not re.fullmatch(r"[A-Za-z0-9-]{1,100}", event_actor["login"])):
                raise ValueError("event_actor")
            receipt = json.dumps({"consumer": self.server.consumer,
                                  "received_at": int(time.time()),
                                  **{key: payload.get(key) for key in ("message_id", "channel", "thread_id", "sent_at")},
                                  "from": sender, "ref": ref, "event_actor": event_actor})
        except (ValueError, UnicodeError):
            return self.reply(400)
        try:
            with closing(sqlite3.connect(self.server.db, timeout=5)) as conn, conn:
                conn.execute("INSERT OR IGNORE INTO rings VALUES (?, ?)", (payload["message_id"], receipt))
        except sqlite3.Error:
            return self.reply(503)
        self.reply(204)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="mode", required=True)
    mux = sub.add_parser("mux")
    mux.add_argument("--config", required=True, type=Path)
    listen = sub.add_parser("listen")
    listen.add_argument("--consumer", required=True, type=name)
    listen.add_argument("--port", required=True, type=int)
    listen.add_argument("--secret-file", required=True, type=Path)
    listen.add_argument("--db", required=True, type=Path)
    read = sub.add_parser("read")
    read.add_argument("--consumer", required=True, type=name)
    read.add_argument("--db", required=True, type=Path)
    read.add_argument("--after", type=int, default=0)
    read.add_argument("--sequence", action="store_true")
    args = parser.parse_args()
    if args.mode == "read":
        if not args.db.is_file():
            parser.error("database does not exist")
        with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            if conn.execute("SELECT consumer FROM identity").fetchone() != (args.consumer,):
                parser.error("database belongs to another consumer")
            query = "SELECT rowid, receipt FROM rings WHERE rowid > ? ORDER BY rowid"
            if args.sequence:
                query += " LIMIT 1000"
            for sequence, receipt in conn.execute(query, (args.after,)):
                if args.sequence:
                    try:
                        decoded = json.loads(receipt)
                    except (ValueError, TypeError):
                        decoded = None
                    print(json.dumps({"sequence": sequence, "receipt": decoded}))
                else:
                    print(receipt)
        return
    if args.mode == "mux":
        config = json.loads(args.config.read_text())
        mapping = routes(config)
        bind_port = port(config.get("port", 9870))
        if bind_port in mapping.values():
            parser.error("mux and listener ports must differ")
        server = ThreadingHTTPServer(("127.0.0.1", bind_port), Mux)
        server.routes = mapping
    else:
        if args.secret_file.stat().st_mode & 0o077:
            parser.error("secret file must have no group or other permissions")
        secret = args.secret_file.read_bytes().strip()
        if not secret:
            parser.error("secret file is empty")
        initialize(args.db, args.consumer)
        server = ThreadingHTTPServer(("127.0.0.1", port(args.port)), Listener)
        server.consumer, server.secret, server.db = args.consumer, secret, args.db
    with server:
        server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.exit(str(exc))
