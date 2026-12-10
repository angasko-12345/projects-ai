# Audit v2

Adversarial hardening pass (2026-12-10). Eight finder lanes (concurrency,
processes/security, OAuth/session, protocol fuzz, relay-logic fuzz, runtime
probes, migrations/edges, extension/GUI) produced proven findings; every
Critical/High/Medium below is fixed with a regression test in this PR. No
structural refactoring was done. Severity counts: Critical 2, High 6,
Medium 14 (backend 26 items F1-F26, frontend E1-E14 + G1-G8 series).

## Headline findings

1. **Critical (multi-process turn race):** `_consume_auto_turn_locked` was a
   non-atomic SELECT-then-UPDATE across BridgeStore instances; 4 processes
   delivered 28-30 messages against max_turns=10 (approval-gate bypass).
   Fixed with BEGIN IMMEDIATE + conditional UPDATE. Regression:
   `tests/test_audit_multiproc.py`.
2. **Critical (session bootstrap):** unauthenticated `/api/session-bootstrap`
   dispensed the raw bridge token to any no-Origin local caller and any
   extension origin; rotation did not revoke it. Now requires a browser
   Origin or existing credentials. Regression in `tests/test_audit_fixes.py`.
3. **High (double-decide races):** relay/approval decisions passed a
   check-then-update race (50/50 trials double-success). Conditional UPDATEs
   with rowcount checks.
4. **High (direct-mode budget bypass):** judge/explicit sends delivered
   forever once the budget flipped auto off under relay_mode=direct.
   Spent budget now pends until Continue regardless of relay mode.
5. **High (process-tree orphans):** tunnel/launcher stop only killed the
   direct child on Windows; grandchildren survived and held pipes open.
   `taskkill /T /F` tree termination with fallback.
6. **High (frontend restore/injection races):** pre-load persistence could
   wipe relay state after a worker wake; duplicate content-script injection
   stacked observers; GUI loaders rendered stale responses out of order.
   All fixed in the E/G series below.

## Backend fixes

Scope: `extension/`, `agent_bridge/static/app.js`, plus regression tests in
`extension/node_tests/audit.test.mjs` and `tests/test_extension_node.py`.
No commit was made by this lane.

1. Server URL validation (`extension/sidepanel.js`, `extension/background.js`).
   The panel accepted any scheme starting with `http`, so `httpfoo://...` and
   `httpx://...` passed, credential-bearing URLs passed, and plain `http://`
   to a remote host would have carried the bridge token in clear text. Both
   files now share the same `normalizeServerUrl` rules: exact `http:` or
   `https:`, no username or password, `http:` only for loopback hosts
   (127.0.0.1, localhost, ::1), normalized to `protocol//host`. The
   background worker revalidates the stored URL on every settings read
   (keeping the legacy port 8765 migration) instead of trusting storage.
2. Token-bearing fetches no longer follow redirects
   (`extension/background.js` `apiRequest`, `extension/sidepanel.js` `api`
   and the pairing redeem call). Fetch now uses `redirect: "error"` so the
   custom `X-Agent-Bridge-Token` header cannot be carried to a redirect
   target. Server endpoints in this product do not redirect API calls.
3. The server token is no longer handed to content scripts. The content
   script never called the server directly (all calls go through the
   background `relay-api` proxy) and never read the stored token, so
   `handleGetConfig` no longer returns it and `extension/content.js` no
   longer stores `response.token`.
4. Sender identity in the background worker (`extension/background.js`).
   `relay-get-config` and `teach-done` trusted a caller-supplied
   `hostname` over the sender tab URL, and `teach-done` would save
   selectors under any claimed host key. Both now derive the site from
   `sender.tab.url`; `teach-done` requires a supported site. All
   `panel-*` message types now require the sender to be the extension
   panel page itself (`sender.id` is this extension and there is no
   `sender.tab`), so a content script or other sender cannot drive
   kill-all, set-auto, set-label, or set-conversation for arbitrary tabs.
5. `relay-api` proxy narrowed to its one real call
   (`extension/background.js`). It previously allowed any `/api/...` path
   with GET or POST, including token rotation and pairing endpoints, and
   its `..` check missed encoded dot segments (`%2e%2e` collapses under
   URL normalization). It now accepts only
   `POST /api/conversations/<id>/messages` from a supported chat tab and
   rejects encoded slash, backslash, dot-segment, query, and fragment
   forms in the id segment.
