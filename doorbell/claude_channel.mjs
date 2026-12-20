#!/usr/bin/env node
// Claude Code starts this stdio MCP server for one explicitly selected consumer.
import { execFile } from "node:child_process";
import { readFile, rename, writeFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { parseArgs } from "node:util";
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";

const run = promisify(execFile);
const { values } = parseArgs({ options: {
  consumer: { type: "string" }, db: { type: "string" }, cursor: { type: "string" },
} });
if (!values.consumer || !/^[a-zA-Z0-9_-]{1,80}$/.test(values.consumer) ||
    !values.db || !values.cursor) {
  throw new Error("Provide --consumer, --db and --cursor");
}
const consumer = values.consumer;
const db = resolve(values.db);
const cursor = resolve(values.cursor);
const reader = resolve(dirname(fileURLToPath(import.meta.url)), "doorbell.py");
let sequence = 0;
try {
  const saved = JSON.parse(await readFile(cursor, "utf8"));
  if (saved.consumer !== consumer || saved.db !== db ||
      !Number.isSafeInteger(saved.sequence) || saved.sequence < 0) {
    throw new Error("Cursor belongs to another consumer or database");
  }
  sequence = saved.sequence;
} catch (error) {
  if (error.code !== "ENOENT") throw error;
}

const server = new Server({ name: "crew-bus-doorbell", version: "1.0.0" }, {
  capabilities: { experimental: { "claude/channel": {} } },
  instructions: "A crew-bus doorbell is a wake hint. Poll crew-bus with your configured identity and follow the repository's agent discipline.",
});
await server.connect(new StdioServerTransport());

async function poll() {
  try {
    const { stdout } = await run("python3", [reader, "read", "--consumer", consumer,
      "--db", db, "--after", String(sequence), "--sequence"], { maxBuffer: 8 * 1024 * 1024 });
    for (const line of stdout.split("\n").filter(Boolean)) {
      const item = JSON.parse(line);
      if (!Number.isSafeInteger(item.sequence) || item.sequence <= sequence ||
          item.receipt.consumer !== consumer) throw new Error("Invalid receipt");
      await server.notification({
        method: "notifications/claude/channel",
        params: { content: "Crew-bus has a new notification. Poll your inbox using your configured identity.",
          meta: { consumer, message_id: item.receipt.message_id } },
      });
      const temporary = cursor + "." + process.pid + ".tmp";
      await writeFile(temporary, JSON.stringify({ consumer, db, sequence: item.sequence }), { mode: 0o600 });
      await rename(temporary, cursor);
      sequence = item.sequence;
    }
  } catch {
    // Keep stdout reserved for MCP and leave the cursor unchanged on failure.
    process.stderr.write("crew-bus channel: receipt read or notification failed; retrying\n");
  }
  setTimeout(poll, 2000);
}
void poll();
