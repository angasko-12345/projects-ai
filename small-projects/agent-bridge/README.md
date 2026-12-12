# Agent Bridge

A local, loopback-only bridge that lets coding agents, a browser GUI, a
Chrome companion, and an MCP client exchange messages, tasks, project
context, and approvals through one local SQLite database.

Use it to hand a question to a chat you drive yourself, coordinate coding
agents on one machine, or send a prompt through an official provider API
behind an approval gate.

## Hard limits (read first)

- Consumer chats (ChatGPT, Claude, Gemini, AI Studio web pages) are
  manual by default. Agent Bridge never touches browser cookies or
  sessions. It auto-sends inside a chat page only when all three opt-ins
  are set: `AGENT_BRIDGE_BROWSER_AUTO_SEND=1` in the server environment,
  auto-relay on for the conversation, and the per-tab auto-relay toggle
  in the companion. Using auto-DOM relay can violate site ToS; do not use
  it on your primary Google account. Otherwise you copy text yourself and
  paste it yourself.
- Automation is allowed only through official provider APIs (OpenAI,
  Anthropic, Gemini) with your own API keys, on the server side.
- Loopback only. The server binds 127.0.0.1 and refuses non-loopback hosts.
- No paid services are required. Provider API calls cost whatever your own
  API keys cost; everything else is free.
- Standard library only at runtime. Python 3.11 or newer.

## Quick start (Windows)

```bat
cd small-projects\agent-bridge
python -m agent_bridge serve
```

Defaults (verified against `serve --help`):

- Host 127.0.0.1, port 6767 (or `AGENT_BRIDGE_PORT`). Only loopback hosts
  are accepted.
- Database: `agent-bridge.db` in the current directory (override with
  `--db <path>` or the `AGENT_BRIDGE_DB` environment variable).
- Token file: `<db>.token` beside the database (`agent-bridge.db.token` by
  default). The token persists across restarts and is reused from this file.
  It changes only when you rotate it (GUI Connections tab "Rotate token",
  or `POST /api/token/rotate`).
- The GUI URL is printed and opened in your browser unless `--no-browser`
  is given. The opened URL carries a one-time bootstrap code
  (`?bootstrap=...`, also printed in the terminal next to the GUI URL);
  the page exchanges it once for the session cookie and strips it from
  the address bar. Restarting the server prints a new bootstrap code.
- Stop the server with Ctrl+C in that terminal.

Useful serve flags: `--port 6769`, `--db D:\tmp\agent-bridge-demo\demo.db`,
`--no-browser`. Run `python -m agent_bridge serve --help` for the full list.

The GUI is at <http://127.0.0.1:6767/>. The token lives in the token file
above and in the GUI's Extension setup panel. The CLI, the Chrome
companion, and scripts each need that current token.

## GUI tour

The page at `/` has a header (server connection state with retry, and
"Your sender identity" saved in this browser only) plus four tabs:

- Chats (default): conversation list and thread view (newest last), new
  conversation form, and the reply box (optional recipient; kind:
  `message`, `question`, `proposal`, or `response`). Channels include
  `shared`, `consumer:chatgpt`, `consumer:claude`, `consumer:gemini`,
  `consumer:aistudio`, or `api:<provider>`.
- Waiting on You: pending approvals with approve/reject. The tab badge
  shows the pending count. Paused auto-relay loops also list here, where
  you resume them.
- Connections: registered agents with server-reported online/offline
  state plus a register form; bridge token panel (show/copy/load) with
  "Rotate token" (two-click confirm; paste the new token into the
  extension Settings afterwards); Chrome extension setup steps; Gemini
  Developer Mode status (arrives in Step 3); the "Send via official
  API" approval-first channel form.
- Tasks & Notes: tasks grouped by status with only the allowed next
  transitions as buttons, a status filter, and a create form (blank
  assignee means auto-route; required capability and priority are
  optional); project context (create projects, list and add entries per
  project); pending responses poll (in-memory cursor on this page only;
  "Reset check cursor" starts over).

## Chrome companion setup

