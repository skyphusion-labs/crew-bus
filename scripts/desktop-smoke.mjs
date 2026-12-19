// Local protocol smoke test. No desktop configuration or external service is used.
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const messages = [{ id: "fixture-review", channel: "general", type: "status",
  to: ["codex-fixture"], body: "Synthetic review requested. Refresh GitHub state.", requires_ack: true }];
const acked = new Set();
const identities = { "fixture-codex": "codex-fixture", "fixture-claude": "claude-fixture" };
const server = createServer(async (req, res) => {
  const who = identities[(req.headers.authorization ?? "").replace(/^Bearer /, "")];
  const url = new URL(req.url, "http://localhost");
  const reply = (code, data) => { res.writeHead(code, { "content-type": "application/json" }); res.end(JSON.stringify(data)); };
  if (!who) return reply(401, { error: "unauthorized" });
  if (url.pathname === "/api/channels") return reply(200, { ok: true, channels: [{ channel: "general" }] });
  if (url.pathname === "/api/poll") {
    const visible = messages.filter(m => m.to.includes(who) && !acked.has(who + m.id));
    return reply(200, { ok: true, consumer: who, messages: visible, pending_acks: visible });
  }
  if (url.pathname === "/api/ack" && req.method === "POST") {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    const { message_id } = JSON.parse(raw);
    if (!messages.some(m => m.id === message_id && m.to.includes(who))) return reply(403, { error: "forbidden" });
    acked.add(who + message_id);
    return reply(200, { ok: true });
  }
  return reply(404, { error: "not_found" });
});
await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
const address = server.address();
const base = `http://127.0.0.1:${address.port}`;
const entry = fileURLToPath(new URL("../mcp/dist/index.js", import.meta.url));
async function connect(token) {
  const client = new Client({ name: "fixture-client", version: "1" });
  const transport = new StdioClientTransport({ command: process.execPath, args: [entry],
    env: { CREW_BUS_API_URL: base, CREW_BUS_API_TOKEN: token } });
  await client.connect(transport);
  return client;
}
function unpack(result) {
  assert.equal(result.isError, undefined);
  return JSON.parse(result.content[0].text);
}
let client;
try {
  client = await connect("fixture-codex");
  const tools = (await client.listTools()).tools.map(t => t.name);
  for (const name of ["bus_channels", "bus_poll", "bus_ack"]) assert.ok(tools.includes(name));
  await client.callTool({ name: "bus_channels", arguments: {} });
  const poll = () => client.callTool({ name: "bus_poll", arguments: { channel: "general" } }).then(unpack);
  assert.equal((await poll()).messages[0].id, "fixture-review");
  await client.close();
  client = await connect("fixture-codex");
  assert.equal((await poll()).pending_acks[0].id, "fixture-review");
  const ack = await client.callTool({ name: "bus_ack", arguments: { message_id: "fixture-review" } });
  assert.equal(ack.isError, undefined);
  assert.equal((await poll()).messages.length, 0);
  await client.close();
  client = await connect("fixture-claude");
  assert.equal((await poll()).messages.length, 0);
  console.log("PASS: stdio discovery, addressed retrieval, restart, ack and recipient isolation");
  console.log("Desktop UI, notifications and idle wake were not tested.");
} finally {
  await client?.close();
  await new Promise(resolve => server.close(resolve));
}
