# Task Group: Agent Intercom connection and existing-team checks
scope: Verify or reconnect the configured Agent Intercom session in the existing D:\\admin\\code\\projects team without changing project files; includes identity, health, and roster checks.
applies_to: cwd=D:\\admin\\code\\projects; reuse_rule=Reuse the check order and roster fallback for configured Agent Intercom sessions, but treat the team name, session identity, counts, and scope as time-specific.

## Task 1: Reconnect existing `my-project` Agent Intercom team and leave it active

### rollout_summary_files

- rollout_summaries/2026-09-12T14-48-18-wemH-reconnect_agent_intercom_primary_implementation_workflow.md (cwd=\\?\\D:\\admin\\code\\projects, rollout_path=C:\\Users\\admin\\.codex\\sessions\\2026\\09\\12\\rollout-2026-09-12T22-48-18-01a09617-3627-7c62-8a3d-06eebc0e1c07.jsonl, updated_at=2026-09-12T14:52:29+00:00, thread_id=01a09617-3627-7c62-8a3d-06eebc0e1c07, success)

### keywords

- Agent Intercom, my-project, codex-builder, intercom_join, intercom_whoami, intercom_status, intercom_list, scope:"repo", include_self

## Task 2: Verify configured Agent Intercom connection without reinstalling or editing code

### rollout_summary_files

- rollout_summaries/2026-09-12T14-21-51-PePF-agent_intercom_connectivity_check.md (cwd=\\?\\D:\\admin\\code\\projects, rollout_path=C:\\Users\\admin\\.codex\\sessions\\2026\\09\\12\\rollout-2026-09-12T22-21-51-01a095fe-feea-7b73-9e27-c02d8313bf63.jsonl, updated_at=2026-09-12T14:22:13+00:00, thread_id=01a095fe-feea-7b73-9e27-c02d8313bf63, success)

### keywords

- Agent Intercom, codex-builder, Codex, intercom_whoami, intercom_status, intercom_list, connected: true, EPERM

## User preferences

- When checking Agent Intercom, the user said: "Do NOT reinstall the adapter" and "Do not modify project code." -> preserve the configured installation and use inspection/connection tools only unless a change is separately requested. [Task 2]
- When reconnecting a team, the user said: "Do not create a new team. Do not change the scope. Do not modify project files." -> join the existing team and retain the supplied scope; leave the broker connection active after requested checks. [Task 1]
- For this session, the user assigned "codex-builder / Primary coder" -> use the supplied `codex-builder` / `Codex` identity when validating this configured connection. [Task 1][Task 2]

## Reusable knowledge

- For a concise configured-session health check, run `intercom_whoami`, `intercom_status`, and `intercom_list`; healthy idle evidence is the expected session ID/name, `connected: true` / `Connected: Yes`, and zero unread messages and pending asks. [Task 2]
- The available tools were `mcp__codex_intercom__intercom_join`, `intercom_whoami`, `intercom_status`, and `intercom_list`. The existing team was `my-project`; `codex-builder` joined successfully as a teammate. Team membership and counts are time-specific. [Task 1]
- If `intercom_list({include_self:true, scope:"repo"})` unexpectedly returns no sessions, run `intercom_list({include_self:true})` before concluding nobody is connected; the broader query returned the expected machine roster in the same cwd. [Task 1]
- Related skill: skills/agent-intercom-connection-check/SKILL.md. [Task 1][Task 2]

## Failures and how to do differently

- Empty repo-scoped roster despite active same-directory sessions -> the repo filter may not surface the roster; verify with the unscoped `include_self:true` listing before treating the connection as absent. [Task 1]
- Do not escalate to runtime-copy investigation unless an actual `EPERM` error appears; no `EPERM` occurred during the successful connection check. [Task 2]

# Task Group: Primary-coder pre-coding and shared-memory workflow
scope: Team-aware implementation preparation and post-implementation memory capture for the `codex-builder` primary-coder role.
applies_to: cwd=D:\\admin\\code\\projects; reuse_rule=Apply when working as the assigned primary coder in this team; inspect the named project resources only when they exist in the active checkout.

## Task 1: Establish persistent primary implementation engineer workflow

### rollout_summary_files

- rollout_summaries/2026-09-12T14-48-18-wemH-reconnect_agent_intercom_primary_implementation_workflow.md (cwd=\\?\\D:\\admin\\code\\projects, rollout_path=C:\\Users\\admin\\.codex\\sessions\\2026\\09\\12\\rollout-2026-09-12T22-48-18-01a09617-3627-7c62-8a3d-06eebc0e1c07.jsonl, updated_at=2026-09-12T14:52:29+00:00, thread_id=01a09617-3627-7c62-8a3d-06eebc0e1c07, workflow acknowledged; not exercised by implementation)

### keywords

- primary coder, codex-builder, .agents/team.md, shared memory, architecture, decisions, implementation details, bugs/fixes, testing, technical constraints

## User preferences

- Before coding, the user required review of `.agents/team.md`, relevant shared memory, architecture, and prior decisions -> make this the first implementation-context pass. [Task 1]
- After significant implementation, the user requested shared-memory updates covering "implementation details, conventions, bugs/fixes, testing, and technical constraints" -> record durable lessons, never secrets. [Task 1]

## Reusable knowledge

- This configured session is the team's `codex-builder` primary implementation engineer. [Task 1]
- The requested shared-memory update is for substantial implementation work, not a connection-only check. [Task 1]

## Failures and how to do differently

- The workflow was acknowledged but no implementation occurred in the source rollout -> do not claim that the pre-coding review or post-implementation update was exercised; apply and verify it on the next actual code change. [Task 1]
