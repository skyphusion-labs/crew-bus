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
    db.exec("UPDATE github_events SET actor='fixture-user', actor_id=1 WHERE delivery_id='d1'");
    await Promise.all([routeGithubEvent(env as never, "d1"), routeGithubEvent(env as never, "d1")]);
    const messages = db.prepare("SELECT * FROM messages").all();
    expect(messages).toHaveLength(1);
    expect(messages[0]).toMatchObject({ to_json: '["alpha"]', requires_ack: 1, type: "status" });
    expect(JSON.parse(String(messages[0].refs_json))).toMatchObject({
      event_actor: { id: 1, login: "fixture-user" },
    });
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
  const add = (db: DatabaseSync, id: string, event: string, action: string, conclusion: string | null, sha = "a".repeat(40)) =>
    db.prepare("INSERT INTO github_events (delivery_id, body_sha256, repository, pr, event, action, commit_sha, url, conclusion) VALUES (?, ?, 'example/project', 12, ?, ?, ?, 'https://github.com/example/project/pull/12', ?)")
      .run(id, "h-" + id, event, action, sha, conclusion);
  const state = (db: DatabaseSync, id: string) => db.prepare("SELECT route_state, route_attempts FROM github_events WHERE delivery_id=?").get(id);
  const count = (db: DatabaseSync) => Number(db.prepare("SELECT count(*) AS n FROM messages").get()?.n);

  it("never routes check_run but keeps it stored as skipped", async () => {
    const { db, env } = fixture();
    add(db, "cr1", "check_run", "completed", null);
    await routeGithubEvent(env as never, "cr1");
    expect(count(db)).toBe(0);
    expect(state(db, "cr1")).toMatchObject({ route_state: "skipped", route_attempts: 0 });
    expect(db.prepare("SELECT count(*) AS n FROM github_events WHERE delivery_id='cr1'").get()?.n).toBe(1);
    db.close();
  });
  it("skips check_suite with success, neutral, skipped or no conclusion", async () => {
    const { db, env } = fixture();
    const cases: [string, string | null][] = [["s1", "success"], ["s2", "neutral"], ["s3", "skipped"], ["s4", null]];
    for (const [id, c] of cases) { add(db, id, "check_suite", "completed", c, id.padEnd(40, "0")); await routeGithubEvent(env as never, id); }
    expect(count(db)).toBe(0);
    for (const [id] of cases) expect(state(db, id)).toMatchObject({ route_state: "skipped" });
    db.close();
  });
  it("routes a failing check_suite once per (repo, pr, head sha, conclusion) without requires_ack", async () => {
    const { db, env } = fixture();
    add(db, "f1", "check_suite", "completed", "failure");
    add(db, "f2", "check_suite", "completed", "failure");
    add(db, "f3", "check_suite", "completed", "cancelled");
    add(db, "f4", "check_suite", "completed", "failure", "b".repeat(40));
    for (const id of ["f1", "f2", "f3", "f4"]) await routeGithubEvent(env as never, id);
    const messages = db.prepare("SELECT * FROM messages ORDER BY created_at").all();
    expect(messages).toHaveLength(3);
    expect(messages.every(m => m.requires_ack === 0 && m.type === "status")).toBe(true);
    expect(messages[0].body).toContain("(failure)");
    expect(state(db, "f2")).toMatchObject({ route_state: "routed" });
    db.close();
  });
  it("sets requires_ack per event type", async () => {
    const { db, env } = fixture();
    const cases: [string, string, number][] = [["pull_request_review", "submitted", 1], ["pull_request_review_comment", "created", 1],
      ["issue_comment", "created", 1], ["pull_request", "synchronize", 0]];
    for (const [i, [event, action]] of cases.entries()) { add(db, "e" + i, event, action, null); await routeGithubEvent(env as never, "e" + i); }
    for (const [i, [, , ack]] of cases.entries()) {
      const id = db.prepare("SELECT message_id FROM github_events WHERE delivery_id=?").get("e" + i)?.message_id as string;
      expect(db.prepare("SELECT requires_ack FROM messages WHERE id=?").get(id)?.requires_ack).toBe(ack);
    }
    db.close();
  });
  it("does not retry skipped events, even after the routing config changes", async () => {
    const { db, env } = fixture();
    add(db, "cr2", "check_run", "completed", null);
    add(db, "s9", "check_suite", "completed", "success", "c".repeat(40));
    await retryGithubEvents(env as never);
    expect(state(db, "cr2")).toMatchObject({ route_state: "skipped", route_attempts: 0 });
    expect(state(db, "s9")).toMatchObject({ route_state: "skipped", route_attempts: 0 });
    env.GITHUB_ROUTES = JSON.stringify([{ repository: "example/project", channel: "general", consumers: ["beta"] }]);
    await retryGithubEvents(env as never);
    expect(state(db, "cr2")).toMatchObject({ route_state: "skipped", route_attempts: 0 });
    expect(db.prepare("SELECT count(*) AS n FROM github_events WHERE route_state='pending'").get()?.n).toBe(0);
    db.close();
  });
});