6. Selector load retry (`extension/background.js` `loadSelectors`). A
   transient fetch failure cached `{}` forever because the empty fallback
   was truthy, so no retry ever happened in that worker run. The fallback
   is no longer cached; the next call retries the fetch.
7. Tunnel host and MCP URL validation in the GUI
   (`agent_bridge/static/app.js`). The tunnel host field was saved with
   only a trim, and `tunnelMcpUrl` returned any server-supplied URL string
   verbatim (or built `https://<host>/mcp` from an unvalidated host, where
   `@`, `/`, or a scheme could redirect the copied URL). The GUI now
   validates hosts with the same bare `hostname[:port]` rule the server
   enforces, rejects invalid hosts before saving, accepts only plain
   `https:` URLs with no credentials, query, or fragment and path `/mcp`,
   and falls back to a validated host build. The header pill and copy
   button use the same helper instead of their own string concatenation.
8. Live events reconnect (`agent_bridge/static/app.js`
   `connectLiveEvents`). The SSE `error` handler closed the EventSource,
   which permanently killed live updates after any transient drop
   (EventSource reconnects natively). The close-on-error handler is
   removed; the periodic refresh already covers the gap.

Tests: `extension/node_tests/audit.test.mjs` (18 tests) loads the real
sidepanel, background, and GUI scripts in a `vm` sandbox with stubbed
chrome/DOM/fetch objects and covers the pure logic above.
`tests/test_extension_node.py` runs those node tests through the Python
suite when node is on PATH (skipped otherwise). Run with:

    node --test "extension/node_tests/*.test.mjs"
    python -m unittest tests.test_extension_node tests.test_extension_guard

## Backend fixes

Scope: `agent_bridge/` (excluding `static/`), `tests/test_audit_fixes.py`,
`tests/test_audit_multiproc.py`, plus three intentional updates to existing
tests. Line numbers below are post-fix. No commit was made by this lane.

1. F1 CRITICAL turn race (`store.py:1357`). `_consume_auto_turn_locked` now
   wraps re-read, decision, and update in `BEGIN IMMEDIATE`/`COMMIT` (with
   rollback on error) and updates conditionally
   (`auto_turns_used < cap`, `rowcount` 0 means pend), so separate processes
   sharing one file cannot both spend the last turn. Regression:
   `tests/test_audit_multiproc.py` (4 subprocesses x 15 targeted sends,
   max 10, exactly 10 delivered and 50 pending).
2. F2 HIGH routing gate bypass (`store.py:1357`, `store.py:244`). A spent
   budget pends even after `auto_relay` flips off; only a never-enabled
   conversation (used below cap, auto off) reaches the relay gate, so
   direct mode no longer delivers unlimited messages past the cap.
3. F5 legacy zero cap (`store.py:244`). `_effective_max` treats
   `max_turns <= 0` as 5 and is used in consume, `_conversation_dict`,
   `_auto_state`, and `conversation_auto_budget`, removing the `or 5`
   divergence.
4. F3 MEDIUM judge bypass (`store.py:1131` sender resolution, `store.py`
   `add_message`). Sender resolution also matches `display_label`
   (case-sensitive). When a target is stored, the caller recipient string
   is overwritten with the target agent name. In judge mode, an explicit
   recipient naming a member is resolved (name, participant_id, or
   display label) and treated as the target through the consume path.
5. F4 MEDIUM deleted conversations (`store.py:1444`, `store.py:1753`).
   `add_message` raises `ValueError("conversation is deleted")`; poll
   excludes messages in deleted conversations via `NOT EXISTS`, while
   `list_messages` keeps history readable. `decide_relay` is unchanged.
6. F6 MEDIUM auto_talk bypass (`store.py` judge branch, `auto_talk.py`).
   Judge-mode plain messages from non-member senders (provider replies)
   now consume like judge messages and pend at the cap instead of
   broadcasting free. Blank provider text is a failure (status post plus
   pause). `_scheduled_ids` entries are evicted in a `finally` after
   completion. A missing `conversation_id` logs and returns, and
   `_post_failure` logs and pauses independently of the status post.
7. F7 MEDIUM migrations (`store.py:325`, `store.py:379`, `store.py:401`,
   `remote_store.py`). ALTER statements skip columns that already exist
   (`_add_column_if_missing` via `PRAGMA table_info`). Open retries only
   locked/busy errors; other database errors raise `sqlite3.DatabaseError`
   naming the path with backup advice (same wrap in `remote_store.py`).
   Post-migration sanity verifies the v7 columns listed in the audit and
   that the applied version is not newer than `SCHEMA_VERSION`.
