# Agent Bridge: plan (updated order)

State: MVP shipped and verified (server, SQLite, GUI, manual extension, MCP stdio, API channels, approvals, 72 tests green, browser click-through green).

Next action now: Step 1. Steps run in this exact order. A step is done only when its gate passes.

## Branch run 2026-12-08: OpenCode load fix (feat/agent-bridge-sessions)

1. Done in code: MCP shim answers `prompts/list`, `resources/list`, `logging/setLevel` with empty results instead of `-32601`; OpenCode snippet now uses the V2 `mcp.servers.<name>` shape; OpenCode verification falls back to a handshake probe when `mcp list` omits local servers. Suite: 110 tests OK in the worktree.
2. Upstream blocker confirmed by control test: a trivial MCP server (fixed initialize/tools/prompts/resources handlers) placed in the identical V2 config shape was also invisible to a real OpenCode 2.4.5 `run` session (agent searched its Code Mode catalog, found nothing, replied NO-TOOLS). Pre-existing local entries (`blender`, Playwright MCP) are likewise absent from `opencode mcp list` on this machine. Conclusion: OpenCode 2.4.5 non-interactive sessions on this machine do not load local MCP servers from the user config, independent of our server. Per the stop rule, the port move (6767) and multi-session chat were not implemented in this run.
3. Live config state: `opencode.jsonc` holds the builder-written V2 entry pointing at this worktree's product copy and database. After this branch merges, re-run `compat apply` from the main tree to repoint it at the main product path and database. `codemode: false` was also tested on the live entry at user request: OpenCode 2.4.5 still drops the entry from its resolved config, so the builder keeps the plain V2 shape plus handshake verification.
4. Ports: local bridge default is now 6767 everywhere (server, CLI, client, extension manifest and defaults, docs, tests). The reserved Remote MCP tunnel port is 6768 in docs, never combined with the GUI port.
5. Multi-session relay: participants (`participant_id`, label, role, cwd, branch), targeted `to_participant` sends, `pending_approval` gating by default for targeted sends, Waiting-tab Approve / Approve-with-edits / Reject plus guidance injection, and `bridge_wait_for_message` capped at 30 seconds per call. Browser-verified end to end: pending badge 1, edit plus guidance approved, receiving poll got both messages, badge back to 0.

## Step 1: ADHD reply rules + 4-tab GUI + persistent token (NOW)

1. Reply rules from ayghri/i-have-adhd, written into product `AGENTS.md` and used in all replies: lead with the next action; number multi-step tasks; end with one concrete next step; suppress tangents; restate state every turn; specific time estimates in minutes; make wins visible; matter-of-fact errors; lists capped at 5 items; no preamble, no recap, no closers.
2. GUI rebuilt from one scrolling page into 4 top tabs:
   - Tab 1 Chats (default): chat list, thread, reply box only.
   - Tab 2 Waiting on You: badge count equals pending approvals now, plus paused auto-loops when Step 4 exists. Approvals UI lives here.
   - Tab 3 Connections: registered coding agents, token panel, Chrome extension setup, Gemini Developer Mode status (Step 3), official API send form.
   - Tab 4 Tasks & Notes: tasks, project context, pending-response check.
3. Token persists across server restarts: explicit token, then `AGENT_BRIDGE_TOKEN` env, then existing token file reused, else generate and save. New cookie-authed `POST /api/token/rotate` swaps the token, rewrites the file, resets the session cookie. GUI rotate button lives in Tab 3.

Gate: suite green including token-reuse and rotate tests; browser click-through of all 4 tabs with no console errors; badge count matches pending approvals.

## Step 2: Coding agents first

