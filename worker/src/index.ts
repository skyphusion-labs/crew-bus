import { retryGithubEvents } from "./github-routing";
import { handleGithubWebhook } from "./github-ingress";
import type { Env } from "./env";
import { handleApi } from "./api";
import { handleMcp } from "./mcp";
import { purgeExpired } from "./store";
import { VERSION } from "./version";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

export default {
  async fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    const url = new URL(request.url);
    const { pathname } = url;

    if (pathname === "/webhooks/github") return handleGithubWebhook(request, env, ctx);

    if (pathname === "/health") {
      return json({ ok: true, service: "crew-bus", version: VERSION });
    }

    if (pathname === "/mcp") {
      return handleMcp(request, env, ctx);
    }

    if (pathname.startsWith("/api/")) {
      return handleApi(request, env, pathname, ctx);
    }

    return json({ error: "not_found" }, 404);
  },

  async scheduled(_controller: ScheduledController, env: Env, ctx: ExecutionContext): Promise<void> {
    ctx.waitUntil(retryGithubEvents(env));
    ctx.waitUntil(
      purgeExpired(env.DB, env).then((deleted) => {
        console.log(JSON.stringify({ event: "purge", deleted }));
      }),
    );
  },
} satisfies ExportedHandler<Env>;