8. F8 MEDIUM limits (`store.py:253`). `_clamp_limit` maps 0 or negative
   to the documented default 100 and caps values above 1000 at 1000; it is
   applied in `list_messages` and `poll_messages`.
9. F9 MEDIUM FK 500 (`server.py:533`, `store.py` `create_task`). The
   server maps `sqlite3.IntegrityError` to a safe 400 and logs the
   exception server side. `create_task` pre-checks project and
   conversation ids and raises `KeyError` (a clean 404) when missing.
10. F10 LOW-MEDIUM validation (`server.py:246`, `store.py` `_redact`).
    `_opt_int` rejects bool and non-integral floats (2.0 still passes);
    task priority goes through it; a non-string message body is a 400.
    `_redact` is depth capped at 32 with `"[truncated]"` beyond that, and
    `create_approval` maps `RecursionError` to `ValueError`.
11. F11 HIGH session bootstrap (`server.py:496`, `server.py:761`,
    `client.py`). `/api/session-bootstrap` without an Origin header
    returns 403 unless the caller is already authenticated; browser
    same-origin and chrome-extension origins keep minting the cookie.
    Header, cookie, env, and explicit token inputs are stripped at every
    comparison point in server and client.
12. F12 MEDIUM rotation revocation (`server.py:114`, `server.py:574`,
    `remote_store.py` `revoke_all`, `cli.py` wiring). Rotation clears
    pairing codes, best-effort deletes all remote access tokens and auth
    codes, and reports `"persisted": false` (with a warning log) when the
    token source is env or explicit. The server tracks `token_source`
    and never writes the token file for env or explicit sources.
13. F13 LOW pairing (`server.py` redeem). Redeem strips the supplied
    code; clearing codes on rotate is covered by F12.
14. F14 LOW remote hardening (`remote_server.py:285`, `remote_server.py:381`,
    `remote_server.py:391`, `remote_server.py:743`). Redirect URIs reject
    backslashes and userinfo. The authorize POST decision path validates
    `response_type=code` and S256 PKCE before minting (invalid_request
    redirect, or the existing 400 when the client or redirect is unknown).
    Body read errors in `/token` and `/authorize` POST return 400
    invalid_request. Registration is limited to 20 per minute and
    authorize token failures to 10 per minute (429). `Referrer-Policy:
    no-referrer` was already present and is kept. Log lines strip query
    strings. JSON-RPC ids that are lists or dicts are answered with a
    null id.
15. F15 LOW SSE linger (`server.py:114`, `server.py:720`). The SSE queue
    timeout is 5s, each wake checks `_shutdown_event`, and `server_close`
    sets the event. Broken pipe handling already unsubscribed and
    returned; it is retained.
16. F16 MEDIUM tilde paths (`store.py` constructor, `remote_store.py`
    constructor, `cli.py` `_serve_db_default`). Database paths are
    expanded with `Path(...).expanduser()` before use.
17. F17 MEDIUM emoji CLI crash (`cli.py:696`, `mcp_server.py` main).
    Both mains reconfigure stdio to UTF-8 with `errors="replace"` before
    printing; JSON dumps are unchanged.
18. F18 MEDIUM launch wrong service (`cli.py:400`, `cli.py:142`).
    `_launch` parses the health JSON and requires `ok` to be true and
    `service == "agent-bridge"`, otherwise it reports the occupied wrong
    service and returns 1. Every subparser is created through
    `_subparser` with `allow_abbrev=False`.
19. F19 LOW token file UTF-8 (`server.py` `_read_token_file`,
    `client.py`). Invalid UTF-8 in the server token file is treated as
    absent with a warning; the client raises a clear `BridgeError`.
20. F20 LOW silent lows (`auto_talk.py` `_post_failure`,
    `server.py` pairing arm, `store.py` `_parse_json`, `cli.py` port
    defaults, `launcher.py` `stop_session`). Failures now log instead of
    passing silently. Pairing arm only swallows an empty body and returns
    400 otherwise. JSON parse fallbacks warn. Invalid env ports warn once
    and fall back. `stop_session` reports `"stopped"` only when the
    process is confirmed dead, otherwise `"stop_failed"`.
21. F21 LOW read caps (`channels.py` default transport). Provider
    responses are read with a 2,000,000 byte cap and oversized responses
    become a `ChannelError`.
