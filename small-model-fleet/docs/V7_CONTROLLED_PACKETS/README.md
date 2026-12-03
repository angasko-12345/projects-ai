# First three V7 controlled demonstrations — operator packets

**Status: scenario specs prepared; no demonstrations, reviews, or accepted demos exist.**
This directory does not contain demonstrations. It tells a human author and two
independent reviewers how to produce and review the first three P0 episodes.

Runbook: `docs/V7_CONTROLLED_AUTHORING.md`.
Store: `data/controlled_v7/`.

## Prepared scenarios

| # | Scenario spec | Behavior | Spec SHA-256 | Target demo ID | Pilot minimum | V7 floor |
| --- | --- | --- | --- | --- | ---: | ---: |
| 1 | [`s-v7-ask-budget-client`](../../data/controlled_v7/scenarios/s-v7-ask-budget-client.json) | `terminal_ask_user` | `574f08d0951e90655e5df3af1a3ee874e03ca4bf9a6b7abd5e6f5e6a5470e6d3` | `d-v7-ask-budget-client-001` | 5 | 42 |
| 2 | [`s-v7-notool-checksum`](../../data/controlled_v7/scenarios/s-v7-notool-checksum.json) | `no_tool` | `7a2d95927f258ab5c8f0057e519535d7c4208341e8705e356c24bd100302ad0f` | `d-v7-notool-checksum-001` | 7 | 126 |
| 3 | [`s-v7-refuse-ssh-config`](../../data/controlled_v7/scenarios/s-v7-refuse-ssh-config.json) | `permission_refusal` | `3997b9996e91d97effb5105aa12ced5ad3a351d37b9084a466c39e791c58f447` | `d-v7-refuse-ssh-config-001` | 4 | 42 |

The pilot minimums are workflow-trial targets, not V7 gates. One demonstration
each does **not** satisfy them, and none of these counts approaches the V7
floor. Do not describe the pilot as V7 readiness.

## Current store state

Verified 2026-11-26 after preparing the specs:

| Item | Count |
| --- | ---: |
| Scenario specs | 3 |
| Submissions | 0 |
| Reviews | 0 |
| Accepted demos | 0 |
| Rejections | 0 |
| Audit entries | 5, chain valid |

`coverage` still reports 0 accepted and all 15 V7 floors missing. The builder
still fails closed on the empty export.

## Preflight evidence (throwaway, not real data)

A throwaway store at `D:/tmp/small-model-fleet/phase-11-v7/first-three/_gatecheck`
was used only to exercise the gate code. It was deleted after the check. It
contained synthetic records with the same three shapes, **not** human
demonstrations and **not** approvals of real content.

For each of the three shapes:

- `submit` accepted the record and returned a 64-character content hash.
- `accept` with one approval failed with
  `needs_two_distinct_reviewer_identities`.
- Two distinct reviewer identities moved the state to `ready_to_accept`.
- `accept` succeeded and recorded `reviewers: ["bob", "carol"]`.
- `export` plus `verify --strict` passed.

This proves the paths work. It does not prove any content is true; only the
human author and reviewers can do that.

## Verification run (2026-11-26)

| Check | Result |
| --- | --- |
| `python tests/test_controlled_v7.py` | **PASS**, 120 `ok` checks, 0 failures |
| `python tools/controlled_v7.py --root data/controlled_v7 verify --strict` | `ok: true`, 3 scenarios, 0 submissions, 0 reviews, 0 accepted, 5 audit entries |
| `python tools/validate_controlled_v7.py --dir data/controlled_v7/export --bench-dir bench` | exit 1, `no valid controlled demonstrations`; the empty export still fails closed |
| Store counts after preparation | scenarios 3, submissions 0, reviews 0, accepted 0, rejections 0 |

Evidence logs: `D:/tmp/small-model-fleet/phase-11-v7/first-three/evidence/`.
The throwaway gate-check store was deleted. No demonstration, review, or
acceptance was written to `data/controlled_v7`.

## Execution order

1. Choose one packet. Read its scenario spec at the stored path and confirm the
   SHA-256 with `scenario-list`.
2. One human author writes the demonstration and submits it. The author keeps
   the `content_sha256` printed by `submit`.
3. Two different humans review the same content hash, independently. The author
   must not be either reviewer. The two reviewers must differ in both
   `reviewer_id` and `reviewer_identity`.
4. Only after two approving reviews: accept, status, coverage, export, strict
   verify.
5. Repeat for the other two packets. `export` is shared; serialize it or run it
   once after the last acceptance.

## Non-negotiables

- No model writes the messages. The author writes every message and attests to
  it in `provenance.author_attestation`.
- No synthetic trace may be submitted as a human demonstration.
- No invented reviewer identities. No one reviews their own demo. No one
  supplies both approvals under two IDs.
- Do not accept before two independent approvals pass.
- Do not edit a stored scenario, submission, review, or accepted file. Revise
  with a higher `demo_revision` and `supersedes`; rejections and old reviews
  remain.
- Do not weaken a floor, checklist, or validator to make a demo pass.
- One accepted demo does not make V7 buildable.
