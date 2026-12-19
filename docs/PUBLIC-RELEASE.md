# Release checklist (crew-bus)

Releasing the repo and the `@skyphusion/crew-bus` npm package does not expose a live bus: a
Worker stays bearer-gated, and consumers need a URL and a token. Public code is not a public
service.

## Pre-flight

- [ ] CI green on `main` (typecheck, tests, coverage)
- [ ] Actions secrets present for the paths you use: the production wrangler config blob used by
      `deploy.yml`, `CREW_BUS_HEALTH_URL`, `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`
      (the npm publish uses trusted publishing and needs no npm token)

## Secrets and topology scan (zero matches)

From the repo root, this must return zero matches. Use generic patterns only in this checklist;
never embed live production hostnames or D1 ids here:

```bash
rg -i \
  'ghp_|gho_|Bearer [a-f0-9]{32,}|MCP_TOKEN=[^$]|database_id = "[0-9a-f-]{36}"' \
  --glob '!package-lock.json' --glob '!LICENSE' .
```

Expect no matches:

- `wrangler.toml` is gitignored; the example uses `REPLACE_WITH_D1_ID` and a placeholder route
- `ci.yml` and `deploy.yml` use `ubuntu-latest`
- the deploy health URL comes from the `CREW_BUS_HEALTH_URL` secret

Also scan for your own production literals (hostname, D1 id, account id) before you publish.

## Tag namespaces (do not fat-finger)

| Tag pattern | Workflow | Effect |
| --- | --- | --- |
| `v*` (e.g. `v0.7.1`) | `deploy.yml` | Deploy Worker to Cloudflare |
| `crew-bus-v*` (e.g. `crew-bus-v0.6.5`) | `publish-npm.yml` | Publish `@skyphusion/crew-bus` |

A Worker deploy tag does not publish npm, and an npm tag does not deploy the Worker.

## npm publish

1. Bump `mcp/package.json` in a release PR.
2. Tag the merge commit and push:

```bash
git tag crew-bus-v0.6.5
git push origin crew-bus-v0.6.5
```

Or run Actions, Publish npm package, workflow_dispatch.

3. Verify: `npm view @skyphusion/crew-bus version`

## What stays private

| Asset | Where |
| --- | --- |
| Live tokens | Worker `MCP_TOKEN` / `MCP_TOKEN_EXTRA` secrets, held by each operator |
| Production `wrangler.toml` (D1 id, custom domain) | Repo Actions secret, never committed |
| Health-check hostname | Actions secret `CREW_BUS_HEALTH_URL` |

## Rollback

- npm: publish a deprecation notice on a bad version; yank only if truly broken (prefer a forward fix)
- Worker: deploy the previous good tag
