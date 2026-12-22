import { createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { describe, expect, it } from "vitest";
import { handleGithubWebhook } from "../src/github-ingress";

const secret = "synthetic-fixture-secret";
function fixture() {
  const sqlite = new DatabaseSync(":memory:");
  for (const f of ["0002_github_events", "0003_github_routing", "0004_github_conclusion", "0005_github_actor_id"])
    sqlite.exec(readFileSync(`migrations/${f}.sql`, "utf8"));
  const DB = {
    prepare(sql: string) {
      return { bind(...args: (string | number | null)[]) {
        return { async run() { return { meta: { changes: Number(sqlite.prepare(sql).run(...args).changes) } }; } };
      } };
    },
  };
  return { sqlite, env: { DB, GITHUB_WEBHOOK_SECRET: secret, GITHUB_REPOSITORIES: "example/project" } as unknown as import("../src/env").Env };
}
const payload = {
  action: "submitted", repository: { full_name: "example/project" },
  sender: { id: 1, login: "reviewer" }, pull_request: { number: 12, head: { sha: "a".repeat(40) } },
  review: { body: "private text must not be stored" },
};
function request(body: unknown = payload, event = "pull_request_review", delivery = "delivery-1", signed = true) {
  const raw = JSON.stringify(body);
  const signature = createHmac("sha256", secret).update(raw).digest("hex");
  return new Request("https://example.test/webhooks/github", {
    method: "POST", body: raw,
    headers: { "x-hub-signature-256": "sha256=" + (signed ? signature : "0".repeat(64)),
      "x-github-event": event, "x-github-delivery": delivery },
  });
}
describe("GitHub ingress", () => {
  it("is opt-in and rejects invalid signatures and repositories", async () => {
    const { sqlite, env } = fixture();
    expect((await handleGithubWebhook(request(), {} as never)).status).toBe(404);
    expect((await handleGithubWebhook(request(payload, undefined, undefined, false), env)).status).toBe(401);
    expect((await handleGithubWebhook(request({ ...payload, repository: { full_name: "other/repo" } }), env)).status).toBe(403);
    expect(sqlite.prepare("SELECT count(*) AS n FROM github_events").get()?.n).toBe(0);
    sqlite.close();
  });
  it("deduplicates signed content across delivery IDs and checks event shape", async () => {
    const { sqlite, env } = fixture();
    expect(await (await handleGithubWebhook(request(payload, "pull_request_review", "ABC-123"), env)).json()).toEqual({ result: "stored" });
    expect(await (await handleGithubWebhook(request(payload, "pull_request_review", "other-id"), env)).json()).toEqual({ result: "duplicate" });
    expect(await (await handleGithubWebhook(request(payload, "pull_request_review", "abc-123"), env)).json()).toEqual({ result: "duplicate" });
    expect((await handleGithubWebhook(request(payload, "pull_request", "third-id"), env)).status).toBe(400);
    expect(sqlite.prepare("SELECT count(*) AS n FROM github_events").get()?.n).toBe(1);
    sqlite.close();
  });
  it("stores minimal metadata once across concurrent retries", async () => {
    const { sqlite, env } = fixture();
    const responses = await Promise.all([handleGithubWebhook(request(), env), handleGithubWebhook(request(), env)]);
    const results = await Promise.all(responses.map(r => r.json()));
    expect(results).toEqual(expect.arrayContaining([{ result: "stored" }, { result: "duplicate" }]));
    const rows = sqlite.prepare("SELECT * FROM github_events").all();
    expect(rows).toHaveLength(1);
    expect(JSON.stringify(rows)).not.toContain("private text");
    expect(rows[0]).toMatchObject({ pr: 12, actor: "reviewer", actor_id: 1, commit_sha: "a".repeat(40), url: "https://github.com/example/project/pull/12" });
    sqlite.close();
  });
  it("ignores unsupported events and missing PR associations", async () => {
    const { sqlite, env } = fixture();
    expect((await handleGithubWebhook(request(payload, "push"), env)).status).toBe(202);
    expect((await handleGithubWebhook(request({ ...payload, action: "completed", check_run: { pull_requests: [] } }, "check_run"), env)).status).toBe(202);
    expect((await handleGithubWebhook(request({ ...payload, action: "created", pull_request: undefined, comment: { id: 1 }, issue: { number: 1 } }, "issue_comment"), env)).status).toBe(202);
    expect((await handleGithubWebhook(request(payload, "ping"), env)).status).toBe(200);
    expect(sqlite.prepare("SELECT count(*) AS n FROM github_events").get()?.n).toBe(0);
    sqlite.close();
  });
  it("rejects oversized payloads and permits retry after storage failure", async () => {
    const { sqlite, env } = fixture();
    expect((await handleGithubWebhook(request({ ...payload, body: "x".repeat(1024 * 1024) }), env)).status).toBe(413);
    await expect(handleGithubWebhook(request(), { ...env, DB: { prepare() { throw Error("unavailable"); } } } as never)).rejects.toThrow();
    expect(await (await handleGithubWebhook(request(), env)).json()).toEqual({ result: "stored" });
    sqlite.close();
  });
  it("stores the check_suite conclusion and rejects odd values", async () => {
    const { sqlite, env } = fixture();
    const suite = (conclusion: unknown) => ({ action: "completed", repository: { full_name: "example/project" },
      sender: { login: "gh" }, check_suite: { conclusion, head_sha: "a".repeat(40), pull_requests: [{ number: 12, head: { sha: "a".repeat(40) } }] } });
    expect((await handleGithubWebhook(request(suite("failure"), "check_suite", "cs1"), env)).status).toBe(200);
    expect((await handleGithubWebhook(request(suite("Bad Value!"), "check_suite", "cs2"), env)).status).toBe(200);
    expect(sqlite.prepare("SELECT conclusion FROM github_events WHERE delivery_id='cs1'").get()?.conclusion).toBe("failure");
    expect(sqlite.prepare("SELECT conclusion FROM github_events WHERE delivery_id='cs2'").get()?.conclusion).toBeNull();
  });
});
