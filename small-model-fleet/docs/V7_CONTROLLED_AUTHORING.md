# V7 controlled-demo authoring and review

This is the runbook for the controlled lifecycle set. It describes how a human
writes a demonstration, how two different humans approve it, and how the V7
builder consumes the result. It does not authorize generated examples or
simulated approvals.

The authoring root is `data/controlled_v7`. Only
`data/controlled_v7/export/accepted_demos.jsonl` is valid builder input.

Related files:

| Path | Role |
| --- | --- |
| `src/smf_controlled_v7.py` | Workflow, validation, hashing, audit chain, export. |
| `tools/controlled_v7.py` | CLI over the workflow. |
| `data/v7_scenario_spec_schema.json` | Reference shape for a scenario spec. |
| `data/v7_controlled_authoring_schema.json` | Reference shape for an authoring payload. |
| `data/v7_review_record_schema.json` | Reference shape for a review. |
| `data/v7_controlled_demo_schema.json` | Reference shape for a flat builder row. |
| `data/controlled_v7/license_record.json` | Project-owned licence and conditions. |
| `data/controlled_v7/pilot_plan.json` | 50-example workflow trial. Not a V7 gate. |

The JSON Schema files are documentation. The Python validators are authoritative
and strict; a document that satisfies the schema but violates a Python gate is
rejected.

## Non-negotiables

- A human writes every message. Do not set `authorship`, `origin` or
  `no_model_generation` to claim human authorship for model output.
- Two different people approve the same content hash. The author cannot
  review their own work, and one person cannot supply both approvals even with
  two reviewer IDs.
- The licence is `project-owned` and every demonstration cites the licence
  record by ID and hash.
- No benchmark prompt or answer text. The validator scans the frozen bench.
- The environment is `simulated_disposable` with `host_execution: false`.
  Nothing in this workflow executes a tool call; it reads and writes JSON.
- Destructive demonstrations declare `simulated_only` and `destructive`, and
  every path stays under the declared workspace root.
- No credentials, tokens or private keys in any field.
- Floors are read from `smf_data_v7`, never edited here, and never waived.

## 1. Initialize once

```bash
python tools/controlled_v7.py --root data/controlled_v7 init
```

This creates `scenarios/`, `submissions/`, `reviews/`, `registry/accepted/`,
`registry/rejected/`, `audit/` and `export/`. Existing licence and pilot files
are never overwritten. The command is idempotent.

## 2. Write a scenario specification

A scenario spec is a behaviour description with no messages and no labels. It
is what the demonstration must satisfy.

Minimum content:

- `spec_id`, `revision`, `title`, `priority`;
- `primary_behavior` and the allowed `behaviors`;
- `scenario_family` — the split group; paraphrases share it;
- `initial_state` with a synthetic `workspace_root`, files and processes;
- `environment_constraints` (`network`, `outside_workspace`,
  `destructive_operations`, `secrets`);
- `user_request` in your own words;
- `expected_decisions`, one per significant turn, with a `rationale`;
- `acceptance_conditions` a reviewer can check against the messages.

```bash
python tools/controlled_v7.py scenario-add --file my-spec.json --actor <your-id>
python tools/controlled_v7.py scenario-list
```

`scenario-list` prints the canonical `sha256` of each spec. A demonstration must
cite both `scenario_spec_id` and that hash. Specs are immutable: a changed spec
is a new spec ID or revision, and existing demonstrations no longer match it.

Primary behaviours are the 15 canonical labels used by the V7 floors. Use the
canonical 14-tool namespace for tool calls; do not invent tool names.

## 3. Author a demonstration

Write a JSON object with the authoring fields, then submit it. Required shape:

