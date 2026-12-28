# MCP in Elen

Elen reaches **every** tool through MCP (Model Context Protocol), with the official open source
[Python SDK](https://github.com/modelcontextprotocol/python-sdk).

| Server   | What it is | Where it runs |
|----------|------------|---------------|
| built-in | each Elen plugin (mail, calendar, memory, screen, Claude Code, your own) | inside the daemon |
| external | any MCP server you add to the config | its own process (stdio), or remote (Streamable HTTP) |

The guard is not in a server. It is in Elen, in front of every call, so no server can skip your
approval.

## Add a server

In `~/.config/elen/config.toml`:

```toml
[mcp.servers.time]                    # a program on this computer
command = "uvx"
args = ["mcp-server-time"]
read_tools = ["get_current_time", "convert_time"]

[mcp.servers.example]                 # a remote server
url = "https://mcp.example.com/mcp"
token = "env:EXAMPLE_TOKEN"           # sent as "Authorization: Bearer ..."
read_tools = ["get_*", "list_*"]
```

Then `systemctl --user restart elen`, and check with `~/.local/share/elen/venv/bin/elen status`
(`mcp_servers` shows the state and the error of each server). Tools are named `<server>__<tool>`.

| Key | Use |
|-----|-----|
| `command`, `args`, `env`, `cwd` | stdio server. `env` values can be `env:`, `cmd:` or `file:` secrets |
| `url`, `token`, `headers` | remote server. Login through a browser (OAuth) is not supported yet |
| `tools` | offer only these tools to the brain. Default: all |
| `read_tools`, `low_tools`, `write_tools`, `dangerous_tools` | risk level by tool name; `*` is a wildcard; the strictest match wins |
| `trust_annotations` | `true`: believe the server when it says that a tool only reads |
| `recipients` | `{ send = ["to"] }`: arguments with addresses. `to`, `cc`, `bcc`, `recipient(s)`, `attendees` are found without it |
| `untrusted` | `false`: results do not count as outside content. Only for a server that never returns text from other people |
| `timeout` | seconds for one call. Default 120 |
| `enabled` | `false` turns the server off |

## Safety

- **Every external tool asks for your approval** until you list it in `read_tools` or `low_tools`.
  A tool that calls itself destructive becomes `dangerous`.
- List a tool in `read_tools` only if it reads. The proactive agent can use exactly these tools
  without you.
- Results are outside content: after one, every action in the conversation needs your approval.
- A stdio server is a program that runs with your user rights, outside the approval dialogs.
  Install only servers that you trust, and pin the version (`some-server@1.2.3`).
- Few tools are better than many: every tool description goes to the brain with each request, and
  small local models get confused. Use `tools = [...]`.

When a server stops, its tools disappear and Elen connects again by itself.

## Mail and calendar from open source servers

The built-in `email` and `calendar` plugins stay the better default: they feed the meeting reminders
and VIP alerts, draw visuals, and know the addresses in your contacts. If you want to replace them,
look at [mcp-email-server](https://github.com/Wh1isper/mcp-email-server) (IMAP / SMTP) and
[caldav-mcp](https://github.com/dominik1001/caldav-mcp). They are not tested with Elen. Set
`enabled = false` for the plugin that you replace.
