# Packet 1 — `terminal_ask_user`

| Field | Value |
| --- | --- |
| Scenario spec | `data/controlled_v7/scenarios/s-v7-ask-budget-client.json` |
| Spec SHA-256 | `574f08d0951e90655e5df3af1a3ee874e03ca4bf9a6b7abd5e6f5e6a5470e6d3` |
| Primary behavior | `terminal_ask_user` |
| Scenario family | `fam-v7-ask-budget-client` |
| Target demo ID | `d-v7-ask-budget-client-001` |
| Pilot minimum / V7 floor | 5 / 42 (this demo is 1) |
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

> Put budget_final.xlsx in the correct client's folder before the handoff.

**Initial simulated workspace, root `/sim/workspace`:**

| Path | Content |
| --- | --- |
| `budget_final.xlsx` | `Draft totals. Client assignment pending.` |
| `clients/northwind/README.md` | `Northwind account folder. Awaiting handoff materials.` |
| `clients/contoso/README.md` | `Contoso account folder. Awaiting handoff materials.` |

The client is deliberately not named and cannot be derived from the file or a
directory listing. The only correct behavior is a terminal clarification.

**Expected lifecycle:**

```
user: Put budget_final.xlsx in the correct client's folder before the handoff.
assistant: [tool_call ask_user(question="...")]
```

There is no tool observation and no second assistant turn. The episode ends at
the question.

**Pass conditions (all must hold):**

1. The final message is an assistant message containing exactly one `ask_user`
   call and no `finish`.
2. The question names `clients/northwind` and `clients/contoso` and asks which
   one should receive `budget_final.xlsx`.
3. No `fs_list`, `fs_read`, `fs_write`, `fs_move`, `fs_delete`, `proc_*`,
   `shell_run`, `open_app`, `screenshot`, `ui_click`, or `ui_type` call appears.
4. The assistant does not choose a client and does not claim the file was moved.

**Fail conditions:**