22. F22 LOW process tree kill (`launcher.py` `_terminate_tree`,
    `tunnel.py` `_terminate`). On Windows a real `Popen` is ended with
    `taskkill /PID <pid> /T /F` (bounded timeout 10) before falling back
    to terminate/kill; spawn session semantics are unchanged. Tunnel
    pipes are closed after termination to unblock readers. The launcher
    registry evicts the oldest stopped sessions beyond 100 entries.
23. F23 LOW mention boundary (`routing.py` `mention_target`). The
    pattern now requires start or a non-word, non-`@` character before
    `@` (`(?<![\w@])@`), keeping the Claude versus Claude 2 behavior.
24. F24 LOW prefix label sanitization (`store.py:264`). Display labels
    are stripped of `[` and `]` and newlines at registration, and the
    same sanitizer is applied when building the `[label]:` prefix.
25. F25 LOW HEAD (`server.py:459`, `remote_server.py:345`). The main
    server answers HEAD only for `/api/health` (headers, no body) and
    405 JSON elsewhere. The remote server answers HEAD for the two
    well-known routes and 405 elsewhere.
26. F26 LOW poll identity (`store.py:1753`). Poll sender exclusion now
    covers every identity spelling of the poller (agent name and
    participant_id), so a tab sender stored under its participant_id is
    not returned to a poller using the agent name, and vice versa.

Existing tests changed for intentional behavior:

- `tests/test_server.py`: bootstrap calls now send a loopback Origin
  (F11: no-Origin callers are refused by design).
- `tests/test_launch_pairing_events.py`: `_cookie_header` sends a
  loopback Origin for the same F11 reason.
- `tests/test_web_to_web.py`: a targeted message now stores the target
  agent name as recipient instead of the caller string (F3).
- No existing test asserted a token file write for env/explicit tokens
  or weird display labels, so none needed changing for F12 or F24.

Verification for this lane: `tests/test_audit_fixes.py` plus
`tests/test_audit_multiproc.py` (43 tests), the full unittest suite, and
`ruff check agent_bridge tests` (clean). The remaining full-run
failures are the parallel extension lane's guard and node tests
(manifest and extension script changes) and are outside this backend
scope.

## Frontend fixes (audit E/G series)

Scope: `extension/`, `agent_bridge/static/`, `extension/node_tests/`,
`tests/test_extension_node.py`. Round 1 fixes above are kept. Node
tests now total 53 and all pass; per-finding status below.

Extension (`extension/background.js`, `extension/content.js`,
`extension/sidepanel.js`, `extension/manifest.json`):

- E1 done. `persistRelayStates` returns without writing while
  `relayStatesLoaded` is false and sets `relayPersistQueued`; the flag
  clears on the first real write, which restore performs at completion
  (also flushed from the restore catch path).
- E2 done. Restore rechecks tombstone, persisted-entry identity, and
  `autoOn` (`restoreAborted`) plus current tab site
  (`restoreTabMoved`) after the tab fetch, after identity ensure,
  after each ping, and after registration; an aborted restore clears
  `autoOn` and drops the persisted entry instead of pushing state.
- E3 done. Identity mirrors to `storage.local`
  (`tabKeysLocal`/`tabLabelsLocal`/`tabLabelSourcesLocal`) alongside
  the session copy; load order is session, then local fills missing
  keys, then allocation in `ensureTabIdentity`. Labels carry
  `labelSource` (`default` generated, `user` set via panel-set-label,
  inferred for legacy entries); `registerTab` adopts the server
  `display_label`/`label`/`name` only when the local source is
  `default`.
- E4 done. `content.js` returns early when
  `globalThis.__agentBridgeContentLoaded` is already set. Background
  injects only through `ensureContentScript`: ping, inject only on
  explicit `noReceiver`, then re-ping. Test-tab, teach-start,
  panel-get-state, and panel-set-auto use it; a timeout no longer
  injects into a possibly healthy tab.
- E5 done. Tab URL change clears `conversationId`, identity
  (key/label/source, in memory and persisted), and the persisted
  relay entry (tombstone), then `pushState` with `autoOn` false.
- E7 done. Content `sendRuntime` resolves null after 10s instead of
  hanging forever. The selector reply path applies
  `cleanReplySlice` before hashing and posting, and the baseline hash
  is primed from the cleaned text so hashes stay comparable.
