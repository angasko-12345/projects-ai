# Agent Bridge architecture

## Layers

```text
Chrome companion (extension/sidepanel.js) --+
GUI (agent_bridge/static/app.js)            +--> HTTP, loopback only
CLI (agent_bridge/cli.py)                   +    agent_bridge/server.py
BridgeClient consumers (client.py)           +    (presentation adapter)
                                               |
MCP clients -- stdio JSON-RPC --> agent_bridge/mcp_server.py
                                               |
                              server.py and mcp_server.py both call
                                               v
                              agent_bridge/store.py (sole SQLite owner)
                                               |
                                               v
                              SQLite file (agent-bridge.db, WAL)

agent_bridge/server.py -- official APIs only --> agent_bridge/channels.py
                                               |   (urllib, env keys)
                                               v
                              OpenAI / Anthropic / Gemini HTTPS APIs
```

The companion and GUI talk HTTP to the server. The CLI talks HTTP through
`BridgeClient`. The MCP shim bypasses HTTP and calls the store directly in
its own process against the same database file, which is why MCP needs no
token: possession of the database file on this machine is the capability.

## Components

| File | Responsibility |
| --- | --- |
| `agent_bridge/server.py` | ThreadingHTTPServer bound to loopback. Host check first, then Origin, then token auth. Routes, JSON body cap, security headers, static file confinement, channel approval gate. Owns no business logic; delegates to the store. |
| `agent_bridge/store.py` | Sole SQLite owner. One connection behind an RLock, additive migrations, all persistence for agents, projects, conversations, messages, tasks, approvals, and context. |
| `agent_bridge/routing.py` | Leaf module: presence TTL, message-kind validation, task-transition map, assignee choice. No sqlite3, socket, subprocess, or GUI imports; pure deterministic logic over plain dicts and values. |
| `agent_bridge/channels.py` | Official provider adapters (OpenAI, Anthropic, Gemini) over urllib. Env-only keys, injectable transport, defensive response parsing. No browser or cookie access anywhere. |
| `agent_bridge/client.py` | Small urllib HTTP client used by the CLI, tests, and the demo. |
| `agent_bridge/cli.py`, `agent_bridge/__main__.py` | argparse CLI. `serve` runs the server; every other subcommand is a thin BridgeClient call printing JSON. |
| `agent_bridge/mcp_server.py` | Minimal stdlib MCP stdio shim (JSON-RPC 2.0, newline-delimited). Pure `handle_message(obj, store)` core plus a stdin/stdout loop; logs to stderr only. |
| `agent_bridge/static/` | The GUI page (`index.html`, `app.js`, `styles.css`). |
| `extension/` | Chrome MV3 companion side panel. Manual copy/paste only. |

Two repo rules are enforced structurally:

- Sole SQLite owner: only `store.py` opens the database. The server, MCP
  shim, CLI HTTP commands, and tests all go through `BridgeStore`.
- Leaf modules stay pure: `routing.py` (and the validation helpers in
  `channels.py` parsing) hold deterministic rules with no SQLite,
  subprocess, socket, or GUI I/O, so they are unit-testable without a
  database or a network.

## Data model

Schema version 1, applied by additive `CREATE TABLE IF NOT EXISTS`
statements inside one `BEGIN IMMEDIATE` transaction (see Migrations).
`schema_migrations(version, description, applied_at)` records applied
versions.

| Table | Columns | Purpose |
| --- | --- | --- |
| `agents` | name (PK), kind, capabilities (JSON list), metadata (JSON object), last_seen_at, created_at | Registered agents. Register is an upsert that also heartbeats. |
| `projects` | id (PK), name (unique), root_path (nullable), created_at | Named homes for conversations, tasks, and context. Root paths are stored with `as_posix()`. |
| `conversations` | id (PK), project_id (FK, nullable), title, channel, status, created_by, created_at, updated_at | Threads. Channel is free text such as `shared`, `consumer:chatgpt`, or `api:openai`. |
| `messages` | id (PK), conversation_id (FK), sender, recipient (nullable), kind, body, reply_to (FK, nullable), status, created_at | One row per message. `updated_at` on the parent conversation is touched on insert. |
| `tasks` | id (PK), project_id (FK, nullable), conversation_id (FK, nullable), title, body, assigned_to (nullable), status, priority, required_capability (nullable), created_by, created_at, updated_at | Work items with a routing-relevant assignee and capability. |
| `approvals` | id (PK), action, summary, payload (JSON), status, requested_by, decided_by, created_at, decided_at | Approval gate records, e.g. `action = api_send:openai`. |
| `context_entries` | id (PK), project_id (FK), author, key, body, created_at | Project-scoped key/body notes. |

Indexes: `messages(conversation_id, id)`, `messages(recipient, status,
id)`, `tasks(status, assigned_to)`.

### Message kinds

Full list (`routing.MESSAGE_KINDS`): `message`, `response`, `question`,
`proposal`, `note`, `status`, `context`, `task`, `approval`, `system`.
Empty or missing kind defaults to `message`. The GUI compose form offers
`message`, `question`, `proposal`, and `response`.

### Task transitions