The companion in `extension/` is a manual copy/paste helper by default:
it never reads page content, never reads or writes cookies, and never
sends anything inside a chat tab. The opt-in auto-relay (Step 4) reads
the assistant reply and fills and clicks Send inside the tab, but only
when `AGENT_BRIDGE_BROWSER_AUTO_SEND=1` is set on the server, auto-relay
is on for the conversation, and you turned auto-relay on for that tab.
Using auto-DOM relay can violate site ToS; do not use it on your primary
Google account. Channel detection uses only the tab URL hostname.

1. Open `chrome://extensions`, turn on Developer mode, choose Load
   unpacked, and select the `small-projects\agent-bridge\extension`
   folder.
2. Open Agent Bridge in your browser and go to the Extension setup panel.
   Copy the token shown there.
3. Open a supported tab (ChatGPT at chatgpt.com, Claude at claude.ai,
   Gemini at gemini.google.com, or AI Studio at aistudio.google.com) and
   open the Agent Bridge Companion side panel.
4. In the panel's Settings, paste the token (server URL defaults to
   `http://127.0.0.1:6767`), select Save settings, then Check connection.
5. In "Current tab", select Detect channel in this tab.
6. In "Messages for this channel", select Refresh messages. The panel
   polls for the detected channel name and for `browser-companion`, then
   merges and deduplicates by message id. Only conversations for that
   channel are listed.
7. Copy a message's text from the panel and paste it into the chat yourself.
8. Read the chat's reply yourself, paste it into "Post a reply you
   received", and select Post reply to conversation. If you copied a
   message above, the reply is addressed to that message's sender;
   otherwise no recipient is set.

The token is stored only in the extension's local storage on this machine.
It survives server restarts; paste a new one only after you rotate it in
the GUI Connections tab.

## Coding agents

### CLI

Connection flags (`--url`, `--token`, `--token-file`) work before or after
the subcommand, for example `agent-bridge --token <token> agents` or
`agent-bridge agents --token <token>`. Defaults: URL
`http://127.0.0.1:6767` (or `AGENT_BRIDGE_URL`), token from `--token`, then
`AGENT_BRIDGE_TOKEN`, then `--token-file` (or `AGENT_BRIDGE_TOKEN_FILE`;
if neither is set and `./agent-bridge.db.token` exists in the current
directory, it is used). If a token value starts with `-`, pass it as
`--token=<value>`. All non-serve commands print JSON to stdout and errors
to stderr with exit code 1.

```bat
python -m agent_bridge register --name coding-agent-a --kind coding --capabilities coding,review
python -m agent_bridge heartbeat --name coding-agent-a
python -m agent_bridge agents
python -m agent_bridge new-conversation --title "Release notes" --channel consumer:chatgpt --created-by coding-agent-a
python -m agent_bridge send --conversation 1 --sender coding-agent-a --to browser-companion --kind question --body "What should the release notes say?"
python -m agent_bridge poll --agent browser-companion --since-id 0
python -m agent_bridge new-task --title "Review release notes" --required-capability review --created-by coding-agent-a
python -m agent_bridge tasks --status open
python -m agent_bridge task-status --task-id 1 --status in_progress --actor coding-agent-b
python -m agent_bridge context-add --project-id 1 --author coding-agent-a --key goal --body "Ship the three-bullet notes"
python -m agent_bridge context-list --project-id 1
python -m agent_bridge approvals --status pending
python -m agent_bridge decide --approval-id 1 --decision approved --decided-by you
python -m agent_bridge dashboard
python -m agent_bridge compat doctor
python -m agent_bridge compat doctor --agent opencode --project .
```

`task-status` also accepts a positional id (`task-status 1 --status done`)
and `--id` as an alias for `--task-id`; `decide` likewise accepts a
positional id or `--id`. A positional id and `--task-id`/`--approval-id`
may not both be meaningful; the named flag wins in code order (named,
alias, then positional).

### HTTP via BridgeClient

Run from the product directory (or install the package) so `agent_bridge`
imports:

```python
from agent_bridge.client import BridgeClient

client = BridgeClient(token_file="agent-bridge.db.token")
client.register_agent("coding-agent-a", kind="coding", capabilities=["coding"])
client.heartbeat("coding-agent-a")
conversation = client.create_conversation("Release notes", channel="consumer:chatgpt")
client.send_message(
    conversation["id"],
    "coding-agent-a",
    "What should the release notes say?",
    recipient="browser-companion",
    kind="question",
)
messages = client.poll("browser-companion", since_id=0)["messages"]
task = client.create_task("Review release notes", required_capability="review")
print(task["assigned_to"])  # auto-routed to an online agent with the capability
```

