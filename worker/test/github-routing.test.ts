import { DatabaseSync } from "node:sqlite";
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { routeGithubEvent, retryGithubEvents } from "../src/github-routing";

function fixture() {
  const db = new DatabaseSync(":memory:");
  db.exec(readFileSync("schema.sql", "utf8"));
  db.exec("INSERT INTO github_events (delivery_id, body_sha256, repository, pr, event, action, url) VALUES ('d1','hash1','example/project',12,'pull_request_review','submitted','https://github.com/example/project/pull/12')");
  const DB = {
    prepare(sql: string) {
      let args: (string | number | null)[] = [];
      const stmt = {
        bind(...values: (string | number | null)[]) { args = values; return stmt; },
        async first() { return db.prepare(sql).get(...args) ?? null; },
        async run() { return { meta: { changes: Number(db.prepare(sql).run(...args).changes) } }; },
        async all() { return { results: db.prepare(sql).all(...args) }; },
        execute() { return { meta: { changes: Number(db.prepare(sql).run(...args).changes) } }; },
      };
      return stmt;
    },
    async batch(stmts: { execute(): unknown }[]) {
      db.exec("BEGIN");
      try { const result = stmts.map(stmt => stmt.execute()); db.exec("COMMIT"); return result; }
      catch (e) { db.exec("ROLLBACK"); throw e; }
    },
  };
  const env = { DB, MCP_TOKEN: "alpha=fixture-a,beta=fixture-b",
    GITHUB_ROUTES: JSON.stringify([{ repository: "example/project", pr: 12, channel: "general", consumers: ["alpha"] }]) };
  return { db, env };
}
describe("GitHub routing", () => {
  it("publishes once to the configured recipient and preserves ack requirements", async () => {
    const { db, env } = fixture();
    await Promise.all([routeGithubEvent(env as never, "d1"), routeGithubEvent(env as never, "d1")]);
    const messages = db.prepare("SELECT * FROM messages").all();
    expect(messages).toHaveLength(1);
    expect(messages[0]).toMatchObject({ to_json: '["alpha"]', requires_ack: 1, type: "status" });
    expect(db.prepare("SELECT route_state FROM github_events").get()).toMatchObject({ route_state: "routed" });
    db.close();
  });
  it("does not starve a routable event behind more than 100 unmatched events", async () => {
    const { db, env } = fixture();
    const insert = db.prepare("INSERT INTO github_events (delivery_id, body_sha256, repository, pr, event, action, url, received_at) VALUES (?, ?, 'other/repo', 1, 'pull_request', 'opened', 'https://example.test', '2000-01-01')");
    for (let i = 0; i < 101; i++) insert.run("unmatched-" + i, "hash-" + i);
    await retryGithubEvents(env as never);
    await retryGithubEvents(env as never);
    expect(db.prepare("SELECT route_state FROM github_events WHERE delivery_id='d1'").get()?.route_state).toBe("routed");
    expect(db.prepare("SELECT count(*) AS n FROM github_events WHERE route_state='unrouted'").get()?.n).toBe(101);
    db.close();
  });
  it("retries unmatched events after configuration is fixed", async () => {
    const { db, env } = fixture();
    const saved = env.GITHUB_ROUTES;
    env.GITHUB_ROUTES = JSON.stringify([{ repository: "example/project", channel: "general", consumers: ["missing"] }]);
    await retryGithubEvents(env as never);
    expect(db.prepare("SELECT count(*) AS n FROM messages").get()?.n).toBe(0);
    env.GITHUB_ROUTES = saved;
    await retryGithubEvents(env as never);
    expect(db.prepare("SELECT count(*) AS n FROM messages").get()?.n).toBe(1);
    db.close();
  });
});