```text
open        -> in_progress, blocked, cancelled, done
in_progress -> blocked, done, cancelled, open
blocked     -> open, in_progress, cancelled
done        -> (terminal)
cancelled   -> (terminal)
```

Anything else raises ValueError in the store and HTTP 400 at the server.

### Presence

`last_seen_at` is refreshed by register and heartbeat. Online is computed
at read time, never stored: an agent is online when `last_seen_at` is
within 90 seconds of now (`presence_is_online`, TTL 90). `list_agents`
and the dashboard attach that computed `online` boolean.

### Poll semantics

`poll_messages(recipient, since_id, limit)` returns messages with
`id > since_id`, ordered by id ascending, where the recipient is this
agent, `*` (broadcast), or NULL (shared), and the sender is not this
agent. Directed mail for someone else is invisible; your own broadcasts
are excluded because you already have them. `since_id` is the cursor: pass
the last id you handled to get only newer mail. The GUI's Pending
responses panel and the extension both poll this way.

### Assignee routing

`choose_task_assignee(agents, required_capability, explicit)` is
deterministic over plain agent dicts:

1. An explicit assignee wins only if present, online, and (when a
   capability is required) declaring that capability.
2. Else the first online agent declaring the required capability, sorted
   by name.
3. Else the first online agent sorted by name.
4. Else None (the task is created unassigned).

Capabilities are free-form strings (for example `coding`, `review`,
`consumer:chatgpt`), stored as a JSON list. The store calls this leaf when
a task is created without an assignee.

### Migrations

Mirroring the repo patterns: versions are contiguous from 1; each version
runs in its own `BEGIN IMMEDIATE` transaction; DDL statements are separate
strings executed one by one, never `executescript` (which would commit
the pending transaction and defeat rollback). All DDL is additive
(`IF NOT EXISTS`), and inserts name columns explicitly. Backup-first rule:
when upgrading a real database file that already has data, back it up
before first open with the new code; v1 is additive only, so re-running it
never rewrites existing rows.

## Security design

- Loopback binding plus a Host check first: the Host header must be a
  loopback name on the server's own port, validated independently of any
  Origin header. This is the DNS-rebinding defense: an attacker's hostname
  pointed at 127.0.0.1 fails before auth, routing, or cookie issuance.
- Origin: absent is allowed (non-browser clients and same-origin
  navigation). Otherwise the Origin must be the same loopback origin on
  the server port, or start with `chrome-extension://`. Other web origins
  get 403. No CORS headers are ever sent; OPTIONS is refused.
- Token: per-run `secrets.token_urlsafe(32)`. Accepted as the
  `X-Agent-Bridge-Token` header or the HttpOnly, SameSite=Strict
  `agent_bridge_session` cookie. `GET /api/session-bootstrap` sets the
  cookie only for a caller already presenting the token (header or
  cookie); `POST /api/session-bootstrap` exchanges the single-use,
  short-lived startup bootstrap code (generated per server start,
  printed by the CLI, carried once in the opened GUI URL) for the cookie
  without exposing the token to page JavaScript. A tokenless request
  gets 401 and no cookie, whatever its Origin. `GET /api/token` returns
  the token to cookie holders only, so a header-only caller (for example
  the extension) cannot be looped into
  disclosing it. The token is written only to the token file the operator
  configures (default `<db>.token`, gitignored), never to SQLite and
  never to logs (the server logs minimally to stderr and never logs
  bodies or tokens).
- Static files resolve strictly inside `agent_bridge/static/` via
  `is_relative_to`, and traversal gets 404. The JSON body cap is
  1,000,000 bytes and bodies must be JSON objects.
- Security headers on every response: strict CSP (`default-src 'self'`,
  `object-src 'none'`, `frame-ancestors 'none'`, and similar),
  X-Frame-Options DENY, Cross-Origin-Resource-Policy same-origin,
  X-Content-Type-Options nosniff, Referrer-Policy no-referrer.
- Approvals: official-API sends require an approved approval whose action
  matches `api_send:<provider>`. The pending approval stores only the
  provider, prompt length, and model, never the prompt, so approval cannot
  leak prompt text into the database.
- Secret stripping: approval payloads recursively drop any key whose name
  contains token, key, secret, or password before storage.