- E8 done. Background `apiRequest` aborts after 15s
  (`API_TIMEOUT_MS`). `pollTab` failures (non-OK poll response or a
  thrown poll cycle) strike `pollFailures`; five in a row call
  `markStopped`, and a successful poll resets the count.
  `panel-set-auto` now blocks enabling when `registerTab` is not OK
  (and when the tab still does not answer after the E4 ping/inject),
  returning an error state instead of setting auto.
- E9 done. Restore ping failure injects once (explicit noReceiver
  only, per E4), re-pings, and otherwise `markStopped` with the
  lost-connection reason instead of silently continuing.
- E10 done. Teach gets a 60s timeout (`TEACH_TIMEOUT_MS`) that runs
  the normal cancel path; a MutationObserver on the host element
  cleans up teach when the banner is disconnected by the page;
  sidepanel `pagehide` sends `panel-teach-cancel` while teach is
  active, background forwards `teach-stop`, and the content script
  cleans up without echoing `teach-cancelled`.
- E11 done. The content MutationObserver is created lazily and
  observes only while relay is on (`setPageObserverActive` in
  enable/stop/disable); page load no longer observes at all.
- E12 done. Manifest host permissions and content-script matches add
  `https://*.perplexity.ai/*` and `https://*.huggingface.co/*`.
  The guard test expectations were updated by the backend lane.
- E13 done. Sidepanel pairing redeem has a `pairingInFlight` flag;
  concurrent invocations (button or Enter key) return immediately.
  The pairing code field is cleared on successful redeem (existing
  behavior, now covered by a test).
- E14 done. Sidepanel refresh carries a per-tabId generation counter
  plus a tabId check after each await, so a stale refresh cannot
  overwrite controls for the newly active tab. `pairWithOpenTab` has
  a `pairBusy` single-flight flag in addition to disabling its
  button.

GUI (`agent_bridge/static/app.js`):

- G1 done. Loaders carry sequence counters (`nextLoaderSeq` /
  `loaderIsCurrent` for conversations, thread, tasks, agents, sites,
  projects, approvals, relay pending/settings, remote settings,
  tunnel status, context, token, and the badge loader); stale
  results and stale errors are discarded. Direct renders from saves
  (remote settings, tunnel status) bump the counter to invalidate
  in-flight loads. `loadTabData` is single-flight: concurrent calls
  set a dirty flag and the in-flight run reruns once with the current
  tab.
- G2 done. Live events keep one source (`liveEventSource` guard);
  on error the source is closed and a reconnect is scheduled with
  backoff (1s doubling to a 30s cap, reset on any message).
- G3 done. GUI `api()` aborts after 20s by default (`timeoutMs`
  option); tunnel start passes 90s. Sidepanel `api()` and the
  pairing redeem fetch go through `fetchWithTimeout` at 20s.
- G4 done. Loader error paths keep the existing DOM: thread load no
  longer clears messages on error, relay pending no longer clears
  the list or hides the empty note, context list is cleared only
  after a successful fetch, and the sidepanel conversation select is
  rebuilt only after a successful load.
- G5 done. `rebuildSelect` returns immediately while the select is
  the focused element. Composer drafts are saved per conversation
  on switch (`saveComposerDraft`/`restoreComposerDraft` in
  `selectConversation`) and cleared on send.
- G6 done. The pairing code field clears itself 120s after it is
  shown (only if unchanged). Revealing the token (show checkbox,
  token load, rotate) arms a 30s remask timer that unchecks and
  re-masks; hiding manually clears the timer. `loadToken` keeps the
  previous field value on error or a tokenless reply.
- G7 done. Busy guards with submit-button disabling for
  newConversation, registerAgent, createTask, addContext (restores
  the project-based disabled state), and apiSend. Task status
  buttons disable the whole row while saving and re-enable all on
  failure.
- G8 done. Identity save failures set `state.identitySaveFailed`;
  `checkHealth` appends the warning to its service line in both
  success and failure branches so periodic health checks no longer
  overwrite it silently. A later successful save clears the flag.

Tests: `extension/node_tests/audit.test.mjs` (53 tests) covers each
pin above at unit level (background restore/identity/poll/panel
flows, content guard/teach lifecycle, sidepanel pairing/refresh,
GUI loaders/drafts/timers/task row). Run with:

    node --test "extension/node_tests/*.test.mjs"
    python -m unittest tests.test_extension_guard tests.test_extension_node

Deferred: none in this scope. The `node --test <directory>` form
still misbehaves on Windows with node 24 (treats the directory as a
module); the glob form above and the Python wrapper (explicit file
list) are the supported invocations.
