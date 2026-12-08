# Web/assistant bridge adapters

`web_bridge.WebBridgeAdapter` presents one channel of the local
agent-bridge relay (`small-projects/agent-bridge`, loopback HTTP on
port 6767) as an AgentOps `WorkerAdapter`, so it takes the same slot
strip pill and the same Handoff flow as a local CLI worker.

## Turning it on

Set `AGENTOPS_WEB_BRIDGE=1` in the environment of the AgentOps GUI
process. A `bridge` slot appears in the sidebar strip (Ready /
Cooldown / Error, from the adapter's own health check). Optional
overrides:

- `AGENTOPS_WEB_BRIDGE_CHANNEL` — bridge channel, default
  `consumer:chatgpt`. Use `api:openai`, `api:anthropic`, or
  `api:gemini` for official-API channels.
- `AGENT_BRIDGE_URL` — bridge base URL, default
  `http://127.0.0.1:6767`. Non-loopback URLs are refused.
- `AGENT_BRIDGE_TOKEN` / `AGENT_BRIDGE_TOKEN_FILE` — bridge token,
  or a `./agent-bridge.db.token` file in the working directory.
  Never put the token in AgentOps config or state.

Start the bridge first (`python -m agent_bridge serve` in
`small-projects/agent-bridge`); the slot reads Error until it answers.

## Behavior by channel kind

- `consumer:*` (ChatGPT/Claude/Gemini/AI Studio web chats): the turn
  is posted to a bridge conversation for the user to copy/paste
  manually. AgentOps never scrapes a chat page and never auto-sends
  into one, matching the bridge's own hard limit.
- `api:*` (official provider APIs): the turn goes through the
  bridge's approval gate. AgentOps never auto-approves: a pending
  approval is reported back, the user approves it in the bridge GUI,
  and the turn is retried.

## Failure mapping

Every bridge-side failure is a status, never an exception in the GUI:

- `rate_limited` -> Cooldown pill (with the stated reset delay when
  the provider printed one).
- `auth_expired` -> Error pill: the bridge token was rejected.
- `selector_broken` -> Error pill: bridge unreachable, conversation
  or channel missing, or the provider call failed.
- `approval_required` -> Error pill naming the pending approval id.

## Dropping in local bridge code later

The adapter talks HTTP (stdlib `urllib`) to the bridge's public
loopback API (`/api/health`, `/api/agents`, `/api/conversations`,
`/api/channels/.../send`), so no bridge code needs to be vendored
into AgentOps. If a future bridge change moves the API, re-point
`WebBridgeAdapter._send_consumer` / `_send_api` at the new endpoints
and keep the `WorkerAdapter` surface (`send_turn`, `get_status`,
`cancel`) unchanged; the transport callable is the seam for tests.
