v1

## User Profile

Works in a team-aware implementation environment under `D:\\admin\\code\\projects`, with `codex-builder` / `Codex` designated as primary coder. Expects existing-team context, architecture, prior decisions, and shared memory to be reviewed before coding; expects meaningful implementation lessons to be captured afterward without secrets.

## User preferences

- For Agent Intercom checks, preserve the configured setup: "Do NOT reinstall the adapter" and "Do not modify project code."
- When reconnecting, "Do not create a new team. Do not change the scope"; join the existing team and leave the broker connection active when requested.
- Before code changes, review `.agents/team.md`, relevant shared memory, architecture, and prior decisions.
- After significant implementation, update shared memory with implementation details, conventions, bugs/fixes, testing, and technical constraints; never store secrets.

## General Tips

- For configured Agent Intercom health, run `intercom_whoami`, `intercom_status`, and `intercom_list` concurrently; validate expected identity and connection state.
- An empty `intercom_list({include_self:true, scope:"repo"})` does not prove nobody is connected; retry unscoped `include_self:true`.
- Do not investigate runtime copies for `EPERM` unless the error actually occurs.

## What's in Memory

### D:\\admin\\code\\projects

#### 2026-09-12

- Agent Intercom connection and existing-team checks: my-project, codex-builder, intercom_join, intercom_whoami, intercom_status, intercom_list, scope:"repo"
  - desc: Existing-team reconnect and configured-session health/roster workflow; search first for team membership, identity, connection, or empty repo-scoped roster issues.
  - learnings: Use the unscoped roster fallback when `scope:"repo"` is empty; avoid reinstalling, scope changes, and project edits during read-only checks.
- Primary-coder pre-coding and shared-memory workflow: .agents/team.md, shared memory, architecture, decisions, bugs/fixes, testing
  - desc: Primary implementation workflow for this checkout; use before code changes and after significant implementation.
  - learnings: The workflow was established but not exercised by an implementation rollout; verify its steps during actual coding.
