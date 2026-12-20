// Hand-authored binding surface. Do not generate worker-configuration.d.ts.

// #40: Workers VPC bindings for per-box doorbell muxes. Declared here (the
// hand-authored binding surface) and mirrored in wrangler.toml [[vpc_services]].
// A webhook row of target_kind "vpc" names ONE of these; setWebhook rejects any
// binding not on this allowlist, so a typo cannot silently register an unroutable
// doorbell. OPTIONAL so the Worker deploys before the VPC service is provisioned
// (the vivijure-cf AUDIO_MIX_VPC mux-phase precedent); a registered-but-unbound
// target logs and degrades to poll rather than throwing.
//
// RANCID_DOORBELL_VPC retired 2026-07-28: the per-box mux it named is
// gone and nothing listens there, so there is no listener to ring. The allowlist is the thing that stops a webhook row naming a binding the
// Worker cannot route, so a retired box has to come OFF it.
//
// LAPTOP_DOORBELL_VPC (fc#3016): the laptop doorbell mux behind a dedicated tunnel and VPC service.
// DISCHORD_DOORBELL_VPC stays listed until its retirement lands (crew-bus#183).
export const VPC_DOORBELL_BINDINGS = ["DISCHORD_DOORBELL_VPC", "LAPTOP_DOORBELL_VPC"] as const;
export type VpcDoorbellBinding = (typeof VPC_DOORBELL_BINDINGS)[number];
export function isVpcDoorbellBinding(name: string): name is VpcDoorbellBinding {
  return (VPC_DOORBELL_BINDINGS as readonly string[]).includes(name);
}

export interface Env {
  DB: D1Database;
  /** Opt-in GitHub inbound webhook secret and comma-separated repository allowlist. */
  GITHUB_WEBHOOK_SECRET?: string;
  GITHUB_REPOSITORIES?: string;
  /** JSON array of repository, optional PR, channel and consumer routes. */
  GITHUB_ROUTES?: string;
  /** Comma-separated consumers permitted to inspect unrouted event metadata. */
  GITHUB_EVENT_OPERATORS?: string;
  // #40 doorbell VPC muxes (optional until provisioned). Keep this list in sync
  // with VPC_DOORBELL_BINDINGS above and wrangler.toml [[vpc_services]].
  DISCHORD_DOORBELL_VPC?: Fetcher;
  LAPTOP_DOORBELL_VPC?: Fetcher;
  /** Comma-separated `consumer=token` entries. wrangler secret put MCP_TOKEN */
  MCP_TOKEN?: string;
  /**
   * ADDITIVE second roster secret, same comma-separated `consumer=token` format.
   * wrangler secret put MCP_TOKEN_EXTRA
   *
   * Workers secrets are write-only, so growing the roster by rewriting MCP_TOKEN
   * means re-supplying every existing entry, and one typo silently 401s that
   * consumer. Two comma-separated secrets concatenate into one valid roster, so
   * new consumers land here and MCP_TOKEN is never touched. Read it ONLY via
   * rosterSecret() in auth.ts, never directly: a call site that reads MCP_TOKEN
   * alone sees a partial roster and 401s everyone in this secret.
   */
  MCP_TOKEN_EXTRA?: string;
  /** Message retention in days (default 30). */
  RETENTION_DAYS?: string;
  // #26 doorbell webhooks: webhook_endpoints.auth_env holds the NAME of a
  // wrangler secret whose value is sent as the Authorization header. The value
  // is looked up dynamically as env[auth_env], so allow string-keyed access to
  // secret bindings not enumerated above (the real creds live in wrangler
  // secrets, D1 stores only the name). Named bindings above keep their types.
  [authEnvBinding: string]: unknown;
}