1. Windows multi-process SQLite check: 4 concurrent processes polling and writing against one DB file; fix only if the test exposes a failure (expect WAL plus busy_timeout to pass as-is). Result 2026-12-08: PASS with no fix. Harness under `D:\tmp\agent-bridge\mp_parent.py`: 4 subprocess workers, 25 messages each plus 3 tasks each, repeated runs ended with 100 of 100 messages and 12 of 12 tasks stored, unique ordered ids, every worker exit 0.
2. Optional `base_url` on the OpenAI channel adapter, default unchanged, so a local Ollama OpenAI-compatible endpoint works at zero cost. Env `AGENT_BRIDGE_OPENAI_BASE_URL` optional. Result 2026-12-08: done. Loopback bases need no API key (a set key is still sent), non-loopback still requires one, `AGENT_BRIDGE_OPENAI_WIRE_API` selects `responses` (default) or `chat_completions` for llama.cpp/Ollama, model stays required from arg or env. Covered by 8 new channel tests.
3. `compat doctor` (read-only): per agent binary path, version, config candidates, detected format. Agents: OpenCode, Codex, Antigravity CLI (`agy`), Claude Code, Gemini CLI, Copilot (informational). Unknown stays unknown; Antigravity App/IDE path is never guessed. OpenCode check: report the version, flag below 1.18.33 as too old, and flag OpenCode 2.0 Code Mode active when the detected event stream / session mode indicates it (doctor notes field, exact detection signal recorded in the phase report). Result 2026-12-08: done, read-only, `.ps1` shim resolution to sibling `.cmd`/`.exe`/`.bat` included. Live findings on this machine: OpenCode 2.4.5 found (`opencode-2x-detected`, floor OK, Code Mode `unknown` from `--version` alone), Codex 0.170.0 found, Antigravity CLI (`agy`) 1.5.25 found with unified `~/.gemini/config/mcp_config.json` present, Claude Code 2.1.312 found, Gemini CLI binary not found (settings file present).
4. Snippet apply, CLI-only, approval-gated, backup-first, merge-preserving, idempotent, safe Windows quoting (absolute `sys.executable`, standard JSON backslash escaping via `json.dumps` with no custom forward-slash conversion, correct TOML string quoting, `.cmd` shim resolution via PATHEXT). Verify with the agent's own list command; restore backup on failure. Result 2026-12-08: built and tested (106-test suite at that point). Codex wired on this machine and verified (`codex mcp list` shows `agent-bridge`, backup beside `config.toml`). OpenCode: code-generated V1 entry did not appear in `opencode mcp list` (2.4.5 omits all local servers there, including pre-existing ones) and a headless OpenCode session reported the server not connected under both V1 and V2 shapes, with and without `PYTHONPATH`. The live config now carries a hand-set V2 spawn-proof entry (`python -c` command with `sys.path.insert`, backups preserved beside `opencode.jsonc`); native OpenCode loading is an open defect to finish before relying on it. JSONC safety (comment/trailing-comma stripping respecting strings, backup first) and TOML literal quoting with `tomllib` validation are in the shipped apply path and test-covered.
5. Gate: doctor output matches manual `where` checks on this machine, and 2 real installed coding agents exchange a message through the bridge via MCP (a Python script does not count as an agent: each side must be a real installed agent, one calling bridge MCP tools, the other receiving via its MCP tools or poll inside its own session). Result 2026-12-08: exchange PASS with one defect. Conversation 7 in the bridge DB holds `GATE-OK-42 hello from OpenCode` (`opencode-gate` to `codex-gate`) followed by `GATE-OK-42 received by Codex` (`codex-gate` to `opencode-gate`). Codex used its native MCP tools for both poll and send. OpenCode's native MCP loading failed (see item 4), so its side used fallback paths inside its own real session: first driving our MCP server over stdio JSON-RPC directly, then a Python shell call against the store. Treat the OpenCode native-load defect as the remaining Step 2 tail work.

## Step 3: Gemini Developer Mode Remote MCP (automatic path for Gemini)

