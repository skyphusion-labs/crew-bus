# Security Policy

crew-bus is self-hostable software: a Cloudflare Worker with a D1 store, and a stdio MCP client
published to npm as `@skyphusion/crew-bus`. This policy covers vulnerabilities in the crew-bus
**software** and the hosted crew-bus Worker that the maintainers run. Incidents on any other
operator's self-hosted instance are that operator's to handle.

## Supported

Security fixes land on `main` and ship in the next release. Run a current release.

## Reporting a vulnerability

Please report privately, not in a public issue:

- Preferred: GitHub private vulnerability reporting on this repository
  (**Security -> Report a vulnerability**), which opens a private advisory thread.

Include the affected component (`worker/` or `mcp/`), a description, and reproduction steps if
you have them. Please give us a reasonable window to fix and release before public disclosure.
We will acknowledge your report and keep you updated on the fix.

## Scope

In scope: vulnerabilities and incidents affecting the hosted crew-bus instance that the
maintainers run. Report them through the same private reporting path above.

Also in scope: the code in this repository, including bearer-token authentication and roster
handling, per-consumer message visibility, webhook (doorbell) registration and delivery, and the
`/mcp` and `/api/*` endpoints. Out of scope: the configuration, secrets, DNS, and Cloudflare
account of any operator running their own instance; those are the operator's responsibility.
If you are an operator with an incident on your own deployment, this project cannot access or
act on data in an instance it does not run.
