import test from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, rm, readFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { execFileSync } from "node:child_process";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { z } from "zod";

test("Claude channel emits a wake hint for the selected consumer", async () => {
  const dir = await mkdtemp(join(tmpdir(), "crew-bus-channel-test-"));
  const db = join(dir, "rings.db");
  const cursor = join(dir, "cursor.json");
  const client = new Client({ name: "fixture", version: "1.0.0" });
  try {
    execFileSync("python3", ["-c", `
import sys, sqlite3, json
from contextlib import closing
sys.path.insert(0, sys.argv[1])
from doorbell import initialize
initialize(sys.argv[2], "claude-test")
with closing(sqlite3.connect(sys.argv[2])) as conn, conn:
    conn.execute("INSERT INTO rings VALUES (?, ?)", ("m1", json.dumps({"consumer": "claude-test", "message_id": "m1"})))
`, resolve("doorbell"), db], { env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" } });
    const received = new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("No channel notification")), 8000);
      client.setNotificationHandler(z.object({
        method: z.literal("notifications/claude/channel"), params: z.any(),
      }), notification => {
        clearTimeout(timer);
        resolve(notification);
      });
    });
    await client.connect(new StdioClientTransport({ command: process.execPath,
      args: [resolve("doorbell/claude_channel.mjs"), "--consumer", "claude-test", "--db", db, "--cursor", cursor],
      env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" },
    }));
    const notification = await received;
    assert.equal(notification.params.meta.consumer, "claude-test");
    assert.equal(notification.params.meta.message_id, "m1");
    assert.match(notification.params.content, /Poll your inbox/);
    // Notification write and cursor rename are separate asynchronous operations.
    for (let attempt = 0; attempt < 50; attempt++) {
      try {
        assert.equal(JSON.parse(await readFile(cursor, "utf8")).sequence, 1);
        return;
      } catch (error) {
        if (error.code !== "ENOENT") throw error;
        await new Promise(resolve => setTimeout(resolve, 20));
      }
    }
    assert.fail("Cursor was not saved");
  } finally {
    await client.close();
    await rm(dir, { recursive: true, force: true });
  }
});