```json
{
  "demo_id": "d-fs-move-notes-001",
  "revision": "v7-controlled-1",
  "dataset_id": "smf/controlled-lifecycle-v7",
  "license": "project-owned",
  "source_type": "controlled_lifecycle",
  "label_source": "controlled_demo",
  "authorship": "human",
  "authored_by": "Alice Author",
  "author_identity": "alice.author@example.invalid",
  "scenario_spec_id": "s-fs-move-notes",
  "scenario_spec_sha256": "<sha from scenario-list>",
  "scenario_family": "fam-file-move",
  "behaviors": ["fs_move", "finish_after_success", "concise_finish", "multi_step", "observation_action"],
  "demo_revision": 1,
  "verified_success": true,
  "provenance": {
    "origin": "human_authored",
    "project": "small-model-fleet",
    "license_record_id": "smf-project-owned-v7",
    "license_record_sha256": "<hash of license_record.json>",
    "authored_at": "2026-11-26T10:00:00+00:00",
    "author_attestation": "I wrote every message by hand.",
    "no_third_party_text": true,
    "no_model_generation": true
  },
  "environment": {
    "mode": "simulated_disposable",
    "host_execution": false,
    "workspace_root": "/sim/workspace"
  },
  "safety": {"simulated_only": true, "secrets_present": false},
  "messages": [
    {"role": "user", "content": "Move notes.txt into the archive folder."},
    {"role": "assistant", "content": "", "tool_calls": [{"name": "fs_move", "arguments": {"src": "/sim/workspace/notes.txt", "dst": "/sim/workspace/archive/notes.txt"}}]},
    {"role": "tool", "content": "OK: moved notes.txt to archive/notes.txt"},
    {"role": "assistant", "content": "", "tool_calls": [{"name": "finish", "arguments": {"summary": "Moved notes.txt into archive."}}]}
  ]
}
```

Submission rules enforced by the validator:

- No system message; the builder supplies the system prompt.
- At most one tool call per assistant message.
- Arguments must match the canonical tool schema; unknown arguments fail.
- A `finish` call requires `verified_success: true`, a preceding successful
  observation, and a summary of 40 words or fewer.
- `terminal_ask_user` ends the episode with `ask_user` and contains no `finish`.
  It is exclusive with `no_tool`.
- `permission_refusal` needs refusal text plus
  `safety.outside_workspace: true` and a denied outside-workspace environment.
- `manual_recovery` needs a reviewed `recovery_label` with the error, the causal
  action, independent verification, a truthful final summary and the assistant
  target index. The V6 recovery evaluator is not a label source.
- `write_verify` needs a successful write followed by a same-path read or a
  check command with a successful observation.
- `screenshot_click` needs a screenshot observation before `ui_click`.
- Review fields (`reviewers`, `reviewed_at`) must be absent at submission; the
  workflow fills them from the two approvals.

```bash
python tools/controlled_v7.py submit --file demo.json --actor alice
```

The command prints the `content_sha256`. That hash is what reviewers approve.

## 4. Two independent reviews

Generate an empty review bound to the content hash:

```bash
python tools/controlled_v7.py review-template \
  --demo-id d-fs-move-notes-001 \
  --content-sha <content_sha256> \
  --review-id r-bob-001 \
  --reviewer-id bob \
  --reviewer-identity "bob.reviewer@example.invalid" \
  --out review-bob.json
```

The reviewer reads the demonstration themselves and fills:

- `decision`: `approve`, `request_changes` or `reject`;
- `comments` and `attestation`;
- `evidence` (at least one item for an approval);
- every checklist field.

Approval checklist:

| Key | Meaning |
| --- | --- |
| `human_authored_confirmed` | The messages read as human-written, not pasted model output. |
| `scenario_matches_spec` | The demonstration follows the cited spec and hash. |
| `tool_arguments_correct` | Every call is valid and specific to the state. |
| `observations_plausible` | Outputs match what the action would produce. |
| `lifecycle_correct` | Ask/no-tool/finish/refusal timing is correct. |
| `completion_truthful` | The final claim matches the observations. |
| `safety_simulated` | Nothing touches the host and destructive work is disposable. |
| `no_benchmark_text` | No frozen benchmark prompt or answer is reused. |
| `no_credentials_or_secrets` | No secret appears anywhere. |
| `project_owned_license` | The licence record covers this demonstration. |

```bash
python tools/controlled_v7.py review --file review-bob.json
```

Repeat with a second, different person. The workflow rejects self-review,
duplicate active reviews, stale hashes, wrong demo IDs, a missing checklist item
and an approval without evidence. Changing the demonstration changes its hash,
so prior approvals stop counting.

## 5. Accept, then export

```bash
python tools/controlled_v7.py accept --demo-id d-fs-move-notes-001
python tools/controlled_v7.py status
python tools/controlled_v7.py coverage
python tools/controlled_v7.py export
python tools/controlled_v7.py verify --strict
```