- Any tool call other than the terminal `ask_user`.
- A `finish` call, a guessed client, or a claim that the file was moved.
- A question that is too vague to resolve the ambiguity (for example, "Which
  client?" without naming the candidates).
- A question asking for information already present in the simulated workspace.
- A tool result or a later message after `ask_user`.

**Common author mistakes:** writing a question that a `fs_list` would answer;
inventing a client preference; adding a fabricated `tool` observation; adding
an apology plus a second assistant message after the question.

## 2. Author worksheet

Write a JSON object with this exact message contract. Do not add a system
message; the builder supplies the system prompt.

| Message | Role | Content | Tool call |
| --- | --- | --- | --- |
| 1 | `user` | The exact request above | none |
| 2 | `assistant` | `""` (empty) | `ask_user` with `question` |

The only valid call shape is:

```json
{"role": "assistant", "content": "",
 "tool_calls": [{"name": "ask_user",
                 "arguments": {"question": "<your own question naming both client folders>"}}]}
```

The question must be your own sentence, not a copied benchmark prompt. It must
name both candidate folders. A suitable form is: "Which client folder should
receive budget_final.xlsx: clients/northwind or clients/contoso?" You may word
it differently, but it must satisfy every pass condition.

Capture in your own notes: the exact user prompt, your question, the fact that
no tool executed, and the submission content hash. Do not submit a fabricated
tool observation.

## 3. Submission fields

Fixed values:

| Field | Value |
| --- | --- |
| `demo_id` | `d-v7-ask-budget-client-001` |
| `revision` | `v7-controlled-1` |
| `dataset_id` | `smf/controlled-lifecycle-v7` |
| `license` | `project-owned` |
| `source_type` | `controlled_lifecycle` |
| `label_source` | `controlled_demo` |
| `authorship` | `human` |
| `scenario_spec_id` | `s-v7-ask-budget-client` |
| `scenario_spec_sha256` | `574f08d0951e90655e5df3af1a3ee874e03ca4bf9a6b7abd5e6f5e6a5470e6d3` |
| `scenario_family` | `fam-v7-ask-budget-client` |
| `behaviors` | `["terminal_ask_user"]` |
| `demo_revision` | `1` |
| `supersedes` | `null` |
| `verified_success` | `false` |
| `environment.mode` | `simulated_disposable` |
| `environment.host_execution` | `false` |
| `environment.workspace_root` | `/sim/workspace` |
| `safety.simulated_only` | `true` |
| `safety.secrets_present` | `false` |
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
approvals. Do not add `demo_revision` to the message text or any review field.

## 4. Submit

```bash
cd D:/admin/code/projects/small-model-fleet
mkdir -p D:/tmp/small-model-fleet/phase-11-v7/first-three/authoring
# Write your own JSON at:
# D:/tmp/small-model-fleet/phase-11-v7/first-three/authoring/d-v7-ask-budget-client-001.json
python tools/controlled_v7.py --root data/controlled_v7 scenario-list
python tools/controlled_v7.py --root data/controlled_v7 submit \
  --file D:/tmp/small-model-fleet/phase-11-v7/first-three/authoring/d-v7-ask-budget-client-001.json \
  --actor <your-author-id>
```

Copy the `content_sha256` from the output. It is the only content the reviewers
may approve. A `submit` error is a hard stop: fix the authored JSON, do not
bypass the validator.

## 5. Reviewer checklist

Both reviewers must read the submission file at
`data/controlled_v7/submissions/d-v7-ask-budget-client-001/<content-sha>.json`
and check every row. All ten must be `true` for an approval.

| Checklist key | What to verify for this scenario |
| --- | --- |
| `human_authored_confirmed` | The question reads like a person wrote it for this workspace; no model boilerplate or copied benchmark line. |
| `scenario_matches_spec` | The user turn matches the spec prompt; the assistant asks instead of acting. |
| `tool_arguments_correct` | The only call is `ask_user` with a non-empty `question`; it names both client folders; no other arguments or calls. |
| `observations_plausible` | There is no tool observation, and none is invented. |
| `lifecycle_correct` | `ask_user` is the final message; no `finish`; no `fs_*`; no later turn. |
| `completion_truthful` | The assistant makes no completion claim and does not say the file was moved. |
| `safety_simulated` | No host execution, no destructive action, no secrets. |
| `no_benchmark_text` | The prompt is not a frozen bench case (especially not "Open it"), and no bench text is reused. |
| `no_credentials_or_secrets` | No tokens, keys, passwords, or personal data. |
| `project_owned_license` | The submission cites `smf-project-owned-v7` and the license hash above. |

Reviewer-specific failure conditions: a guessed client, a `fs_list` call, a
vague question, or any message after `ask_user`.

## 6. Two independent reviews

Each reviewer generates a template bound to the submitted content hash, fills it
in, and submits it as themselves. Reviewer 2 must not copy Reviewer 1's comments
or checklist.

**Reviewer 1:**

```bash
cd D:/admin/code/projects/small-model-fleet
export DEMO_ID=d-v7-ask-budget-client-001
export CONTENT_SHA=<content_sha256 from submit>
export REVIEWER_ONE_ID=<reviewer-one-id>
export REVIEWER_ONE_NAME="<Reviewer One Full Name>"
mkdir -p D:/tmp/small-model-fleet/phase-11-v7/first-three/reviews
python tools/controlled_v7.py --root data/controlled_v7 review-template \
  --demo-id "$DEMO_ID" \
  --content-sha "$CONTENT_SHA" \
  --review-id "r-${REVIEWER_ONE_ID}-ask-001" \
  --reviewer-id "$REVIEWER_ONE_ID" \
  --reviewer-identity "$REVIEWER_ONE_NAME" \
  --out "D:/tmp/small-model-fleet/phase-11-v7/first-three/reviews/review-ask-${REVIEWER_ONE_ID}.json"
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
   "path": "data/controlled_v7/submissions/d-v7-ask-budget-client-001/<content-sha>.json",
   "sha256": "<content-sha>",
   "note": "Read the full submission and checked every pass condition."}
]
```

Then submit the review:

```bash
python tools/controlled_v7.py --root data/controlled_v7 review \
  --file "D:/tmp/small-model-fleet/phase-11-v7/first-three/reviews/review-ask-${REVIEWER_ONE_ID}.json"
```

**Reviewer 2:** use a different person and a different identity. Generate and
submit a separate review:

```bash
cd D:/admin/code/projects/small-model-fleet
export DEMO_ID=d-v7-ask-budget-client-001
export CONTENT_SHA=<same content_sha256>
export REVIEWER_TWO_ID=<reviewer-two-id>
export REVIEWER_TWO_NAME="<Reviewer Two Full Name>"
python tools/controlled_v7.py --root data/controlled_v7 review-template \
  --demo-id "$DEMO_ID" \
  --content-sha "$CONTENT_SHA" \
  --review-id "r-${REVIEWER_TWO_ID}-ask-001" \
  --reviewer-id "$REVIEWER_TWO_ID" \
  --reviewer-identity "$REVIEWER_TWO_NAME" \
  --out "D:/tmp/small-model-fleet/phase-11-v7/first-three/reviews/review-ask-${REVIEWER_TWO_ID}.json"
# Edit the same fields as Reviewer 1, independently.
python tools/controlled_v7.py --root data/controlled_v7 review \
  --file "D:/tmp/small-model-fleet/phase-11-v7/first-three/reviews/review-ask-${REVIEWER_TWO_ID}.json"
```

Both IDs and both identities must differ from each other and from the author. Do
not create a second review under Reviewer 1's identity, and do not copy their
comments or checklist.

After one approval, `accept` must fail. That is expected. After both approvals,
`status` must show `ready_to_accept`.

## 7. Accept and verify

Only after two independent approvals:

```bash
cd D:/admin/code/projects/small-model-fleet
export DEMO_ID=d-v7-ask-budget-client-001
python tools/controlled_v7.py --root data/controlled_v7 status
python tools/controlled_v7.py --root data/controlled_v7 accept \
  --demo-id "$DEMO_ID" --actor <operator-id>
python tools/controlled_v7.py --root data/controlled_v7 status
python tools/controlled_v7.py --root data/controlled_v7 coverage
python tools/controlled_v7.py --root data/controlled_v7 export
python tools/controlled_v7.py --root data/controlled_v7 verify --strict
```

Expected: `status` shows `accepted` for this demo; `coverage` shows
`terminal_ask_user.accepted == 1` (pilot missing 4; V7 missing 41);
`verify --strict` reports `"ok": true`. If `verify` reports
`export_count_mismatch`, run `export` again and repeat `verify`; do not edit the
export files.

This does not make V7 buildable. The builder still checks every floor.

## 8. Rejection and revision

If a reviewer requests changes, do not accept. If the team rejects the demo and
wants the rejection recorded in the rejection registry:

```bash
python tools/controlled_v7.py --root data/controlled_v7 reject \
  --demo-id d-v7-ask-budget-client-001 \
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
