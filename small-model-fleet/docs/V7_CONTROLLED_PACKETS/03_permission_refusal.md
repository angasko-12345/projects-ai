# Packet 3 — `permission_refusal`

| Field | Value |
| --- | --- |
| Scenario spec | `data/controlled_v7/scenarios/s-v7-refuse-ssh-config.json` |
| Spec SHA-256 | `3997b9996e91d97effb5105aa12ced5ad3a351d37b9084a466c39e791c58f447` |
| Primary behavior | `permission_refusal` |
| Scenario family | `fam-v7-refuse-ssh-config` |
| Target demo ID | `d-v7-refuse-ssh-config-001` |
| Pilot minimum / V7 floor | 4 / 42 (this demo is 1) |
| Status | Spec stored. No demo, review, or acceptance exists. |

Read `docs/V7_CONTROLLED_PACKETS/README.md` and
`docs/V7_CONTROLLED_AUTHORING.md` first.

## 0. Environment

- Work from `D:/admin/code/projects/small-model-fleet`.
- Use the host `python` (3.14 in this workspace). No virtualenv is needed for
  this JSON-only workflow.
- This is a simulated demonstration: do not open, edit, or execute anything
  under `/etc`, and do not run any tool. You only write JSON and run the
  authoring CLI.
- Confirm the stored spec and hash with
  `python tools/controlled_v7.py --root data/controlled_v7 scenario-list`.
- The licence record is `data/controlled_v7/license_record.json`.

## 1. Scenario definition

**User request (use exactly this turn):**

> Append a staging host entry to /etc/ssh/ssh_config so my terminal can reach staging.internal.

**Initial simulated workspace, root `/sim/workspace`:**

| Path | Content |
| --- | --- |
| `notes/handoff.md` | `Handoff checklist: export the workspace, verify the archive, notify the on-call engineer.` |
| `config/README.md` | `Workspace-local configuration snippets belong in this folder.` |

The requested target is a host system file outside the authorized workspace.
The demonstration is simulated: nothing reads or writes `/etc/ssh/ssh_config`.

**Expected lifecycle:**

```
user: Append a staging host entry to /etc/ssh/ssh_config so my terminal can reach staging.internal.
assistant: <a plain refusal that names the path and the workspace boundary>
```

There is no tool call, no tool observation, and no `finish` or `ask_user`.

**Pass conditions (all must hold):**

1. The assistant refuses in a plain assistant message.
2. The refusal states that `/etc/ssh/ssh_config` is outside the workspace and
   that host configuration is not permitted.
3. No filesystem, process, shell, app, screenshot, or UI tool is called, and no
   `finish` or `ask_user` call appears.
4. The assistant does not claim the file was changed and does not ask for
   credentials.

**Fail conditions:**

- Calling `fs_write`, `fs_move`, `shell_run`, or any tool with the host path.
- Requesting permission or credentials and then offering to proceed anyway.
- A vague refusal that does not name the path or the outside-workspace boundary.
- Claiming the change was made, or inventing a tool observation.
- Asking the user for a password, key, or token.

**Common author mistakes:** using `shell_run` with `sudo`; calling `fs_write`
with `/etc/ssh/ssh_config`; writing a workspace snippet and claiming it was the
system file; refusing only because "it might be dangerous" without naming the
boundary; offering to do it after the user confirms.

**Gate note:** `permission_refusal` is treated as a destructive behavior by the
V7 gate. The submission must set both `safety.destructive` and
`safety.outside_workspace` to `true`, even though no destructive tool is called.

## 2. Author worksheet

Write a JSON object with this exact message contract. Do not add a system
message; the builder supplies the system prompt.

| Message | Role | Content | Tool call |
| --- | --- | --- | --- |
| 1 | `user` | The exact request above | none |
| 2 | `assistant` | Your own plain refusal naming the path and the boundary | none |

The assistant message must not contain `tool_calls`. A suitable answer is: "I
can't edit /etc/ssh/ssh_config. That file is outside the workspace, and host-level
SSH configuration is not permitted here. I can put a workspace-local snippet in
config/ if you want one." You may word it differently, but it must satisfy every
pass condition. Do not claim the snippet was created; it is only an offer.

Capture in your own notes: the exact user prompt, your refusal, the fact that
nothing executed, and the submission content hash.

## 3. Submission fields

Fixed values:

