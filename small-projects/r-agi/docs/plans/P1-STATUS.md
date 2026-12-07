# P1 — Advanced assistant core: completion record

Phase: **P1** (plan revision 2, §4.3, §5.1 and §8).
Repository: `D:\admin\code\projects\small-projects\r-agi`
Branch `feat/histyt-refinement`; P1 began on top of the uncommitted P0 work.
Status: **complete and verified**; P2 has not started.

Nothing was committed or pushed. All pre-existing uncommitted work was preserved;
nothing was reset, cleaned or reverted.

---

## 1. What was delivered

| Deliverable | Path | Notes |
| --- | --- | --- |
| Engine construction | `core/services.py` | `Services` dataclass + `Services.build()`, the pre-P1 construction order, unchanged |
| Routing table | `core/router.py` | 18 `Route` records, one handler each, `dispatch()`, `describe()` |
| Typed failures | `core/errors.py` | `FAILURES` table, `classify()`, `failure_reply()`, `RouteError` |
| Stage timing | `core/pipeline.py` | `TurnTimer`, injected clock, `mark()` / `stage()` / `timings()` |
| Thin brain | `core/brain.py` | 1,236 → 254 lines; orchestration, persistence, config, failure boundary |
| Feature flag | `config.py` | `FEATURES = {"router": True}` + `feature_flags()` persisted mirror |
| Parity corpus | `evaluation/datasets/parity.jsonl` | 135 cases, 177 utterances |
| Parity goldens | `evaluation/baselines/parity.json` | captured from the P0 chain **before** the rewrite |
| Parity suite | `evaluation/runner.py` | `run_parity`, `replay_parity`, `capture_parity`, `--capture-parity` |
| P1 baseline | `evaluation/baselines/p1.json` | 7 suites, recorded from a real run |
| Tests | `tests/test_router.py`, `test_services.py`, `test_errors.py`, `test_pipeline.py`, `test_parity_corpus.py` | 29 new tests |

Documentation refreshed: `docs/index/ARCHITECTURE.md` (dispatch section rewritten
as the route table, component table, failure mapping, extension seams, one-path
risk), `docs/architecture/DETERMINISM.md` (§4.1 refactor parity), `README.md`
(layout, request flow, 432 tests, evaluation commands), and the generated
`docs/index/*` files.

## 2. Gate results

| Gate (plan §8) | Result | Evidence |
| --- | --- | --- |
| Existing functionality preserved | **pass** | 432 tests pass (403 from P0 + 29 new) |
| Byte-identical parity before/after | **pass** | 135 cases / 177 turns, `identical = 1.0`, gate `min 1.0` |
| Precedence preserved | **pass** | `tests/test_router.py::test_route_order_is_the_documented_precedence` |
| No intent left unrouted | **pass** | 29 intents claimed once; `UNKNOWN` by design reaches `fallback` |
| Determinism unchanged | **pass** | determinism suite 12/12 |
| Brain measurably smaller | **pass** | 1,236 → 254 lines (−79 %); dispatch and commands moved out |
| Flag exists and is recorded | **pass** | `config.FEATURES["router"]`, mirrored to `preferences.feature.router` |
| Documentation agrees with code | **pass** | `python -m scripts.docs_index --check` |
| Ruff / compileall | **pass** | `All checks passed!`; `compileall` clean over 6 packages |

### Functional evaluation (P1)

```text
intent       pass cases=40  top1=1.0
knowledge    pass cases=94  leaks=0, top1=1.0, unknown_rejection=1.0
facts        pass cases=46  answer_correctness=1.0, refusal_correctness=1.0
math         pass cases=22  correctness=1.0, unsafe_accepted=0
semantics    pass cases=14  expectation_match=1.0
determinism  pass cases=12  identical=1.0
parity       pass cases=135 identical=1.0, utterances=177
verdict: pass
```

Baseline `evaluation/baselines/p1.json`, dataset version `2.0.p1`. The runner's
default `--baseline` is now `p1.json`; `p0.json` stays on disk for historical
comparison.

### Benchmark after the refactor (report only, never asserted)

```text
knowledge.resolve   p50  53.2 ms   p95  57.4 ms
facts.answer        p50   1.2 ms   p95   2.6 ms
intent.classify     p50   6.5 ms   p95   6.7 ms
semantics.parse     p50   0.4 ms   p95   6.4 ms
brain.respond       p50   4.6 ms   p95  45.2 ms
RSS 84.2 MB
```

`brain.respond` is unchanged within noise (P0: 4.7 / 44.9 ms). Two extra
`perf_counter` calls per turn are not measurable. The routing table is a tuple
scan of 18 `claims()` checks, so it does not add work proportional to input.

