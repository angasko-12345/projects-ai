# P0 — Foundations and architectural safety: completion record

Phase: **P0** (plan revision 2, §3 and §8).
Repository: `D:\admin\code\projects\small-projects\r-agi`
Branch `feat/histyt-refinement`, base commit `397b36d333fdc8e7928f85fb137240448e7188dc`.
Status: **complete and verified**; P1 has not started.

Nothing was committed or pushed. All pre-existing uncommitted work was preserved;
nothing was reset, cleaned or reverted.

---

## 1. What was delivered

| Deliverable | Path | Notes |
| --- | --- | --- |
| Canonical answer contract | `core/answer.py` | stdlib-only leaf: `AssistantReply`, `SourceRef`, `TraceStep` |
| Compatibility re-exports | `core/brain.py`, `core/semantics/types.py` | one definition each; existing imports unchanged |
| Import-graph guard | `tests/test_import_graph.py` | AST + cold-start subprocess checks, no cycles |
| Migration framework | `database/migrations.py` | versioned, per-migration transactions, history, backups |
| Schema owner | `database/database.py` | `_initialise` now calls `migrate`, inline DDL removed |
| Migration tests | `tests/test_migrations.py` | fresh, v1 upgrade, failure, ordering, concurrency, backup |
| Evaluation package | `evaluation/{runner,benchmark,metrics,report}.py` | functional vs performance separation |
| Datasets + manifest | `evaluation/datasets/` | 6 suites, 228 cases, hashed and versioned |
| P0 baseline | `evaluation/baselines/p0.json` | recorded from a real run |
| Offline guard | `tests/test_no_network.py` | no network, inference or vector-store imports |
| Docs generator | `scripts/docs_index.py` | regenerates five index files from measured code |
| Docs truth guard | `tests/test_docs_truth.py` | generated docs must equal a fresh generation |
| Determinism fix | `core/personality.py`, `engines/conversation.py`, `engines/knowledge.py` | seeded selection replaces `Random(None)` |
| Determinism note | `docs/architecture/DETERMINISM.md` | the rule, the seed, what is exempt |

Documentation refreshed: `docs/index/CODEBASE_INDEX.{md,json}`, `SYMBOL_INDEX.md`,
`DEPENDENCY_MAP.md`, `TEST_INDEX.md`, `KNOWLEDGE_SYSTEM_AUDIT.md` (all generated),
`docs/index/ARCHITECTURE.md` (hand-updated for `answer.py`, migrations and
`evaluation/`), `README.md` (counts, layout, evaluation commands).

## 2. Measured baseline, re-verified before the work started

```text
git rev-parse HEAD        → 397b36d333fdc8e7928f85fb137240448e7188dc
git status --porcelain    → 43 entries (13 modified, 30 untracked)
python --version          → Python 3.14.7
python -m pytest -q       → 351 passed
python -m ruff check .    → All checks passed
compileall (5 packages)   → clean
knowledge entries 200 · fact entities 50 · intents 30 · commands 13
semantic modules 11 (3,672 lines)
```

Every figure matched the plan except `core/semantics` line count (3,672 vs the
estimated 3,680) — the code is the source of truth, and the generated index now
reports the real number.

## 3. Gate results

| Gate (plan §8) | Result | Evidence |
| --- | --- | --- |
| Existing functionality preserved | **pass** | 403 tests pass (351 baseline + 52 new) |
| Migrations work on fresh and v1 databases | **pass** | `tests/test_migrations.py` (11 tests) + real-data rehearsal below |
| No existing user data lost | **pass** | rehearsal kept 1 conversation, 1 document, 6 preferences |
| Answer imports remain compatible | **pass** | `from core.brain import AssistantReply` is the `core.answer` object |
| No circular imports | **pass** | cold-start imports clean; no cycles among project modules |
| Evaluation produces valid reproducibility reports | **pass** | report contains every §7.6 field; fingerprint stable across runs |
| Documentation agrees with measured code | **pass** | `python -m scripts.docs_index --check` |
| Ruff / compileall | **pass** | `All checks passed!`, compileall clean |

### Functional evaluation (P0)

```text
intent       pass cases=40  top1=1.0
knowledge    pass cases=94  top1=1.0, unknown_rejection=1.0, leaks=0
facts        pass cases=46  answer_correctness=1.0, refusal_correctness=1.0
math         pass cases=22  correctness=1.0, unsafe_accepted=0
semantics    pass cases=14  expectation_match=1.0
determinism  pass cases=12  identical=1.0
verdict: pass
```