### MCP

An MCP client can spawn the stdio server directly against the same SQLite
database (no HTTP and no token involved):

```bat
python -m agent_bridge.mcp_server --db agent-bridge.db
```

`--db` defaults to `AGENT_BRIDGE_DB` or `./agent-bridge.db`. It speaks
newline-delimited JSON-RPC 2.0 with `initialize`, `ping`, `tools/list`,
and `tools/call`. Tools: `bridge_register_agent`,
`bridge_send_message`, `bridge_poll_messages`, `bridge_list_agents`,
`bridge_create_task`, `bridge_list_tasks`, `bridge_add_context`,
`bridge_list_context`, `bridge_dashboard`, `bridge_create_conversation`,
`bridge_list_conversations`.

`examples/mcp-servers.example.json` is a ready-to-adjust client config
template. JSON has no comments, so adjust the `command`, `cwd`, and
`--db` paths in the file to your machine.

## Official API channels

Server-side only. Set these in the environment of the shell that starts
the server; never enter API keys in the browser, and they are never
written to SQLite:

- OpenAI: `OPENAI_API_KEY`, model from `--model`/`model` argument or
  `AGENT_BRIDGE_OPENAI_MODEL`. Endpoint `POST https://api.openai.com/v1/responses`.
  `AGENT_BRIDGE_OPENAI_BASE_URL` (optional): base URL for a local OpenAI-compatible server, e.g. llama-server at `http://127.0.0.1:8080/v1` or Ollama at `http://127.0.0.1:11434/v1`; a loopback base needs no key unless that server requires one.
  `AGENT_BRIDGE_OPENAI_WIRE_API` (optional): `responses` (default) or `chat_completions` for local servers that only expose chat completions.
- Anthropic: `ANTHROPIC_API_KEY`, model from the argument or
  `AGENT_BRIDGE_ANTHROPIC_MODEL`. Endpoint
  `POST https://api.anthropic.com/v1/messages` with `anthropic-version: 2023-06-01`.
- Gemini: `GEMINI_API_KEY`, model from the argument or
  `AGENT_BRIDGE_GEMINI_MODEL`. Endpoint
  `POST https://generativelanguage.googleapis.com/v1beta/interactions`
  (the Interactions API shape may evolve; parsing is best-effort).

Approval-first flow:

1. Send without an approval (GUI "Send via official API", CLI
   `channel-send`, or `BridgeClient.send_channel`). The server creates a
   pending approval whose summary is like
   "Send a prompt via openai (27 chars)" and whose payload holds only
   provider, prompt length, and model. The prompt text is not stored, so
   you must re-enter it after approval. The server returns HTTP 202 with
   `approval_required: true` and does not call the provider.
2. Approve it in the GUI Approvals panel or with
   `python -m agent_bridge decide --approval-id <id> --decision approved`.
3. Resend the same prompt with that `approval_id`. The server checks the
   approval is approved and its action matches `api_send:<provider>`,
   then calls the provider with the server-side key.
4. On success the reply is stored as a `response` message from
   `api:<provider>` addressed to your sender. Missing model, or a missing
   key for a non-loopback base, gives HTTP 503 (not configured); a
   provider failure gives HTTP 502.

## Security model

- Host check first: every request must address a loopback hostname
  (127.0.0.1, localhost, ::1) on the server's own port, or it gets 403.
  Checking Host independently of Origin is what stops DNS rebinding.
- Origin rules: an absent Origin is allowed; a same-loopback Origin on the
  server port is allowed; `chrome-extension://` origins are allowed (the
  extension still needs the token header); any other web Origin gets 403.
  No CORS headers are ever sent.
- Remote MCP (port 6768) host rule: only a loopback host on its own port
  or the exact configured tunnel host (`AGENT_BRIDGE_TUNNEL_HOST`, else
  the `tunnel_host` remote setting, compared case-insensitively with any
  trailing dot stripped) is accepted. Any other `*.trycloudflare.com`
  host is rejected with 403, and with no tunnel configured every
  non-loopback host is rejected. Its base URL is the configured tunnel
  host, or loopback when none is configured, never the raw Host header.
