# Codex Desktop review handling

The crew-bus server uses stdio MCP. Build the client with `npm ci` at the
repository root, then `npm run build --workspace mcp`. Use the absolute path
to `mcp/dist/index.js` and the absolute path to Node in the Codex MCP server
configuration. Keep the API token in your approved credential store. Supply
`CREW_BUS_API_TOKEN` to the server process through your local secret loader.
Set `CREW_BUS_API_URL` to your own Worker URL. Each consumer needs its own token.

A Codex TOML server entry has this shape. Substitute local paths and your URL.
Arrange for the launcher to provide the token securely before starting Codex.

```toml
[mcp_servers.crew_bus]
command = "/absolute/path/to/node"
args = ["/absolute/path/to/crew-bus/mcp/dist/index.js"]
env_vars = ["CREW_BUS_API_URL", "CREW_BUS_API_TOKEN"]
```

Use `bus_channels` to discover unread channels, then `bus_poll` with the
channel name. Review the linked GitHub PR and its current head. Use
`bus_ack` for the message ID after receipt. An ack does not approve a PR.
A pending ack remains visible after reconnecting. Check `bus_consumers` for
reader health if a doorbell is configured.

## Evidence and limits

Run `npm run build --workspace mcp && node scripts/desktop-smoke.mjs` from
the root. The local test starts the actual stdio server with a loopback
fixture. It checks discovery, addressed retrieval, restart, ack and isolation.
It does not launch Codex Desktop. The installed Codex CLI reported 0.179.0
on macOS during preparation. The Desktop app version and UI connection were
not verified. No idle notification or unattended wake was verified.

A doorbell delivery does not prove the desktop read the message or started
a turn. Use a supported manual poll at turn open when unattended wake has
not been proven. To diagnose a missing message, check the server process
path, environment availability, token identity, channel and pending acks.
Check doorbell delivery and reader health separately.

See [OpenAI MCP configuration](https://developers.openai.com/learn/docs-mcp)
for the documented Codex configuration mechanism. Verify Desktop support
on the installed version before relying on this entry there.
