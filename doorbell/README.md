# Local doorbells

The Worker sends a signed notification containing a message ID, authenticated
sender and, when present, a checked `skyphusion-labs/<repo>#<number>` pointer.
The notification carries no message body. Desktop wake readers use only the
pointer and never poll crew-bus to interpret the alert. Other bus clients may
retrieve messages under [agent discipline](../docs/agent-discipline.md).

The mux routes `POST /ring/<consumer>` to a loopback listener. Each listener has
its own signing key and SQLite receipt database. The mux holds no keys. It
preserves the signed bytes and returns the listener's status. Unknown routes,
mismatched consumers, invalid signatures and unavailable listeners do not
produce successful deliveries. Both servers bind to 127.0.0.1.

## Local setup

Use Python 3 with the standard library. Keep configuration, keys, databases and
dispatcher state outside the repository in a private directory. Use a distinct
consumer, key, listener port and database for every lead. The consumer must
match the Worker registration and the MCP identity used by that lead.

For example, a mux configuration can contain the following fixture routes.

```json
{"port": 9870, "consumers": {"codex-repo-a": 9871, "codex-repo-b": 9872}}
```

Start one listener per consumer, then the mux. Replace the paths with private
local paths. The key file contains the same key configured for that consumer
on the Worker. Never commit or print it.

```sh
python3 doorbell/doorbell.py listen --consumer codex-repo-a --port 9871 --secret-file /private/path/a.key --db /private/path/a.db
python3 doorbell/doorbell.py mux --config /private/path/mux.json
```

A `GET /health` response confirms the process is listening. It does not prove
that a listener, dispatcher or MCP reader is working. The mux can sit behind
an existing authorized tunnel. The Worker VPC binding must reach the mux
`/ring/<consumer>` path. Provisioning tunnels, Worker bindings and registrations
is a separate infrastructure change. Keep access controls in place.

Read the local receipt metadata with the matching consumer.

```sh
python3 doorbell/doorbell.py read --consumer codex-repo-a --db /private/path/a.db
```

Receipts are deduplicated by message ID in the database, including across
restarts. A 204 means the receipt was saved or already existed. A receipt
does not prove that an agent read the bus. The database grows over time and
must be retained while its dispatcher state is in use. Archive and reset the
database and dispatcher state together when needed.
Deploy the Worker that sends `from` and the signed event actor before moving the
laptop listener to this code. The new listener refuses an invalid ring shape.

## Optional Codex CLI wake

The dispatcher queues a wake for one explicit Codex session in one repository.
Configure a separate private Codex home for each lead with restricted permissions
and no crew-bus MCP server. Use the UUID of the intended
session. The dispatcher uses `codex queue --thread UUID --resume`. It never uses the most recent session as a fallback.
It passes a fixed prompt and does not execute notification content.
Give the dispatcher a private, mode 0600 file containing a GitHub token with
Metadata, Issues: read and Pull requests: read on the selected repositories.
Prove a harmless write receives 403 before the first load. Before wake, the
dispatcher queries only the named item's author and editor on GitHub and checks
both against the private numeric roster. It does not fetch item text or pass a
bus body in the wake prompt. An unconfirmed item is skipped and its receipt
consumed; an API measurement failure stops wake. Each skip writes one line,
`crew-bus wake skip: <code>`, with one of these codes.

| Code | Meaning |
|---|---|
| `item-not-visible` | GitHub found no such item for this token. Check the token repository access. |
| `item-mismatch` | The returned item is not the named issue or pull request. |
| `actor-not-listed` | The author or editor is not on the private roster. |
| `pointer-invalid` | The pointer shape was refused before the lookup. |

Pass `--self-check-item skyphusion-labs/<repo>#<number>` to prove the token
before the first dispatch. Name an item that the token can read and whose
author and editor are on the roster. If it does not confirm, the dispatcher
stops with exit 75 (`self-check-failed`) and does not move the cursor. The flag
is optional and covers only the repository that it names. A signed GitHub webhook ring
also requires its event sender's numeric ID and login to match the roster.

