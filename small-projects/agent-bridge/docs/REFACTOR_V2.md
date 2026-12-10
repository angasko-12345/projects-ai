# Refactor v2 (surgical cleanup)

Zero new features, zero intentional behavior changes. Every pre-existing
test passes unmodified (303 Python tests, 53 node tests, extension guard).
Public surface frozen: CLI commands, MCP tool names/schemas, HTTP
endpoints, extension storage keys, and DB schema are all compatible.

## Module map (before -> after, lines)

Python (`agent_bridge/`):

| Module | Before | After | Note |
|---|---|---|---|
| store.py | 2051 | 2052 | constants only; sole SQLite owner stays |
| server.py | 1537 | 1535 | constants only |
| compat.py | 1058 | 914 | JSONC/TOML text handling extracted |
| textparse.py | - | 104 | NEW pure leaf: parse_jsonc, _remove_codex_section, CompatError |
| auto_talk.py | 204 | 126 | prompt/transcript building extracted |
| transcript.py | - | 68 | NEW pure leaf: build_kickoff_prompt, format_transcript |
| constants.py | - | 18 | NEW pure leaf: ports, turn bounds, cooldown mirror |
| cli.py | 733 | 654 | constants |
| client.py | 576 | 518 | constants |
| remote_server.py | 930 | 852 | constants (line counts differ by counter) |
| tunnel.py | 373 | 340 | constants |
| launcher.py | 257 | 235 | AgentSession TypedDict |
| site_catalog.py | 488 | 480 | SiteEntry TypedDict |

Web GUI (`agent_bridge/static/`, classic scripts in dependency order):

| File | Before | After | Responsibility |
|---|---|---|---|
| app.js | 3821 | 2007 | core: state, api, tabs, health, loaders, tasks/approvals/relay, events |
| app-chats.js | - | 846 | conversations, thread, composer, auto controls, quick pair, roles |
| app-connections.js | - | 757 | agents, sites, compat batch, launch, remote/tunnel, token/pairing |
| index.html | 628 | 592 | script tags in order; 15 orphan ids removed |
| styles.css | 1607 | 1354 | 1 proven-dead rule removed |

Extension (`extension/`):

| File | Before | After | Note |
|---|---|---|---|
| background.js | 1462 | 497 | service-worker entry: listeners, alarms, identity state |
| background-relay.js | - | 872 | NEW via importScripts: persistence/restore, polling, inject, teach/test handlers |
| channels.js | - | 18 | NEW shared SITE_CHANNELS table (background + panel) |
| content.js | 884 | 826 | unchanged split deferred (see below) |
| sidepanel.js | 1017 | 942 | duplicate channel table removed |

## What moved where

- `compat.parse_jsonc`, `compat.CompatError`, the codex-section remover ->
  `textparse` (pure leaf, json/typing only). `compat` re-exports both names;
  objects are identical (`compat.parse_jsonc is textparse.parse_jsonc`).
- `auto_talk.build_kickoff_prompt` and transcript formatting ->
  `transcript` (pure leaf). `auto_talk` keeps the store fetch and imports
  the builder back; `auto_talk.build_kickoff_prompt` is the same object.
- Port/turn literals (6767, 6768, 5, 1, 50) now come from `constants.py`
  in server/cli/client/store/remote_server/tunnel. SQL migration text
  (`DEFAULT 5`) intentionally untouched.
- Site/channel table: one `channels.js` shared by the service worker
  (importScripts) and the side panel (script tag). HOST_CHANNELS is
  generated from it; entry order changed (aistudio before gemini), which
  is behavior-neutral (exact/suffix matching).

## Dead code removed (grep-proven, zero references repo-wide)

- `static/app.js`: `renderConnectionServiceNote` (1 mention: its definition).
- `static/styles.css`: `.kickoff-feedback` rule.
- `static/index.html`: 15 orphan ids (serverPill, tunnelPill,
  newConversationPanel, chatStage, relay-messages, approvalsHeading,
  agentsHeading, extension-setup, extensionSetupHeading,
  gemini-developer-mode, tasksHeading, project-context,
  projectContextHeading, pending-responses, pendingHeading).
- Python: `routing.DEFAULT_PRESENCE_TTL_SECONDS`,
  `server.Handler._cookie_authorized` (both definition-only).
- Kept deliberately: stale-port (8765) migration code in the extension,
  public client/store methods with zero internal callers (public API),
  framework callbacks (`do_OPTIONS`), dunder methods.

## Deferred (documented, not done)

- `extension/content.js` teach-mode split: the Python guard asserts the
  manifest content script list is exactly `["content.js"]`, and teach
  helpers are closure-private. Splitting needs a manifest+guard change;
  left whole per scope rules.
- `store.py` (2052 lines) and `server.py` (1535) were not split further:
  store is the single SQLite owner by design (AGENTS.md), and server's
  `_api` dispatch is one cohesive routing table. Constants and leaf
  extraction were the safe wins; deeper splits risk behavior drift for
  no user-visible gain.
- Browser e2e: this environment has no headed browser/profile access;
  verification is the 303-test suite (incl. live loopback HTTP, SSE,
  pairing, launcher, multiproc), 53 node tests with vm harnesses over the
  real scripts, syntax checks, and id audits.