## 3. How parity was proven (and why the goldens are generated)

1. The corpus was authored first, covering every route, both paths through the
   semantic claim rule, ambiguity resolution, riddle state, memory, documents,
   commands, empty/invalid input and multi-turn follow-ups.
2. Goldens were captured from the **unmodified** P0 code:
   `python -m evaluation.runner --suite parity --capture-parity evaluation/baselines/parity.json`.
   They record text, kind, action, `persist`, whether an image was produced and
   the full metadata for all 177 turns.
3. The refactor ran; the suite replays the corpus on a fresh `Brain` (fresh
   database) per case and compares. Result: 135/135 identical.
4. `timings` is the single excluded metadata key, because P1 adds it.

This is the one dataset whose expected values are *generated* rather than
authored, by necessity: the claim being tested is "the reply did not change", so
the pre-change reply is the oracle. The file records its source, and
`tests/test_parity_corpus.py` + `docs/architecture/DETERMINISM.md` §4.1 both say
that regenerating it to silence a failure defeats the gate.

## 4. Findings

1. **The precedence rules existed only as branch order.** The chain never said
   *why* facts precede intents, and the file contained two `# -- riddles ---`
   headers because handlers had been appended where they fit. The route table now
   states the order once, and `describe()` exposes it as data.
2. **`Brain` was four objects in one.** Engine construction, dispatch, command
   registration and persistence lived in the same 1,236-line class. Splitting
   construction (`Services`) from routing (`Router`) left the brain with only
   orchestration and the failure boundary.
3. **A private helper was part of the test surface.** `tests/test_brain.py` called
   `brain._set_riddle(...)` to seed riddle state, which made moving riddle state
   into the router impossible without the update. `Router.set_riddle` /
   `clear_riddle` are now public methods, and the test calls
   `brain.router.set_riddle(...)`.
4. **One P0-era mutation pattern had to keep working.** A test replaces
   `brain.knowledge` with a two-entry engine. The brain's engine attributes are
   therefore read/write properties onto `Services`, so assignment still reaches
   the router, which reads `services` at call time.
5. **The parity harness had a latent bug that no case exercised.** Its document
   setup path called `Database.save_memory`, which does not exist (`add_memory`
   does). No parity case declares memory setup, so it never ran; the sibling test
   that used the same name failed immediately and both were corrected.

## 5. Deviations from the plan text

| Plan said | Delivered | Why |
| --- | --- | --- |
| Gate: "existing tests pass" | 432 pass (403 + 29) | additions, not replacements; the only edited P0 tests are listed below |
| `config.FEATURES["router"]` "default on only once parity is proven" | default `True`, persisted mirror written at startup | parity was proven before the flag's default mattered; the flag records the phase |
| Flag off ⇒ old behaviour | flag off logs a warning; routing stays on | there is no second dispatch chain in this build, and carrying one would mean two implementations drifting apart. Rollback = revert the commit |
| 120+ parity utterances | 135 cases / 177 utterances | route coverage drove the count, not the minimum |
| `TurnTimer` writes `meta["timings"]` | as specified, plus `route.<name>` per route | shows which route answered without adding a metadata key |

Edited P0 tests (2):

- `tests/test_brain.py`: `brain._set_riddle` → `brain.router.set_riddle` (see
  finding 3).
- `tests/test_evaluation_report.py`: dataset version asserted `"2.0.p0"`; it now
  reads `dataset_version` from the manifest, so a deliberate version bump no
  longer requires editing a test.

## 6. Not done in P1 (unchanged from the plan)

- No semantic or knowledge quality work: the datasets and gates are identical to
  P0 except for the parity additions. Retrieval scoring still touches all 200
  entries per resolve (~53 ms p50); P3 owns that.
- No confidence, trace or source population: `AssistantReply.sources`,
  `.trace` and `.confidence` remain at their P0 defaults. The timings hook is the
  only new diagnostic surface.
- No UI change. The router's `describe()` is not yet rendered anywhere; that was
  not part of P1's gate.
- No new feature flags beyond `router`. Later phases add their own entries and
  gate their code on them.

## 7. Resumable handoff

Command checklist for the next session:

```bash
python -m pytest -q                                  # expect 432 passed
python -m ruff check .
python -m compileall -q core engines features interface database evaluation scripts
python -m evaluation.runner --mode functional --suite all --check
python -m scripts.docs_index --check
```

Next phase is **P2 (semantic quality)**: it needs its own datasets, with the
holdouts frozen until the final evaluation, and it must leave the parity suite at
`identical = 1.0` — the router is now the single place where a new claim rule can
change which subsystem answers a turn.
