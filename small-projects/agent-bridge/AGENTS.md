# Agent Bridge product instructions

Local-first loopback bridge that lets installed agents and a browser
companion exchange messages, tasks, project context, and approvals through
one local SQLite database.

## Scope

- Runtime is Python 3.11 or newer, standard library only at runtime.
- The HTTP server binds loopback only (`127.0.0.1`, `localhost`, `::1`).
- Provider calls in `agent_bridge/channels.py` use official APIs only, with
  API keys read from the environment on the server side.

## Tests

Run from this product directory:

```bat
cd small-projects/agent-bridge
python -m unittest discover -s tests
```

## Hard rules

- No scraping consumer chats. No browser cookie or session access, ever.
  Channels talk only to official provider APIs.
- Loopback only. Do not bind a non-loopback host.
- Secrets are env-only. Never persist tokens, API keys, passwords, or
  private keys in SQLite. Approval payloads strip secret-looking keys.
- SQLite migrations are additive only (`IF NOT EXISTS`, explicit column
  names). Never rewrite an existing table or use positional inserts.
- Deterministic logic lives in leaf modules (`routing.py`) with no
  SQLite, subprocess, socket, or GUI I/O.
- Paths crossing a UI or persistence boundary use `as_posix()`.
- Keep the bridge token in the token file or environment only; it is
  never written to the database. It persists across restarts when a token
  file is configured, and `POST /api/token/rotate` replaces it.

## ADHD reply rules

Applies to agent replies in this product's sessions.

1. Lead with the next action.
2. Number multi-step tasks.
3. End with one concrete next step.
4. Suppress tangents.
5. Restate state every turn.
6. Give specific time estimates in minutes.
7. Make wins visible.
8. Report errors matter-of-factly, without drama.
9. Cap lists at 5 items.
10. No preamble, no recap, no closers.

## Layout

- `agent_bridge/store.py` is the sole SQLite owner.
- `agent_bridge/server.py` is a presentation adapter over the store.
- `agent_bridge/mcp_server.py` is a minimal stdlib MCP stdio shim.
- `agent_bridge/static/` holds the static web client.