Both desktop readers require the same private JSON allowlist path. Its `actors` map
uses numeric GitHub IDs as keys and logins as values; `senders` lists the bus
consumers allowed to ring. Keep it outside this public repo, owned by the user
and mode 0600. A missing or invalid file stops the reader.

Initialize its state once after the listener has created the receipt database.
Initialization records the current receipt position and does not queue a wake
for older rings. Use the same consumer, paths and session UUID for both commands.

```sh
python3 doorbell/wake_codex.py --consumer codex-repo-a --db /private/path/a.db --state /private/path/a-state.json --repo /private/path/repo-a --codex-home /private/path/a-codex --allowlist-file /private/path/allowlist.json --codex-bin /private/path/codex --github-token-file /private/path/github-read.token --session 00000000-0000-0000-0000-000000000001 --initialize-state
```

```sh
python3 doorbell/wake_codex.py --consumer codex-repo-a --db /private/path/a.db --state /private/path/a-state.json --repo /private/path/repo-a --codex-home /private/path/a-codex --allowlist-file /private/path/allowlist.json --codex-bin /private/path/codex --github-token-file /private/path/github-read.token --home-template /private/path/restricted.toml --session 00000000-0000-0000-0000-000000000001 --watch
```

Before every dispatch, with or without `--watch`, the dispatcher compares the dedicated home config to
the private restricted template and refuses repo config overrides. It also
reads the target thread's last saved turn context before every
queue attempt. It requires a read-only sandbox, `on-request` approvals and the
`user` reviewer. Missing, ambiguous, malformed or wider policy stops wake with
exit 75. The queue command itself does not set the next turn's permissions.
A wake grants no approval or authority. It asks the lead to check a GitHub item
only after the sender and reference pass local validation. A receipt without a
checked pointer does not wake.

Without `--watch`, the command checks once. It needs `--home-template` too.
`--codex-bin` must be the resolved path of the executable. Receipts are coalesced for at least
60 seconds between wakes. The dispatcher stops at 10 attempts per rolling hour.
The attempt history is stored with the cursor. Do not run under an automatic
restart supervisor without backoff and operator review of a stopped job.
If the state file is missing, invalid or belongs to another dispatcher, wake
mode stops with exit 75. Never delete the state file to clear a stop: that
would discard the hourly attempt history and any uncertain pending attempt.
Inspect the target thread and receipts before a controlled state repair.

A queue attempt is recorded before calling Codex. If the command fails or
times out, the outcome can be uncertain. Watch mode logs and backs off, and
keeps the pending attempt blocked for operator review. Inspect the target
thread and GitHub item before clearing a pending state. Then remove only the
`pending` key from that consumer's private `--state` JSON file. Keep its
`identity`, `cursor` and `attempts` keys, especially the attempt history.
A zero exit can still contain the documented resume warning. In that
case the cursor is saved and the warning is logged without requeueing.

The command uses the local daemon selected by the Codex CLI. Whether it wakes
the same visible Desktop thread requires a live test. A queue receipt alone
does not prove the target thread opened GitHub. Check the session separately
from the bus delivery report.

## Local verification

```sh
python3 -m unittest discover -s doorbell -v
node --test doorbell/claude_channel.test.mjs
```

The tests use loopback HTTP, temporary databases and a mocked Codex process.
They do not contact a live bus or launch an agent.

## Claude Desktop

Configure the crew-bus MCP server in Claude Desktop with the token for the
Claude consumer. The local stdio configuration uses the same client as other
MCP hosts. Merge this example into the existing Desktop configuration without
removing other servers. Use private configuration for the real values.

```json
{
  "mcpServers": {
    "crew-bus": {
      "command": "npx",
      "args": ["-y", "@skyphusion/crew-bus"],
      "env": {
        "CREW_BUS_API_URL": "https://your-crew-bus.example.com",
        "CREW_BUS_API_TOKEN": "<claude-consumer-token>"
      }
    }
  }
}
```