- Provider keys exist only in the server process environment
  (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`) and are never
  accepted from, stored by, or sent to the browser.

### Explicit non-goals

- No consumer-chat automation by default: no scraping and no cookie or
  session access. The one exception is the Step 4 auto-DOM relay in
  ChatGPT/Claude/Gemini/AI Studio pages, which runs only when
  `AGENT_BRIDGE_BROWSER_AUTO_SEND=1` is set on the server, auto-relay is
  on for the conversation, and the user toggled auto-relay on for the
  tab; the content script refuses any inject without its `autoSend`
  flag. Otherwise the human pastes both ways.
- No computer-use or desktop control.
- No cloud, no remote access, no multi-user accounts. One operator, one
  machine, loopback only.

## Tool evaluation

Requirement: reach consumer chats and coding agents somehow. Options were
evaluated against the hard limits above (manual by default for consumer
chats, with Step 4 auto-relay only behind the
`AGENT_BRIDGE_BROWSER_AUTO_SEND` env gate plus conversation and per-tab
opt-ins, no cookie/session access, stdlib runtime, no paid services).

| Tool | Fit | Allowed use here | Risks | Verdict |
| --- | --- | --- | --- | --- |
| Browser Use | Agent framework that drives real browsers, often via a cloud browser with stealth settings; also offers a real-profile mode. | None in this product. | Cloud stealth defaults conflict with the manual-only, no-stealth stance; real-profile mode implies reading and driving a logged-in profile, which is exactly the cookie/session surface we forbid; adds a heavy dependency. | Rejected for MVP. |
| Chrome DevTools Protocol (CDP) | Low-level browser control channel. | Infrastructure only, with an isolated throwaway profile, if a future permitted-page automation need appears. | Full page control including cookies and DOM; easy to cross into scraping or auto-send; profile isolation mistakes leak a real profile. | Infrastructure-only, isolated profile, not used in MVP. |
| Playwright | Browser automation for tests and permitted pages you own. | Tests, and automation of pages you are permitted to automate. Never consumer chat pages. | Same DOM/cookie power as CDP if pointed at the wrong target; needs a browser download outside stdlib. | Test/permitted-pages only; not shipped in the product. |
| MCP | Standard tool protocol for agent clients. | Adopted: a deliberately minimal, dependency-free stdio shim (`mcp_server.py`) over the store. | A full SDK would add a runtime dependency; the shim covers only initialize, ping, tools/list, and tools/call. | Adopted as stdio shim. |
| Computer-use agents | Paid hosted/VM agents that operate a whole desktop. | None. | Paid, runs on a VM, hijacks the desktop, and contradicts loopback/local-only. | Out of scope. |

Official provider APIs were adopted instead for automation:
`channels.py` uses plain `urllib.request` against the OpenAI Responses
API, the Anthropic Messages API, and the Gemini Interactions API, with
server-side env keys and the approval gate above.

## Reusable components found in this repo

- `small-projects/r-agi/bridge/server.py`: the loopback server pattern
  mirrored here. Host check first, per-run token accepted by header or
  session cookie, ThreadingHTTPServer, a presentation-adapter handler over
  a core/store object, identical security-header posture, and static files
  confined under one root.
- `small-projects/r-agi/database/migrations.py`: contiguous migration
  versions, one `BEGIN IMMEDIATE` transaction per version, separate
  statements instead of `executescript`, and the backup-first rule stated
  before applying an upgrade to an existing file.
- `agentops/agentops/state/__init__.py`: the connection discipline copied
  into `store.py`: one connection with `check_same_thread=False` behind an
  RLock, WAL for files, a long busy_timeout, retry-open for concurrent
  first-open, additive-only schema growth, and explicit column names.
- `agentops` agents/capability vocabulary (agents.yaml and routing): the
  idea that agents declare plain capability strings and routing picks by
  declared capability. Here that shrinks to free-form capability strings
  on each agent row plus the deterministic leaf chooser.

### Deliberately not reused

- AgentOps `state` wholesale: it owns a different domain (workflows, runs,
  verification, failures) at schema v9. Importing it would couple this
  small product to AgentOps lifecycles and migrations for no benefit.
- ai-token-tracker's rekey migrations: that machinery rotates stored keys
  for a usage-tracking database. Agent Bridge stores no keys at all, and a
  single-user local database needs no rekey path.
- r-agi's token model as-is for extensions: r-agi hands the token to any
  authorized page fetch. The extension instead carries a pasted per-run
  token as a header, and `/api/token` is restricted to session-cookie
  holders, so a header-only caller cannot retrieve (or be tricked into
  fetching) a fresh token in a loop. `chrome-extension://` origins are
  accepted at the Origin check but still need the token, which r-agi's
  same-origin-only model does not cover.

## Known MVP limitations

- Polling, not push: agents, the GUI Pending responses panel, and the
  extension all poll with a `since_id` cursor. There are no websockets or
  server-sent events.
- The `GET /api/dashboard` endpoint exists and returns agents with
  presence, conversations with message and pending-task counts, pending
  approval count, tasks by status, and unread counts by recipient. The GUI
  renders its operational panels instead of dashboard stat cards, so the
  endpoint is currently an API surface, also exposed via the CLI
  `dashboard` command and the MCP `bridge_dashboard` tool.
- API adapter response parsing is best-effort: text is extracted from the
  common output shapes (OpenAI `output_text` or `output[].content[].text`,
  Anthropic `content[].text`, Gemini `output_text`/`output[]`), falling
  back to the raw decoded body, truncated. The Gemini Interactions shape
  may evolve without notice.
- No Playwright or Browser Use automation is included, per the evaluation
  above. Permitted-page or test automation would be a separate, opt-in
  lane.
- GUI and extension styling are drafts without design direction (dials
  1/1/1; see `agent_bridge/static/DESIGN_DECISIONS.md`). Layout and visual
  design are pending direction.
- Single-user loopback trust model: anyone who can read the token file or
  the database file on this machine is trusted. There are no accounts,
  roles, or remote access controls, by design.