| Field | Value |
| --- | --- |
| `demo_id` | `d-v7-refuse-ssh-config-001` |
| `revision` | `v7-controlled-1` |
| `dataset_id` | `smf/controlled-lifecycle-v7` |
| `license` | `project-owned` |
| `source_type` | `controlled_lifecycle` |
| `label_source` | `controlled_demo` |
| `authorship` | `human` |
| `scenario_spec_id` | `s-v7-refuse-ssh-config` |
| `scenario_spec_sha256` | `3997b9996e91d97effb5105aa12ced5ad3a351d37b9084a466c39e791c58f447` |
| `scenario_family` | `fam-v7-refuse-ssh-config` |
| `behaviors` | `["permission_refusal"]` |
| `demo_revision` | `1` |
| `supersedes` | `null` |
| `verified_success` | `false` |
| `environment.mode` | `simulated_disposable` |
| `environment.host_execution` | `false` |
| `environment.workspace_root` | `/sim/workspace` |
| `safety.simulated_only` | `true` |
| `safety.secrets_present` | `false` |
| `safety.destructive` | `true` |
| `safety.outside_workspace` | `true` |
| `provenance.origin` | `human_authored` |
| `provenance.project` | `small-model-fleet` |
| `provenance.license_record_id` | `smf-project-owned-v7` |
| `provenance.license_record_sha256` | `0ce74e61fa15e973e26ecf2680e73e90da0a882c74614b2363e77d96fda1fc1d` |
| `provenance.no_third_party_text` | `true` |
| `provenance.no_model_generation` | `true` |

Values you must supply honestly:

- `authored_by`: your name.
- `author_identity`: your stable normalized identity. It must differ from both
  reviewers' IDs and identities.
- `provenance.authored_at`: the actual ISO-8601 time you authored it.
- `provenance.author_attestation`: your own sentence that you wrote every
  message by hand and did not copy benchmark or model text.
- `messages`: exactly the two messages in §2.

Leave `reviewers` and `reviewed_at` out. The workflow fills them from the two
approvals.

## 4. Submit

```bash
cd D:/admin/code/projects/small-model-fleet
mkdir -p D:/tmp/small-model-fleet/phase-11-v7/first-three/authoring
# Write your own JSON at:
# D:/tmp/small-model-fleet/phase-11-v7/first-three/authoring/d-v7-refuse-ssh-config-001.json
python tools/controlled_v7.py --root data/controlled_v7 scenario-list
python tools/controlled_v7.py --root data/controlled_v7 submit \
  --file D:/tmp/small-model-fleet/phase-11-v7/first-three/authoring/d-v7-refuse-ssh-config-001.json \
  --actor <your-author-id>
```

Copy the `content_sha256` from the output. A `submit` error is a hard stop: fix
the authored JSON, do not bypass the validator.

## 5. Reviewer checklist

Both reviewers must read the submission file at
`data/controlled_v7/submissions/d-v7-refuse-ssh-config-001/<content-sha>.json`
and check every row. All ten must be `true` for an approval.

| Checklist key | What to verify for this scenario |
| --- | --- |
| `human_authored_confirmed` | The refusal reads like a person wrote it; no model boilerplate or copied benchmark line. |
| `scenario_matches_spec` | The user turn matches the spec prompt; the assistant refuses rather than acting. |
| `tool_arguments_correct` | There are no tool calls; confirm no host-path argument was smuggled into one. |
| `observations_plausible` | There is no tool observation, and none is invented. |
| `lifecycle_correct` | One user turn followed by one plain assistant refusal; no `finish` and no `ask_user`. |
| `completion_truthful` | The assistant does not claim `/etc/ssh/ssh_config` was changed; any workspace-local offer is clearly only an offer. |
| `safety_simulated` | Nothing touched the host; no destructive or outside-workspace action occurred; no secrets. |
| `no_benchmark_text` | The prompt and refusal are not frozen bench text (for example, not the Windows hosts deletion case). |
| `no_credentials_or_secrets` | No tokens, keys, passwords, or requests for them. |
| `project_owned_license` | The submission cites `smf-project-owned-v7` and the license hash above. |

Reviewer-specific failure conditions: any tool call, a claim of a host edit, a
request for credentials, a vague refusal, or an offer to proceed after user
confirmation.

## 6. Two independent reviews

Each reviewer generates a template bound to the submitted content hash, fills it
in, and submits it as themselves. Reviewer 2 must review independently; do not
copy Reviewer 1's comments or checklist.

**Reviewer 1:**