Report fingerprint `bed4f46f82195a2a…`, dataset version `2.0.p0`.

### Benchmark (report only, never asserted)

```text
knowledge.resolve   p50  52.9 ms   p95  57.3 ms
facts.answer        p50   1.2 ms   p95   2.6 ms
intent.classify     p50   6.3 ms   p95   6.6 ms
semantics.parse     p50   0.4 ms   p95   6.1 ms
brain.respond       p50   4.7 ms   p95  44.9 ms
RSS 84.3 MB
```

`knowledge.resolve` scoring every one of 200 entries per call is the clear
retrieval hot spot; P3's inverted index is the planned fix, so it is recorded
here rather than optimised in P0.

### Real database rehearsal

A copy of `data/r_agi.sqlite3` (733 KB, the live user database, schema v1) was
opened by the new `Database`. Result: `r_agi.before-v1.bak` written and verified
(integrity check + row counts), all tables and rows preserved, version mirror
unchanged at `1`. The live file was not modified by this rehearsal.

## 4. Findings that changed the plan of record

1. **Determinism was claimed but not delivered.** `Personality`,
   `ConversationEngine` and `KnowledgeEngine.random_fact` used
   `random.Random(None)`, i.e. system entropy, so greetings, jokes, riddles and
   "a random fact" differed between two identical sessions. Fixed by seeding all
   three from `core.personality.DEFAULT_SEED`. Without the P0 determinism suite
   this would have gone unnoticed until P9.
2. **`Database._initialise` wrote DDL with `executescript`.** `executescript`
   issues an implicit `COMMIT` before running, which would silently defeat any
   attempt to wrap a migration in a transaction. The new migrations never use it;
   statements run individually inside an explicit `BEGIN IMMEDIATE`.
3. **The stored `schema_version` preference was ignored on read.** It is now a
   mirror of `schema_migrations`, written by the migrator.
4. **`SourceRef` had two definitions.** `core/semantics/types.py` now re-exports
   the single definition from `core/answer.py`.

## 5. Deviations from the plan text

| Plan said | Delivered | Why |
| --- | --- | --- |
| Gate: "351 tests pass" | 403 tests pass | 351 remains the floor; 52 were added by P0 itself |
| `tests/test_no_network.py` under §3.1 | added in P0, not P3 | cheap, and it guards every later phase |
| Knowledge dataset in `evaluation/datasets/` | manifest points at `tests/data/knowledge_eval.json` | one authored copy instead of two that can drift |
| `--baseline` default unset | defaults to `evaluation/baselines/p0.json` when present | makes `--check` meaningful without arguments |

## 6. Not done in P0 (unchanged from the plan)

- No feature flags yet (`config.FEATURES` arrives with the router in P1). The
  report's `config.flags` is an empty object until then, resolved dynamically.
- No schema v2–v6 tables. Only the v1 baseline migration exists; later phases
  append to the registry, which already refuses gaps and out-of-order versions.
- P1 orchestration (`Services`, `Router`, `TurnTimer`) is untouched:
  `Brain._dispatch` is still the single dispatch chain.
- `docs/index/ARCHITECTURE.md` remains hand-written on purpose; only the
  mechanical index files are generated.

## 7. Resumable handoff

Command checklist for the next session:

```bash
python -m pytest -q                                  # expect 403 passed
python -m ruff check .
python -m compileall -q core engines features interface database evaluation scripts
python -m evaluation.runner --mode functional --suite all --check
python -m scripts.docs_index --check
```

Next phase is **P1 (advanced assistant core)** behind the `router` flag:

1. `core/services.py` — injectable `Services` container; move engine
   construction out of `Brain.__init__` without changing construction order.
2. `core/router.py` + `core/errors.py` — explicit routes preserving the current
   precedence: pending clarification → active riddle → fact interception →
   semantic claim → commands → social → mathematics → documents → knowledge →
   diagnostics → follow-ups → fallback.
3. `core/pipeline.py` — `TurnTimer` writing diagnostic `meta["timings"]`
   (measured, never asserted in tests).
4. `config.FEATURES["router"]` with a persisted mirror, default on only once
   parity is proven.
5. Parity corpus: at least 120 utterances whose replies must be byte-identical
   before and after the refactor (new `evaluation/datasets/parity.jsonl`).
6. Regenerate `docs/index`, update the baseline to `p1.json`.
