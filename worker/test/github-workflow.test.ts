import { DatabaseSync } from "node:sqlite";
import { readFileSync } from "node:fs";
import { createHmac } from "node:crypto";
import { afterEach, describe, expect, it, vi } from "vitest";
import worker from "../src/index";
import { purgeExpired } from "../src/store";
import type { Env } from "../src/env";

function fixture() {
  const db = new DatabaseSync(":memory:");
  db.exec(readFileSync("schema.sql", "utf8"));
  db.exec(`INSERT INTO webhook_endpoints
    (consumer,target_kind,url,secret,enabled,created_at,updated_at)
    VALUES ('alpha','url','https://fixture.example/ring','fixture-ring',1,'2026','2026')`);
  const DB = {
    prepare(sql: string) {
      let args: (string | number | null)[] = [];
      const stmt = {
        bind(...values: (string | number | null)[]) { args = values; return stmt; },
        async first() { return db.prepare(sql).get(...args) ?? null; },
        async all() { return { results: db.prepare(sql).all(...args) }; },
        async run() { return { meta: { changes: Number(db.prepare(sql).run(...args).changes) } }; },
        execute() { return { meta: { changes: Number(db.prepare(sql).run(...args).changes) } }; },
      };
      return stmt;
    },
    async batch(stmts: { execute(): unknown }[]) {
      db.exec("BEGIN");
      try { const result = stmts.map(s => s.execute()); db.exec("COMMIT"); return result; }
      catch (e) { db.exec("ROLLBACK"); throw e; }
    },
  };
  const env = { DB, MCP_TOKEN: "alpha=fixture-a,beta=fixture-b",
    GITHUB_WEBHOOK_SECRET: "fixture-secret", GITHUB_REPOSITORIES: "example/project",
    GITHUB_ROUTES: JSON.stringify([{ repository: "example/project", pr: 12, channel: "general", consumers: ["alpha"] }]) } as unknown as Env;
  const pending: Promise<unknown>[] = [];
  const ctx = { waitUntil(p: Promise<unknown>) { pending.push(p); } } as unknown as ExecutionContext;
  const drain = async () => { while (pending.length) await Promise.all(pending.splice(0)); };
  const api = (path: string, token: string, body?: unknown) => worker.fetch(
    new Request("https://fixture.example" + path, { method: body ? "POST" : "GET",
      headers: { authorization: "Bearer " + token, "content-type": "application/json" },
      body: body ? JSON.stringify(body) : undefined }), env, ctx);
  return { db, env, ctx, drain, api };
}

afterEach(() => vi.unstubAllGlobals());
describe("signed GitHub review workflow", () => {
  it("purges expired event metadata with the retention window", async () => {
    const { db, env } = fixture();
    db.exec("INSERT INTO github_events (delivery_id, body_sha256, repository, pr, event, action, url, received_at) VALUES ('old','old','example/project',1,'pull_request','opened','https://example.test','2000-01-01T00:00:00.000Z')");
    await purgeExpired(env.DB, env);
    expect(db.prepare("SELECT count(*) AS n FROM github_events").get()?.n).toBe(0);
    db.close();
  });
  it("keeps acknowledgements independent for two addressed consumers", async () => {
    const { db, env, ctx, drain, api } = fixture();
    env.GITHUB_ROUTES = JSON.stringify([{ repository: "example/project", pr: 12, channel: "general", consumers: ["alpha", "beta"] }]);
    vi.stubGlobal("fetch", async () => new Response(null, { status: 204 }));
    const raw = JSON.stringify({ action: "submitted", repository: { full_name: "example/project" },
      pull_request: { number: 12 }, review: { id: 1 } });
    const request = new Request("https://fixture.example/webhooks/github", { method: "POST", body: raw,
      headers: { "x-github-event": "pull_request_review", "x-github-delivery": "two-readers",
        "x-hub-signature-256": "sha256=" + createHmac("sha256", "fixture-secret").update(raw).digest("hex") } });
    expect((await worker.fetch(request, env, ctx)).status).toBe(200);
    await drain();
    const a = await (await api("/api/poll?channel=general", "fixture-a")).json() as { pending_acks: { id: string }[] };
    const b = await (await api("/api/poll?channel=general", "fixture-b")).json() as { pending_acks: { id: string }[] };
    expect(a.pending_acks).toHaveLength(1);
    expect(b.pending_acks).toHaveLength(1);
    await api("/api/ack", "fixture-a", { message_id: a.pending_acks[0].id });
    const remaining = await (await api("/api/poll?channel=general", "fixture-b")).json() as { pending_acks: unknown[] };
    expect(remaining.pending_acks).toHaveLength(1);
    await api("/api/ack", "fixture-b", { message_id: b.pending_acks[0].id });
    expect(db.prepare("SELECT count(*) AS n FROM acks WHERE message_id=?").get(a.pending_acks[0].id)?.n).toBe(2);
    db.close();
  });
  it("stores, rings, retrieves and acknowledges once for the intended consumer", async () => {
    const { db, env, ctx, drain, api } = fixture();
    const rings: RequestInit[] = [];
    vi.stubGlobal("fetch", async (_url: string, init: RequestInit) => {
      rings.push(init); return new Response(null, { status: 204 });
    });
    const raw = JSON.stringify({ action: "submitted", repository: { full_name: "example/project" },
      sender: { login: "reviewer" }, pull_request: { number: 12, head: { sha: "a".repeat(40) } },
      review: { body: "synthetic private review" } });
    const delivery = () => new Request("https://fixture.example/webhooks/github", {
      method: "POST", body: raw, headers: { "x-github-event": "pull_request_review",
        "x-github-delivery": "fixture-delivery", "x-hub-signature-256": "sha256=" +
          createHmac("sha256", "fixture-secret").update(raw).digest("hex") } });
    expect((await worker.fetch(delivery(), env, ctx)).status).toBe(200);
    await drain();
    expect(rings).toHaveLength(1);
    expect(String(rings[0].body)).not.toContain("private review");
    const beta = await (await api("/api/poll?channel=general", "fixture-b")).json() as { messages: unknown[] };
    expect(beta.messages).toHaveLength(0);
    const hidden = await (await api("/api/github-events", "fixture-b")).json() as { events: unknown[] };
    const visible = await (await api("/api/github-events", "fixture-a")).json() as { events: unknown[] };
    expect(hidden.events).toHaveLength(0);
    expect(visible.events).toHaveLength(1);
    env.GITHUB_EVENT_OPERATORS = "beta";
    const operator = await (await api("/api/github-events", "fixture-b")).json() as { events: unknown[] };
    expect(operator.events).toHaveLength(1);
    const alpha = await (await api("/api/poll?channel=general", "fixture-a")).json() as { pending_acks: { id: string }[] };
    expect(alpha.pending_acks).toHaveLength(1);
    const id = alpha.pending_acks[0].id;
    expect((await api("/api/ack", "fixture-a", { message_id: id })).status).toBe(200);
    expect((await worker.fetch(delivery(), env, ctx)).status).toBe(200);
    await drain();
    expect(db.prepare("SELECT count(*) AS n FROM messages WHERE type='status'").get()?.n).toBe(1);
    expect(db.prepare("SELECT count(*) AS n FROM acks WHERE message_id=?").get(id)?.n).toBe(1);
    db.close();
  });
});
