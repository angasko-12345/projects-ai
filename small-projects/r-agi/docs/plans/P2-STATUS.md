# P2 — Semantic quality datasets: completion record

Phase: **P2** (plan revision 2, §7 datasets and §8 gate).
Repository: `D:\admin\code\projects\small-projects\r-agi`
Branch `feat/histyt-refinement`; P2 began on top of the uncommitted P0 + P1 work.
Status: **datasets, holdouts and baseline complete and verified**; the measured
semantic-quality gap is recorded, not closed. P3 has not started.

Nothing was committed or pushed. All pre-existing uncommitted work was preserved;
nothing was reset, cleaned or reverted.

---

## 1. What was delivered

| Deliverable | Path | Notes |
| --- | --- | --- |
| Development corpus | `evaluation/datasets/semantic_quality.jsonl` | 73 authored conversations, every expectation cites its spec section |
| Frozen holdout | `evaluation/datasets/semantic_holdout.jsonl` | 40 conversations over different entities; hash-pinned, never run in development |
| Holdout mechanism | `evaluation/runner.py`, `evaluation/report.py` | `holdout: true` in the manifest, `held_out` suite status, `--include-holdout` / `--mode final`, verdict ignores unrun holdouts |
| Suite | `evaluation/runner.py` `run_semantic_quality` | gates on case, claim, operation and status accuracy plus refusal correctness |
| Baseline | `evaluation/baselines/p2.json` | 9 suites, recorded from a real run; runner default is now `p2.json` |
| Claim-policy fix | `core/semantics/pipeline.py` | a bare reference no longer forces a claim without an antecedent |
| Parity refresh | `evaluation/baselines/parity.json` | exactly one case (`parity.083`) re-recorded, provenance recorded in the file |
| Tests | `tests/test_holdout.py` | 10 tests: holdout mechanism, verdict interaction, dataset shape |
| Docs | `docs/architecture/SEMANTIC_CORE.md` §8/§11, `README.md`, this file | policy refinement, measured surface, holdout commands |

## 2. Gate results

| Gate (plan §8) | Result | Evidence |
| --- | --- | --- |
| Existing functionality preserved | **pass** | 442 tests pass (432 from P1 + 10 new) at the gate; 461 after the §8 follow-up (463 after P3) |
| Authored semantic dataset exists and is gated | **pass** | 73 cases, five gates, all at 1.0 |
| Holdout frozen and separate | **pass** | `holdout: true`, hash-pinned, `tests/test_holdout.py` |
| Holdout not measurable in development | **pass** | `semantic_holdout held cases=40 frozen holdout: not measured` |
| Baseline recorded | **pass** | `evaluation/baselines/p2.json`, dataset version `2.0.p2` |
| Parity still perfect | **pass** | 135 cases / 177 turns, `identical = 1.0` |
| Ruff / compileall / docs | **pass** | `All checks passed!`, compileall clean, `docs_index --check` current |

### Development suite (P2)

```text
semantic_quality pass cases=73  case_accuracy=1.0, claim_accuracy=1.0,
                                operation_accuracy=1.0, status_accuracy=1.0,
                                refusal_correctness=1.0
verdict: pass
```

### Holdout, first and only reading

```text
semantic_holdout fail cases=40  case_accuracy=0.8, claim_accuracy=0.842105,
                                operation_accuracy=0.73913,
                                status_accuracy=0.5625,
                                refusal_correctness=0.75
```

Eight of forty conversations failed. These numbers are now the recorded floor;
the holdout file was **not** edited after this run.

| Case | Category | What happened |
| --- | --- | --- |
| `semh.001` compare Spain and Italy | fact pre-emption | answered by the fact route, not the semantic layer |
| `semh.004` compare Uranus and Neptune | fact pre-emption | same |
| `semh.005` compare the Yangtze and the Danube | fact pre-emption | same |
| `semh.009` which country has the smallest population | fact pre-emption | fact route owns the superlative |
| `semh.040` Southern vs Arctic Ocean | fact pre-emption | same as 001 |
| `semh.010` which planet is the coldest | claim policy | single `RANK`, no resolved subject, `KNOWLEDGE` intent → declined → fallback |
| `semh.014` convert 150 pounds to kg | unit coverage | mass conversions unsupported → `missing_info` |
| `semh.020` compare Russia and Atlantica | **real defect** | "Atlantica" fuzzy-bound to *Atlantic Ocean*; the reply compared Russia with an ocean as if the name were known |

