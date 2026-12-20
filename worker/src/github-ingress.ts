import { routeGithubEvent } from "./github-routing";
import type { Env } from "./env";

const MAX_BYTES = 1024 * 1024;
const actions: Record<string, readonly string[]> = {
  pull_request_review: ["submitted", "edited", "dismissed"],
  pull_request_review_comment: ["created", "edited", "deleted"],
  issue_comment: ["created", "edited", "deleted"],
  pull_request: ["opened", "reopened", "synchronize", "closed", "ready_for_review"],
  check_run: ["completed"],
  check_suite: ["completed"],
};

function reply(status: number, result: string): Response {
  return Response.json({ result }, { status });
}

function object(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown> : {};
}

async function readLimited(request: Request): Promise<Uint8Array<ArrayBuffer> | null> {
  if (!request.body) return new Uint8Array();
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let length = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    length += value.byteLength;
    if (length > MAX_BYTES) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  const bytes = new Uint8Array(length);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.length;
  }
  return bytes;
}

export async function handleGithubWebhook(request: Request, env: Env, ctx?: ExecutionContext): Promise<Response> {
  if (!env.GITHUB_WEBHOOK_SECRET || !env.GITHUB_REPOSITORIES) return reply(404, "disabled");
  if (request.method !== "POST") return reply(405, "method");
  const signature = request.headers.get("x-hub-signature-256") ?? "";
  if (!/^sha256=[0-9a-f]{64}$/i.test(signature)) return reply(401, "signature");
  const bytes = await readLimited(request);
  if (!bytes) return reply(413, "size");
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(env.GITHUB_WEBHOOK_SECRET),
    { name: "HMAC", hash: "SHA-256" }, false, ["verify"]);
  const digest = Uint8Array.from(signature.slice(7).match(/../g)!, hex => parseInt(hex, 16));
  if (!await crypto.subtle.verify("HMAC", key, digest, bytes)) return reply(401, "signature");
  let payload: Record<string, unknown>;
  try {
    payload = object(JSON.parse(new TextDecoder().decode(bytes)));
  } catch {
    return reply(400, "json");
  }
  const repo = object(payload.repository).full_name;
  const allowed = env.GITHUB_REPOSITORIES.split(",").map(s => s.trim().toLowerCase());
  if (typeof repo !== "string" || !/^[\w.-]+\/[\w.-]+$/.test(repo) || !allowed.includes(repo.toLowerCase()))
    return reply(403, "repository");
  const event = request.headers.get("x-github-event") ?? "";
  if (event === "ping") return reply(200, "pong");
  const action = payload.action;
  if (!Object.hasOwn(actions, event)) return reply(202, "ignored");
  // GitHub signs the body only. Require the payload shape to agree with the
  // unsigned event header before using it to classify a delivery.
  const has = (name: string) => Object.keys(object(payload[name])).length > 0;
  const shapeMatches =
    event === "pull_request_review" ? has("review") && has("pull_request") && !has("comment") :
    event === "pull_request_review_comment" ? has("comment") && has("pull_request") && !has("review") :
    event === "issue_comment" ? has("comment") && has("issue") && !has("pull_request") :
    event === "pull_request" ? has("pull_request") && !has("review") && !has("comment") :
    event === "check_run" ? has("check_run") && !has("check_suite") :
    event === "check_suite" ? has("check_suite") && !has("check_run") : false;
  if (!shapeMatches) return reply(400, "event_shape");
  if (typeof action !== "string" || !actions[event].includes(action)) return reply(202, "ignored");
  const delivery = (request.headers.get("x-github-delivery") ?? "").toLowerCase();
  if (!/^[a-zA-Z0-9-]{1,128}$/.test(delivery)) return reply(400, "delivery");
  const pr = event === "issue_comment" ? object(payload.issue) :
    event === "check_run" || event === "check_suite"
      ? object((object(payload[event]).pull_requests as unknown[] | undefined)?.[0])
      : object(payload.pull_request);
  if (event === "issue_comment" && !pr.pull_request) return reply(202, "ignored");
  const number = pr.number;
  if (typeof number !== "number" || !Number.isSafeInteger(number) || number < 1) return reply(202, "ignored");
  const actor = object(payload.sender).login;
  const actorId = object(payload.sender).id;
  const sha = object(pr.head).sha ?? object(payload.review).commit_id ?? object(payload[event]).head_sha;
  const rawConclusion = event === "check_suite" ? object(payload.check_suite).conclusion : undefined;
  const conclusion = typeof rawConclusion === "string" && /^[a-z_]{1,32}$/.test(rawConclusion) ? rawConclusion : null;
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  const bodyHash = Array.from(hash, b => b.toString(16).padStart(2, "0")).join("");
  const result = await env.DB.prepare(
    "INSERT INTO github_events (delivery_id, body_sha256, repository, pr, event, action, actor, commit_sha, url, conclusion, actor_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING"
  ).bind(delivery, bodyHash, repo, number, event, action,
    typeof actor === "string" && /^[\w-]{1,100}$/.test(actor) ? actor : null,
    typeof sha === "string" && /^[a-f0-9]{40}$/i.test(sha) ? sha : null,
    `https://github.com/${repo}/pull/${number}`, conclusion,
    typeof actorId === "number" && Number.isSafeInteger(actorId) && actorId > 0 ? actorId : null).run();
  if (ctx && env.GITHUB_ROUTES) ctx.waitUntil(routeGithubEvent(env, delivery).catch(() => {
    console.error(JSON.stringify({ event: "github_route_failed", delivery }));
  }));
  return reply(200, result.meta.changes ? "stored" : "duplicate");
}
