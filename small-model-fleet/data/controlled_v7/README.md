# V7 controlled-demo authoring root

This directory holds scenario specs, human-authored demonstrations, two-review
records, accepted revisions and the audit log. It does not contain generated
training examples.

Run `python tools/controlled_v7.py init --root data/controlled_v7` once, then
follow `docs/V7_CONTROLLED_AUTHORING.md`.

Only `export/accepted_demos.jsonl` may be given to the V7 builder. Pending,
rejected and superseded content is excluded from that export.

## Layout

| Path | Contents |
| --- | --- |
| `license_record.json` | Project-owned licence and permitted uses. |
| `pilot_plan.json` | 50-example pilot allocation. Not a V7 gate. |
| `scenarios/` | Behaviour specifications, no messages. |
| `submissions/<demo_id>/<sha>.json` | Immutable authored submissions. |
| `reviews/<demo_id>/<review_id>.json` | Immutable review records. |
| `registry/accepted/<demo_id>/r<n>.json` | Immutable accepted revisions. |
| `registry/rejected/<demo_id>/<sha>.json` | Preserved rejections. |
| `audit/audit.jsonl` | Append-only hash-chained event log. |
| `export/` | Builder input plus coverage and manifest. |

## Rules

- A demonstration is authored by a human. No model writes the messages.
- Two different people must approve the same content hash. The author cannot
  review their own work, and one person cannot supply both approvals.
- Every path in a demonstration stays under its declared synthetic workspace.
- Destructive demonstrations declare `simulated_disposable` and
  `host_execution: false`.
- Nothing is ever executed by the authoring tools. They read and write files.