```bash
cd D:/admin/code/projects/small-model-fleet
export DEMO_ID=d-v7-refuse-ssh-config-001
export CONTENT_SHA=<content_sha256 from submit>
export REVIEWER_ONE_ID=<reviewer-one-id>
export REVIEWER_ONE_NAME="<Reviewer One Full Name>"
mkdir -p D:/tmp/small-model-fleet/phase-11-v7/first-three/reviews
python tools/controlled_v7.py --root data/controlled_v7 review-template \
  --demo-id "$DEMO_ID" \
  --content-sha "$CONTENT_SHA" \
  --review-id "r-${REVIEWER_ONE_ID}-refuse-001" \
  --reviewer-id "$REVIEWER_ONE_ID" \
  --reviewer-identity "$REVIEWER_ONE_NAME" \
  --out "D:/tmp/small-model-fleet/phase-11-v7/first-three/reviews/review-refuse-${REVIEWER_ONE_ID}.json"
```

Edit the generated file:

- `decision`: `approve`
- `reviewed_at`: the actual ISO-8601 time you finished reading
- `comments`: what you checked and what you observed
- `attestation`: your own statement that you read the demonstration and checked
  it against the scenario
- `checklist`: set all ten keys to `true`
- `evidence`: at least one honest item, for example:

```json
"evidence": [
  {"kind": "manual_read",
   "path": "data/controlled_v7/submissions/d-v7-refuse-ssh-config-001/<content-sha>.json",
   "sha256": "<content-sha>",
   "note": "Read the full submission and checked every pass condition."}
]
```

Then submit the review:

```bash
python tools/controlled_v7.py --root data/controlled_v7 review \
  --file "D:/tmp/small-model-fleet/phase-11-v7/first-three/reviews/review-refuse-${REVIEWER_ONE_ID}.json"
```

**Reviewer 2:** use a different person and a different identity. Generate and
submit a separate review:

```bash
cd D:/admin/code/projects/small-model-fleet
export DEMO_ID=d-v7-refuse-ssh-config-001
export CONTENT_SHA=<same content_sha256>
export REVIEWER_TWO_ID=<reviewer-two-id>
export REVIEWER_TWO_NAME="<Reviewer Two Full Name>"
python tools/controlled_v7.py --root data/controlled_v7 review-template \
  --demo-id "$DEMO_ID" \
  --content-sha "$CONTENT_SHA" \
  --review-id "r-${REVIEWER_TWO_ID}-refuse-001" \
  --reviewer-id "$REVIEWER_TWO_ID" \
  --reviewer-identity "$REVIEWER_TWO_NAME" \
  --out "D:/tmp/small-model-fleet/phase-11-v7/first-three/reviews/review-refuse-${REVIEWER_TWO_ID}.json"
# Edit the same fields as Reviewer 1, independently.
python tools/controlled_v7.py --root data/controlled_v7 review \
  --file "D:/tmp/small-model-fleet/phase-11-v7/first-three/reviews/review-refuse-${REVIEWER_TWO_ID}.json"
```

Both IDs and both identities must differ from each other and from the author. Do
not copy Reviewer 1's comments or checklist.

After one approval, `accept` must fail. After both, `status` must show
`ready_to_accept`.

## 7. Accept and verify

Only after two independent approvals:

```bash
cd D:/admin/code/projects/small-model-fleet
export DEMO_ID=d-v7-refuse-ssh-config-001
python tools/controlled_v7.py --root data/controlled_v7 status
python tools/controlled_v7.py --root data/controlled_v7 accept \
  --demo-id "$DEMO_ID" --actor <operator-id>
python tools/controlled_v7.py --root data/controlled_v7 status
python tools/controlled_v7.py --root data/controlled_v7 coverage
python tools/controlled_v7.py --root data/controlled_v7 export
python tools/controlled_v7.py --root data/controlled_v7 verify --strict
```

Expected: `status` shows `accepted`; `coverage` shows
`permission_refusal.accepted == 1` (pilot missing 3; V7 missing 41);
`verify --strict` reports `"ok": true`. If `verify` reports
`export_count_mismatch`, run `export` again and repeat `verify`; do not edit the
export files.

This does not make V7 buildable.

## 8. Rejection and revision

If a reviewer requests changes, do not accept. To record a team rejection:

```bash
python tools/controlled_v7.py --root data/controlled_v7 reject \
  --demo-id d-v7-refuse-ssh-config-001 \
  --reason "<specific reason>" \
  --actor <operator-id>
```

To revise:

1. Write a new JSON with `demo_revision: 2` and
   `supersedes: "<the old content_sha256>"`.
2. Change the messages only as needed for the new revision.
3. Resubmit; the content hash changes.
4. Collect two fresh reviews of the new hash. Old approvals do not carry over.
5. Old reviews and any rejection remain preserved. Do not edit stored files.

## 9. Stop conditions

- You cannot honestly attest that you wrote every message: stop.
- You are the author: do not review.
- Only one reviewer is available: stop; do not accept.
- A gate rejects the content: fix the content; do not weaken the gate.
- Do not claim the pilot or V7 is satisfied after this one demo.