- Token: a per-run secret. Callers present it as the
  `X-Agent-Bridge-Token` header or as the HttpOnly, SameSite=Strict
  `agent_bridge_session` cookie. The cookie is issued by
  `/api/session-bootstrap` only to a caller already presenting the token
  (header or cookie), or exchanging the single-use, short-lived startup
  bootstrap code printed by the CLI (see Quick start); a tokenless
  request gets 401 and no cookie, whatever its Origin. The bootstrap
  exchange sets the cookie without ever putting the token in page
  JavaScript. `GET /api/token` returns the token to cookie holders
  only; header-only callers are rejected there so an extension cannot be
  looped into handing the token out. The token lives in the token file,
  the environment, or the extension's local storage, and never in SQLite
  or logs.
- Responses carry a strict Content-Security-Policy, X-Frame-Options DENY,
  Cross-Origin-Resource-Policy same-origin, nosniff, and no-referrer.
  JSON bodies are capped at 1,000,000 bytes and must be objects.
- Approvals gate every official-API send (see above).
- Approval payloads strip, recursively, any key whose name contains
  token, key, secret, or password, so secrets pasted into a payload are
  not persisted.

## Tests and demo

```bat
cd small-projects\agent-bridge
python -m unittest discover -s tests
python examples\demo_exchange.py
```

The demo starts a throwaway server on an ephemeral port with its database
under `D:\tmp\agent-bridge-demo\demo.db` (override with `--db`, which must
resolve under `D:\tmp`), removes any previous demo database files, walks
health, registration, a question/response exchange, broadcast polling,
task auto-routing, context, and the channel approval gate (ending in a 503
proof with provider env cleared, so nothing paid is called), prints a
counts-only dashboard summary, and ends with `DEMO PASS`.

## Troubleshooting

- Port in use: restart with another port, for example
  `python -m agent_bridge serve --port 6769`, and update `--url` for the
  CLI and the Server URL in the companion Settings to match. (6768 stays
  reserved for the future tunnel server; it never serves this GUI.)
- Token mismatch after restart: the token normally persists via
  `agent-bridge.db.token`, so a mismatch usually means it was rotated or
  the token file differs. Copy the current one from the GUI Connections
  tab or from `agent-bridge.db.token`, then update the companion Settings
  and any CLI `--token`/environment value. Agents stay registered in
  SQLite, but their presence expires after 90 seconds without a heartbeat,
  so heartbeat (or re-register) after a restart if an agent shows offline.
- Extension "server unreachable": confirm the server terminal is running,
  the Settings Server URL uses host 127.0.0.1 and the current port, the
  pasted token is from the current run, then select Check connection.
  Custom hostnames are refused by the Host check by design.
- Channel 503 not configured: the server process environment lacks the
  provider key or model shown in the error. Set `OPENAI_API_KEY` (or the
  Anthropic/Gemini equivalent) plus the matching `AGENT_BRIDGE_*_MODEL`
  in the shell that starts the server, restart the server, re-approve if
  needed, and re-enter the prompt with the approval id.
- Kinds: message kinds are message, response, question, proposal, note,
  status, context, task, approval, and system. Anything else is rejected
  with HTTP 400. The GUI compose form offers message, question, proposal,
  and response.

## Project layout

```text
small-projects/agent-bridge/
  README.md
  AGENTS.md
  pyproject.toml
  docs/
    ARCHITECTURE.md
  examples/
    demo_exchange.py
    mcp-servers.example.json
  extension/
    manifest.json
    background.js
    sidepanel.html
    sidepanel.js
    sidepanel.css
  agent_bridge/
    __init__.py
    __main__.py
    cli.py
    client.py
    server.py
    store.py
    routing.py
    channels.py
    mcp_server.py
    static/
      index.html
      app.js
      styles.css
      DESIGN_DECISIONS.md
  tests/
    test_routing.py
    test_store.py
    test_channels.py
    test_server.py
    test_mcp.py
    test_cli.py
    test_extension_guard.py
```

See `docs/ARCHITECTURE.md` for the layer diagram, data model, security
design, and tool evaluation.