## 3. How the holdout works

- The manifest marks a suite `"holdout": true`. `run_suites` then returns a
  `SuiteResult(held_out=True)` with no metrics and no gate failures.
- `build_report` treats `held_out` as neither pass nor fail, so a development
  verdict is unaffected; `dataset_state` records `holdout: true` per suite in
  every report.
- `--include-holdout` (or `--mode final`) executes it and applies its gate.
- `tests/test_holdout.py` asserts all four behaviours, and that the mechanism —
  not the score — is what the unit suite protects.

```bash
# development: holdout reported, not measured
python -m evaluation.runner --suite all --check
# final pass: holdout measured and gated
python -m evaluation.runner --mode final --suite all --include-holdout
```

## 4. Findings

1. **A bare reference hijacked guarded intents (fixed).** `_forced` treated any
   pronoun mention as "adds something the old chain cannot", so
   `what time is it` was answered with *"I've lost track of what that refers
   to"* and `sorry about that` asked what "that" meant instead of apologising.
   `core/semantics/pipeline.py` now requires an antecedent
   (`state.subjects` or a subject resolved in the same frame). Pinned by
   `semq.041` and `semq.071`; parity caught the one golden that changed
   (`parity.083`), which was re-recorded with its reason in the file's `source`.
2. **`summarize the document` contradicts its own spec (recorded, not fixed).**
   `SEMANTIC_CORE.md` §8 lists `DOCUMENT_SUMMARY` as guarded, but the
   explicit-output-format rule forces a claim, so the semantic composer answers
   it instead of the documents route. Fixing it changes user-visible text, so it
   belongs to a deliberate decision, not to a dataset phase. `semq.044` pins the
   current behaviour; reverting the explicit-format rule would fail it, which is
   the point.
3. **Fact pre-emption dominates routing.** Twelve development cases and five
   holdout cases are answered by `FactEngine` before the semantic layer sees
   them (`compare Germany and France` is one). This is documented (ARCHITECTURE
   §4) and intentional, but it is the single biggest reason a naive reading of
   "the semantic layer handles comparisons" is wrong. Both corpora now assert it
   explicitly instead of treating it as a semantic miss.
4. **The holdout found a fabrication defect on its first run.**
   `compare Russia and Atlantica` produced:

   ```text
   **Russia vs Atlantic Ocean**
   | Metric | Russia | Atlantic Ocean |
   | Area | 17,098,246 km² | 106,460,000 km² |
   ```

   `Atlantica` was fuzzy-resolved to `Atlantic Ocean` and the comparison
   proceeded with status `ok`. `SEMANTIC_CORE.md` §7 promises that an entity
   outside the table "is named as unknown and the table size is stated"; this
   reply does neither. Left unfixed in P2 so the frozen reading stays honest; it
   is the first item for the semantic-quality work.
5. **Two quality gaps recorded, not bugs:** `which planet is the largest` and
   `which planet is the coldest` are declined by the claim policy and fall
   through to the fallback, while `which country has the largest population` is
   answered by the fact route. The fact table has no superlative over the planet
   kind.
6. **Mass conversions are outside the conversion table.** `convert 10 kg to
   pounds` and `convert 2 kg to grams` return `missing_info` with an honest
   refusal. Recorded as a limitation of the unit vocabulary.
7. **`summarize this chat` produces a clarification.** "this chat" is not
   recognised as the conversation (`detail == "conversation"`), so the
   demonstrative is treated as an unresolved reference. `conversation` phrasing
   (`summarize our conversation`) works.

## 5. Dataset corrections made during the phase

The development corpus was measured, inspected, and corrected before the gate
was recorded. Every correction replaced an expectation of mine that contradicted
the documented architecture (fact pre-emption, unit coverage, claim policy), not
code that contradicted the docs. The holdout was **not** corrected after its
first run, even where the same misconception appears (five cases), so its 0.80
is a true first reading rather than a tuned one.

## 6. Deviations from the plan text

