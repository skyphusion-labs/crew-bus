import type { Env } from "./env";
import { consumerNames, rosterSecret } from "./auth";
import { isChannel } from "./bus-types";
import { fireWebhooks, getMessage } from "./store";

interface Route { repository: string; pr?: number; channel: string; consumers: string[] }

function routes(raw: unknown): Route[] {
  if (typeof raw !== "string") return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((r): r is Route => r && typeof r.repository === "string" &&
      (r.pr === undefined || Number.isSafeInteger(r.pr) && r.pr > 0) &&
      typeof r.channel === "string" && isChannel(r.channel) &&
      Array.isArray(r.consumers) && r.consumers.length > 0 && r.consumers.length <= 16 &&
      r.consumers.every((c: unknown) => typeof c === "string" && c !== "*"));
  } catch { return []; }
}

interface EventRow {
  delivery_id: string; repository: string; pr: number; event: string; action: string;
  commit_sha: string | null; url: string; received_at: string;
}

async function configFingerprint(env: Env): Promise<string> {
  const names = consumerNames(rosterSecret(env)).sort();
  const data = new TextEncoder().encode(JSON.stringify([env.GITHUB_ROUTES ?? "", names]));
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
  return Array.from(digest, b => b.toString(16).padStart(2, "0")).join("");
}

/** Publish a stored event once. Unmatched events remain visible for operator inspection. */
export async function routeGithubEvent(env: Env, delivery: string): Promise<void> {
  const row = await env.DB.prepare(
    "SELECT * FROM github_events WHERE delivery_id = ? AND route_state = 'pending' AND route_attempts < 5"
  ).bind(delivery).first<EventRow>();
  if (!row) return;
  const candidates = routes(env.GITHUB_ROUTES).filter(r => r.repository.toLowerCase() === row.repository.toLowerCase());
  const route = candidates.find(r => r.pr === row.pr) ?? candidates.find(r => r.pr === undefined);
  const roster = consumerNames(rosterSecret(env));
  if (!route || route.consumers.some(c => !roster.includes(c))) {
    await env.DB.prepare(
      "UPDATE github_events SET route_state = 'unrouted', route_config = ? WHERE delivery_id = ? AND route_state = 'pending'"
    ).bind(await configFingerprint(env), delivery).run();
    return;
  }
  // Reserve an attempt before the transaction. Concurrent workers may reserve
  // attempts, but the stable message ID and conditional update prevent duplicates.
  const attempt = await env.DB.prepare(
    "UPDATE github_events SET route_attempts = route_attempts + 1 WHERE delivery_id = ? AND route_state = 'pending' AND route_attempts < 5"
  ).bind(delivery).run();
  if (!attempt.meta.changes) return;
  const id = "github_" + delivery;
  const body = `GitHub event ${row.event} / ${row.action} for ${row.repository} PR ${row.pr}. Refresh GitHub state before acting. ${row.url}` +
    (row.commit_sha ? ` Event commit: ${row.commit_sha}.` : "");
  const refs = JSON.stringify({ repo: row.repository, pr: String(row.pr) });
  const batch = await env.DB.batch([
    env.DB.prepare(`INSERT INTO messages
      (id, channel, thread_id, from_consumer, to_json, type, priority, body, refs_json, requires_ack, ack_of, created_at)
      SELECT ?, ?, ?, 'github-webhook', ?, 'status', 'normal', ?, ?, 1, NULL, ?
      FROM github_events WHERE delivery_id = ? AND route_state = 'pending'
      ON CONFLICT(id) DO NOTHING`).bind(id, route.channel, "github_" + row.repository + "_" + row.pr,
        JSON.stringify([...new Set(route.consumers)]), body, refs, new Date().toISOString(), delivery),
    env.DB.prepare("UPDATE github_events SET route_state = 'routed', message_id = ? WHERE delivery_id = ? AND route_state = 'pending'")
      .bind(id, delivery),
  ]);
  if (!batch[0].meta.changes) return;
  const message = await getMessage(env.DB, id);
  if (message) await fireWebhooks(env, message, roster);
}

/** Retry stored events on the existing schedule. Polling remains the recovery path for rings. */
export async function retryGithubEvents(env: Env): Promise<void> {
  if (!env.GITHUB_ROUTES) return;
  await env.DB.prepare("UPDATE github_events SET route_state = 'pending' WHERE route_state = 'unrouted' AND route_config != ?")
    .bind(await configFingerprint(env)).run();
  const result = await env.DB.prepare(
    "SELECT delivery_id FROM github_events WHERE route_state = 'pending' AND route_attempts < 5 ORDER BY received_at LIMIT 100"
  ).all<{ delivery_id: string }>();
  for (const row of result.results) {
    try { await routeGithubEvent(env, row.delivery_id); }
    catch { console.error(JSON.stringify({ event: "github_route_failed", delivery: row.delivery_id })); }
  }
}