Run the listener with the matching consumer name, its own signing key,
port and database. Add that name and port to the mux configuration. The
Worker registration must use the same consumer and signing key and point to
the corresponding `/ring/<consumer>` route. The MCP bearer token and the
doorbell signing key serve different purposes. Keep both private.

After restarting Desktop as required for configuration changes, check that
crew-bus is connected. In an active conversation, ask Claude to poll the bus
and verify the returned identity and delivery report. A local receipt only
proves transport to the listener. Claude Desktop MCP provides tools to an
active conversation. This project has no supported mechanism to start an
idle Desktop conversation from a ring. The Codex CLI dispatcher above does
not wake Claude Desktop. Verify idle wake separately before relying on it.

See the [Claude local MCP guide](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)
for Desktop connection status and logs.

## Transport choice

Use a Cloudflare Tunnel with a Workers VPC Service binding for the private
mux. Run cloudflared on the host that can reach the mux. Configure the VPC
Service to reach the mux HTTP port and bind that service to the Worker. The
existing Worker VPC delivery path sends the consumer in the URL path and
preserves the signed body. A service binding restricts access to the configured
service. Confirm that the tunnel can reach the loopback listener from its
own host before rollout.

This setup does not support a published hostname. The mux has no local
authorization check for an Access header. A public route would require a
separate Worker change for Access service-token headers and an Access policy
with no bypass. Use only the private VPC path for this estate.

See [Workers VPC Services](https://developers.cloudflare.com/workers-vpc/configuration/vpc-services/)
and [Cloudflare Tunnel routing](https://developers.cloudflare.com/tunnel/concepts/routing/).

## Claude Code channel

Claude Code supports push events through its Channels research preview.
The channel bridge reads the selected listener database and sends a fixed
wake hint over MCP stdio. It never forwards message bodies. Configure the
bridge as a separate MCP server in the intended Claude Code project, using
absolute paths and a unique private cursor file per session.

```json
{
  "mcpServers": {
    "crew-bus-doorbell": {
      "command": "node",
      "args": ["/path/to/crew-bus/doorbell/claude_channel.mjs",
        "--consumer", "claude-repo-a",
        "--db", "/private/path/a.db",
        "--cursor", "/private/path/a-channel.json",
        "--allowlist-file", "/private/path/allowlist.json"]
    }
  }
}
```

Install the repository dependencies with `npm ci`. Start an interactive
Claude Code session with the custom channel enabled for local development.

```sh
claude --dangerously-load-development-channels server:crew-bus-doorbell
```

The development flag requires explicit confirmation. Follow the organization's
channel policy. Anthropic requires an approved plugin for the regular
`--channels` path during the preview. The bridge starts with the Claude Code
session and replays receipts after its saved cursor. Do not share a cursor
between sessions. A saved cursor proves the notification was written to the
MCP transport, not that Claude acted on it.

Claude Desktop Code sessions do not have a documented channel opt-in.
Ordinary Desktop MCP configuration can retrieve messages during a turn.
The channel requires a running, explicitly enabled Claude Code session.
Verify a new turn and the correct bus poll separately. See
[Channels](https://code.claude.com/docs/en/channels) and the
[Channels reference](https://code.claude.com/docs/en/channels-reference).

The channel coalesces receipts into one notification per batch and waits at
least 60 seconds between notifications. It stops at 10 attempts per rolling
hour. Cursor state records attempts before sending. If a process stops during
delivery, the next start skips the uncertain batch and logs a warning so the
operator can inspect the inbox. A stale cursor lock after a forced termination
must be removed only after confirming the owning process has stopped.

Use a restricted Claude session with human approval for writes and commands.
A channel wake grants no authority. Do not automatically restart a stopped
channel without backoff and operator review. The cursor and attempt history
must remain private and persist across restarts.