| Plan said | Delivered | Why |
| --- | --- | --- |
| Freeze holdouts until final evaluation | holdout authored and hash-pinned in P2, first reading recorded | a frozen file with no reading cannot anchor later phases; the reading is recorded as-is and the file is not edited |
| Gate each phase on its own metrics | development suite gated at 1.0; holdout gate declared at 1.0 and **currently unmet** (0.80) | the holdout gate is a final-pass target; the P2 record states the gap instead of lowering the gate |
| Datasets only | one 2-line claim-policy fix | without it the documented claim-policy cases could not be asserted truthfully; parity proved the blast radius was one reply |
| 14-case `semantics` suite stays as the semantic gate | kept, plus 73-case `semantic_quality` + 40-case holdout | the old suite remains valid; the new one measures operations, statuses and claims |

## 7. Resumable handoff

```bash
python -m pytest -q                                  # expect 461 passed
python -m ruff check .
python -m compileall -q core engines features interface database evaluation scripts
python -m evaluation.runner --suite all --check      # holdout reported as held_out
python -m scripts.docs_index --check
```

## 8. Follow-up completed in the same phase

The three highest-value items above were implemented. Development corpus grew to
80 cases, and the test suite to 461.

### 8.1 Fabricated entity binding (finding 4) — fixed

`EntityIndex.fuzzy` now refuses a candidate when the queried word is the known
name plus extra trailing letters (`Atlantica` ≠ `Atlantic`, `Amazonia` ≠
`Amazon`, `Frances` ≠ `France`). Genuine typos do not extend the name, so
`Germny` and `Fance` still resolve. Pinned by
`tests/test_semantics_parser.py::test_a_longer_word_is_not_treated_as_a_misspelling`
and end-to-end by `semq.074`.

Frozen holdout, **second reading** (corpus unchanged, no expectation edited):

```text
semantic_holdout  case_accuracy=0.825  claim_accuracy=0.842105
                  operation_accuracy=0.73913  status_accuracy=0.625
                  refusal_correctness=1.0
```

`semh.020` now refuses and names *Atlantica*; refusal correctness went 0.75 →
1.0. The remaining seven failures are unchanged in nature: five assert that a
plain pair comparison is answered by the semantic layer (the fact route owns
it), one is `semh.010` (planet temperature), one is `semh.014` (mass units).

**Decision recorded, not taken:** five holdout cases encode an expectation that
cannot pass without removing fact pre-emption, which Part 18 lists as a
good behaviour. The corpus therefore has a practical ceiling of 35/40, and its
1.0 gate cannot be met. Re-authoring those five cases against the documented
contract is a dataset decision that must be taken **before** the next phase
starts, and was deliberately not taken after two readings of the same file.

### 8.2 Document summaries (finding 2) — fixed

The explicit-output-format rule no longer overrides a guarded intent
(`SemanticPipeline._forced(..., allow_format=False)` for guarded intents), so
`DOCUMENT_SUMMARY` reaches the documents handler and honours the citation
setting. `semq.044` was updated in the same change. Parity caught exactly the
two affected turns; `parity.068` and `parity.071` were re-recorded with the
reason in the golden file's provenance, and the capture was diffed to prove no
other case moved.

### 8.3 Superlatives over every kind (finding 5) — fixed

`engines/facts.py` now accepts both word orders (`what is the largest planet`,
`which planet is the largest`) and derives the kind nouns from the entities
instead of a hardcoded list, so a new kind of entity needs no parser change. A
kind with no explicit default metric falls back to a documented preference list
(`_AUTO_KEY_PREFERENCE`) that only uses attributes numeric for every member.

```text
which planet is the largest      -> Jupiter — 139,820 km
which mountain is the highest    -> Mount Everest — 8,848.86 m
which ocean is the deepest       -> Pacific Ocean — 4,280 m
which river is the longest       -> Nile — about 6,650 km
which country is the largest     -> Russia — 17,098,246 km²
which planet is the coldest      -> refused (no temperature attribute exists)
which organism is the oldest     -> refused (kind not in the table)
which religion is the largest    -> refused (kind not in the table)
```

`tests/test_facts.py` proves every kind in the table can be ranked and that an
untracked metric or kind is refused. New development cases `semq.075`–`semq.080`
pin the answered forms and the honest refusal.

Organisms, religions and continents are **not** in the curated table, so the
assistant names them as untracked instead of inventing values. Adding such a
kind is now a data change: register its entities and the ranking machinery picks
it up.

### 8.4 Still open

- Re-author the five contract-conflicting holdout cases (decision above).
- A single `RANK` with a `KNOWLEDGE` intent and no resolved subject is still
declined and falls through to the fallback (`semq.013`, `semq.080`).
- Mass conversions remain outside the unit vocabulary (`semq.018`, `semq.069`).
