# Refactor v3 (surgical cleanup)

Zero new features, zero intentional behavior changes. All 402 Python
tests and 112 node tests pass with NO assertion changes (test files
untouched except harness load-path mechanics in the JS lane). Security
and concurrency invariants from the audit PRs (#167, #175) are preserved
verbatim: atomic conditional updates, consensus marker reads, fork
approval copying, git env/driver neutralization, tunnel generation
guard, FTS self-heal, sender pinning, single-injection guard.

## Module map (before -> after, lines)

Python (`agent_bridge/`):

| Module | Before | After | Note |
|---|---|---|---|
| store.py | 3147 | (package, 3460 total) | split by mixin: _base/_helpers/agents/conversations/messages/tasks/approvals/memory; `agent_bridge.store.BridgeStore` + all module symbols re-exported identically |
| server.py | 1705 | 1535 | SSE + pairing + event mapping -> http_events.py (296); static serving -> http_static.py (62); Handler delegates |
| compat.py | 970 | 914 | subprocess sites deduped onto procutil.run_bounded (53) |
| procutil.py | - | 53 | NEW bounded subprocess helper (compat only) |
| constants.py | 18 | 31 | + busy timeout, patch cap, token TTL, body cap, git diff cap |
| routing.py / transcript.py / textparse.py | - | - | purity verified: zero I/O imports |

GUI (`agent_bridge/static/`):

| File | Before | After |
|---|---|---|
| components/connections.js | 1407 | 717 (+ compat-batch.js 290, remote-settings.js 607) |
| components/chat-stage.js | 1293 | 857 (+ messages.js 581) |
| components/sidebar.js | 936 | ~900 (dead helper removed) |
| app.js | 688 | ~620 (dead helper removed) |

Extension (`extension/`):

| File | Before | After |
|---|---|---|
| background-relay.js | 1158 | 872 (+ background-teach.js 90, importScripts order preserved) |
| background.js | 571 | ~550 (entry only) |
| content.js | 955 | unchanged (split deferred: manifest guard asserts js == ["content.js"]; teach helpers closure-private) |

## Dead code removed (grep-proven, zero references repo-wide)

- Python: none available (ruff F401/F811/F841 clean; private scan found
  no unused functions/constants). `BridgeStore.get_project` kept: public
  API with zero internal callers.
- JS: `findAgents` (sidebar.js), `requiredValue` (app.js + export entry),
  `id="quickStartPresets"` attribute (index.html), unused imports/helpers
  created by the splits.
- Kept deliberately: 8765 migration code, `.dot-red` (built dynamically
  by setDot), design-system primitives with zero current markup use
  (.btn-*, .kbd, .toast - documented forward names), ABComponents exports.

## Deferred (documented)

- content.js teach split (manifest guard + closure-private helpers).
- store.py -> package is the ceiling: BridgeStore stays one class
  composed of mixins because store.py is the sole SQLite owner by design.
- remote_server SECURITY_HEADERS not deduped (genuinely differs).
- gitctx left untouched (audit-hardened; only its default cap now
  mirrors constants.GIT_DIFF_DEFAULT_MAX_CHARS by value).

## Verification

- `python tasks.py test agent-bridge`: 402 OK (identical assertions).
- `ruff check agent_bridge tests`: clean.
- `node --test` (112 tests incl. harness over real module graph): pass.
- `node --check` on all 24 JS/MJS files: pass.
- Hex audit: zero raw hex outside tokens.css (static + extension).
- Live bridge restart smoke: GUI + all split scripts serve 200.
