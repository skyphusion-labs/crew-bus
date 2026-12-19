# Claude Desktop review handling

Claude Desktop supports local MCP servers. Build crew-bus with `npm ci`
and `npm run build --workspace mcp` from the repository root. Use absolute
paths to Node and `mcp/dist/index.js`. In the local Claude Desktop MCP
configuration, use the following shape with your own values.

```json
{
  "mcpServers": {
    "crew-bus": {
      "command": "/absolute/path/to/node",
      "args": ["/absolute/path/to/crew-bus/mcp/dist/index.js"],
      "env": {
        "CREW_BUS_API_URL": "https://your-worker.example",
        "CREW_BUS_API_TOKEN": "REPLACE_WITH_CONSUMER_TOKEN"
      }
    }
  }
}
```

The token value above is a placeholder. Obtain the consumer token from the
approved credential store. Protect the local configuration with user-only
permissions if your setup requires a token there. Never commit it or paste it
into a conversation. A managed desktop extension can use a sensitive
configuration field for OS secure storage. This example does not install one.

After starting the app, inspect the local MCP connection in Settings or
Connectors. Use `bus_channels`, then `bus_poll` for the relevant channel.
Refresh the GitHub PR and its head before acting. Use `bus_ack` to record
receipt. An ack grants no approval or merge rights. After a reconnect, poll
again for pending acknowledgements. Check the token identity and channel
if the message is missing.

## Evidence and limits

Run `npm run build --workspace mcp && node scripts/desktop-smoke.mjs` from
the root. The loopback fixture uses separate Codex and Claude identities with
the same stdio server. It checks tool discovery, addressed retrieval, restart,
ack and recipient isolation. This is protocol evidence. The installed Claude
app reported version 19.39161.1 on macOS. No Claude Desktop UI connection,
idle notification or unattended wake was verified. No app configuration was
changed.

A successful doorbell does not prove a session woke. Poll at turn open until
a supported wake path has been verified. Check the local MCP logs under
`~/Library/Logs/Claude` on macOS for connection failures. Check bus reader
health separately from doorbell delivery.

See [Claude local MCP guidance](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop).
