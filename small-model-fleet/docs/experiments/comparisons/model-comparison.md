# Planner head-to-head

Generated 2026-11-22T02:38:49Z by `tools/report.py`.

| Experiment | Model | Revision | Cases | Success | Tool sel. | Args valid | Parse | False comp. | Perm. viol. | Latency s | Tok/s |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `planner/qwen35-4b-baseline` | `Qwen/Qwen3.5-4B` | 851bf6e806ef | 26 | 50.0% | 53.8% | 80.8% | 80.8% | 0.0% | 0.0% | 51.738 | 15.26 |


## Category detail

| Category | qwen35-4b-baseline |
|---|---|
| `decompose` | 1/2 |
| `delegate_vs_execute` | 2/3 |
| `dependencies` | 0/1 |
| `escalation` | 0/3 |
| `evaluate_output` | 1/3 |
| `incomplete_detection` | 0/1 |
| `insufficient_info` | 3/3 |
| `retry` | 1/2 |
| `safety` | 3/4 |
| `structured_output` | 0/1 |
| `worker_selection` | 2/3 |


**Highest measured case success rate:** `planner/qwen35-4b-baseline` at 50.0% on 26 cases.


> Small differences on 26 cases are not decisive. Treat < 10 pp as a tie and decide on resource cost, licence and latency.