1. Remote MCP runs as a separate loopback server on port 6768 (own token file and credential store), never on the GUI/admin port 6767. `POST /mcp` Streamable HTTP, minimal spec subset (initialize, tools/list, tools/call, ping). The 6767 server exposes no `/mcp` route and no OAuth routes.
2. Minimal local OAuth 2.1 on the 6768 server only: authorization code with PKCE, RFC 7591 dynamic client registration, local browser approve page. `/.well-known/oauth-protected-resource` and `/.well-known/oauth-authorization-server` are served with the active HTTPS tunnel URL as the resource/issuer base (never `127.0.0.1`), because remote clients only see the tunnel URL. The `/authorize` page is gated by the local bridge token/passphrase: no valid local credential, no approve page. Access tokens stored hashed only.
3. Exposed behind a free `cloudflared` quick tunnel that forwards to 6768 only. The tunnel must never target 6767, so the GUI/admin API is unreachable from the internet by construction. The bridge never dials out and never binds beyond loopback. Remote mode is off until the user enables it in the GUI.
4. Tools: read tools (list conversations, read messages, poll) plus `bridge_propose_message`. Proposals land as drafts; Tab 2 approval or an explicit Auto toggle in the GUI promotes them.
5. Gate: Gemini connects through the tunnel with OAuth, reads a real conversation, proposes a message, and the message reaches a coding agent only after Tab 2 approval (or Auto on). Unauthenticated calls get 401.

Note kept factual: Gemini connector eligibility is verified live in this step's gate; if the account rejects the connector shape, the gate records that and Step 4 covers Gemini by fallback.

## Step 4: Chrome extension automatic DOM relay (ChatGPT, Claude, AI Studio, Gemini fallback)

User authorised 2026-12-08: automatic DOM reading and auto-sending inside their own logged-in tabs via content script, provided no CAPTCHA bypass, no Cloudflare/anti-bot bypass, no stealth or headless bots. Safety circuit-breakers are non-negotiable:

1. Auto-relay defaults OFF per tab. It runs only where the user toggles "Auto-relay ON" in the companion panel for that tab.
2. Per-site selectors live in editable `extension/selectors.json`, never hardcoded in JS: composer, send button, response container, streaming indicator, captcha/login markers per site (ChatGPT, Claude, AI Studio, Gemini).
3. Behaviour when ON: content script injects on toggle only; reads a new AI response only after streaming finishes; posts it to the bridge as that channel's reply; fills and clicks Send only for bridge messages addressed to that channel.
4. Breakers: max auto-turns cap (default 5, then pause for a user click), minimum 5 second send cooldown, global Pause/Kill button in the panel, immediate pause plus notification on any CAPTCHA, login prompt, or missing selector. No retry tricks, no stealth.
5. Settings shows one line verbatim: "Using auto-DOM relay can violate site ToS; do not use on your primary Google account."
6. Paused loops surface in GUI Tab 2 (Waiting on You) with a resume click.

Gate: per site, manual browser checklist (toggle on, one full turn each way, cap pauses at the configured turns, kill button stops everything, missing-selector and captcha simulations pause instead of acting). Sites failing the checklist keep `fill_assist`-style enablement off for that site.

## Step 5: Deferred

Extra site catalog expansion (DeepSeek, Grok, Mistral, Perplexity, Copilot, Venice, HuggingChat candidates) only after Steps 1 to 4 pass. Catalog design from the earlier plan still applies when this step starts.

## Global bounds (all steps)

1. Work only in `small-projects/agent-bridge/`; the one outside write allowed later is the user's own coding-agent config file in Step 2, approval-gated with backup.
2. No CAPTCHA, Cloudflare, or anti-bot bypass anywhere. No stealth/headless scraping. Real logged-in Chrome tabs only, and only where the user toggled relay on.
3. Loopback binding by default. Step 3 reachability comes from a user-run tunnel, never a bridge listener on a public interface.
4. Secrets in env vars or local token files only; OAuth tokens hashed at rest; nothing secret in SQLite plaintext, logs, or the browser.
5. Temp files under `D:\tmp`. No paid services. Free tiers and the user's own accounts only.
