# crew-bus

This file is the guide for any coding agent and any contributor. Follow it.

crew-bus is a message bus for multiple agent runtimes: a Cloudflare Worker (D1 store,
Streamable-HTTP MCP at `/mcp`) plus a stdio MCP client. See [README.md](README.md) for
setup and [docs/agent-discipline.md](docs/agent-discipline.md) for how agents should use it.
Git (PRs, issues) stays the durable contract; the bus is the live layer on top.

## Layout

| Path | Role | Version pin |
|------|------|-------------|
| `worker/` | Cloudflare Worker + D1 + Streamable-HTTP MCP at `/mcp` | `worker/package.json` |
| `mcp/` | Stdio MCP client `@skyphusion/crew-bus` | `mcp/package.json` |

The repo is one npm workspace with a single root `package-lock.json`. Run `npm ci` at the root.

## Conventions

- `npm run typecheck` in `worker/` and `mcp/` is a CI gate (`tsc --noEmit`). `npm test` in each
  package must pass too.
- Mirror every wrangler binding in the hand-authored `Env` interface (`worker/src/env.ts`).
- Per-consumer bearer tokens: comma-separated `name=token` entries in the `MCP_TOKEN` secret.
- Roster additions are additive through `MCP_TOKEN_EXTRA`, never a rewrite of `MCP_TOKEN`.
  Worker secrets are write-only, so one dropped entry in a rewrite silently 401s that consumer.
  Both secrets are joined by `rosterSecret(env)` in `worker/src/auth.ts`. Never read
  `env.MCP_TOKEN` directly at a call site.
- The production `wrangler.toml` is not in git. `deploy.yml` materializes it from a repo Actions
  secret (`scripts/materialize-config.mjs`). Local operators copy `worker/wrangler.toml.example`.
- No em-dashes (U+2014) or en-dashes (U+2013) in source or docs.
- Never commit a secret, a live token, a production hostname, or a D1 database id.

## Dual version trains (do not mix)

Worker and MCP package versions move independently. Trust each `package.json` and its tag
namespace; do not assume they share a number.

| Tag pattern | Workflow | Effect |
|-------------|----------|--------|
| `v*` (e.g. `v0.7.1`) | `deploy.yml` | Deploy the Worker to Cloudflare |
| `crew-bus-v*` (e.g. `crew-bus-v0.6.5`) | `publish-npm.yml` | Publish `@skyphusion/crew-bus` |

A Worker deploy tag does not publish npm. An npm tag does not deploy the Worker. A merge to
`main` runs CI only and does not redeploy.

## Wake traffic (doorbell)

Anything that must wake another consumer goes as `type=status` or `type=handoff` (or `ruling` /
`question` as appropriate). A pure `type=ack` is a delivery receipt, not a wake path for a
sleeping reader. Prefer `bus_send` with an explicit type when the goal is to ring a doorbell.
Full discipline: [docs/agent-discipline.md](docs/agent-discipline.md).

## Release and tagging

SemVer `0.MINOR.PATCH` (pre-1.0). Checklist: [docs/PUBLIC-RELEASE.md](docs/PUBLIC-RELEASE.md).

Bump at release: a version moves only in a release PR. The release PR bumps the version, then
assembles the changelog. Feature and fix PRs do not bump. The tag goes on that PR's merge commit.

- Version of record for the Worker: `worker/package.json`, `worker/src/version.ts`, and the lockfile.
- Version of record for the client: `mcp/package.json`.
- Before a release PR, check whether a tag already exists for the version in the manifest. If it
  does, the cycle is closed and the release PR bumps. If it does not, a bump landed outside a
  release PR; find out why before bumping again.

Cut a Worker release:

```bash
git fetch origin main && git checkout main && git pull --ff-only
git tag -a vX.Y.Z -m "vX.Y.Z"
git push origin vX.Y.Z
```

The tag must be on `origin/main`; `deploy.yml` asserts this. Cut an npm release by tagging
`crew-bus-vX.Y.Z` (or run the Publish npm package workflow), then check
`npm view @skyphusion/crew-bus version`.

## Security

Report vulnerabilities privately; see [SECURITY.md](SECURITY.md). Do not describe an unpatched
vulnerability in a public issue, PR, commit message, or branch name.