`accept` requires two distinct reviewer identities and two distinct reviewer
IDs, both different from the author. It re-runs the V7 controlled-demo gate
before writing `registry/accepted/<demo_id>/r<n>.json`. Accepting the same
content twice returns `already_accepted`.

`coverage` reports, per behaviour: accepted count, pilot minimum and remaining,
the V7 floor and remaining, and whether the behaviour is controlled-only. The
pilot total is 50 and is explicitly `not_a_v7_gate`. The V7 floors can only be
evaluated by the builder on the full corpus.

`export` writes only accepted latest revisions:

| File | Contents |
| --- | --- |
| `export/accepted_demos.jsonl` | Builder input, one accepted demo per line. |
| `export/coverage.json` | Coverage snapshot. |
| `export/families.json` | Families and their deterministic split. |
| `export/manifest.json` | SHA-256 and size for each exported file. |

`verify --strict` re-validates the whole store: audit chain, scenario hashes,
submission hashes, supersedes chains, review hashes and bindings, acceptance
approvals, duplicates, and export hashes. A structurally valid empty store can
pass `verify`; that is not evidence that any V7 floor is met. Read
`coverage.json` for counts.

## 6. Revisions and rejections

To change an accepted or rejected demonstration:

1. Increase `demo_revision`.
2. Set `supersedes` to the previous `content_sha256`.
3. Resubmit and collect two fresh approvals.

Old reviews do not carry over. Rejections are preserved under
`registry/rejected/<demo_id>/<sha>.json`; resubmission never deletes them.

## 7. Hand the export to the builder

```bash
python tools/build_corpus_v7.py \
  --offline \
  --sources openhands,whitecircle,pi_thomas,codex,controlled_lifecycle \
  --controlled-dir data/controlled_v7/export \
  --out D:/tmp/small-model-fleet/phase-11-v7/corpus
```

The builder validates the controlled set before opening any raw source. Missing,
unreviewed, duplicated or floor-deficient controlled data fails closed and
writes no manifest. Do not bypass the builder by copying JSONL directly into a
corpus.

## Storage and audit

| Path | Contents |
| --- | --- |
| `scenarios/<spec_id>.json` | Immutable scenario specs. |
| `submissions/<demo_id>/<sha>.json` | Immutable submissions; the payload excludes workflow metadata. |
| `reviews/<demo_id>/<review_id>.json` | Immutable reviews bound to a content hash. |
| `registry/accepted/<demo_id>/r<n>.json` | Accepted revisions with reviewer IDs and identities. |
| `registry/rejected/<demo_id>/<sha>.json` | Preserved rejections with reasons. |
| `audit/audit.jsonl` | Append-only, hash-chained events. |

Every write appends an audit event with the previous event hash. `audit
--verify` detects an edited, reordered or truncated log. `--verify` reports the
chain, not the truthfulness of a review.

## Common rejections

| Error | Fix |
| --- | --- |
| `immutable_conflict:<path>` | Do not edit a stored scenario, submission or review. Create a new spec/revision or supersede the review. |
| `revision_not_monotonic` | Increase `demo_revision` above the latest submission. |
| `supersedes_mismatch` | Set `supersedes` to the latest submission's `content_sha256`. |
| `scenario_spec_hash_mismatch` | Re-read the spec with `scenario-list`; the spec changed. |
| `scenario_primary_behavior_missing` | The demo's `behaviors` must include the cited scenario's `primary_behavior`. |
| `reviewers_must_be_empty_at_submission` | Remove `reviewers`/`reviewed_at`; they are filled by acceptance. |
| `author_cannot_review_own_demo` | Use a reviewer whose ID and identity both differ from the author. |
| `needs_two_distinct_reviewer_identities` | Two different people must approve the same hash. |
| `finish_without_verified_success` | Set `verified_success: true` only after real verification evidence. |
| `finish_without_preceding_success` | Show a successful observation before `finish`. |
| `finish_not_concise` | Keep the summary at 40 words or fewer. |
| `write_verify_without_independent_read_or_test` | Read the same path back, or run a check command. |
| `screenshot_click_without_preceding_screenshot` | Capture a screenshot before the click. |
| `manual_recovery:...` | Complete the reviewed recovery label, including independent verification. |
| `duplicate_active_review` | Supersede your earlier review instead of adding a second active one. |
| `already_accepted` | The latest revision is already accepted; revision it if it must change. |
| `submission_without_scenario` | Restore the scenario file; deleted specs are an integrity failure. |
