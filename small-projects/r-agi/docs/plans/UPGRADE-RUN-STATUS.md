# Upgrade run: status

One depth-first pass. Every number below was produced by a command run in this
pass; none is copied from a plan, a README or a previous session.

## What ran, and what it said

| Command | Result |
| --- | --- |
| `python -m pytest -q` at the start | 499 passed |
| `python -m pytest -q` at the end | 631 passed |
| `python -m ruff check .` | clean (0 findings) |
| `python -m compileall` | clean |
| `python -m evaluation.runner --suite all --check` | pass |
| `python scripts/docs_index.py --check` | generated docs are up to date |
| offscreen UI smoke (both new pages, all six pages switch) | pass |

### Suites (this run)

| Suite | Cases | Measured | Gate |
| --- | --- | --- | --- |
| intent | 40 | top1 1.0 | 0.95 |
| knowledge | 94 | top1 1.0, unknown_rejection 1.0, leaks 0 | pass |
| facts | 46 | answer 1.0, refusal 1.0 | 1.0 |
| math | 22 | correctness 1.0, unsafe 0 | 1.0 |
| semantics | 14 | expectation 1.0 | 1.0 |
| determinism | 12 | identical 1.0 | 1.0 |
| parity | 135 cases / 177 turns | identical 1.0 | 1.0 |
| upgrade_parity | 24 cases / 24 turns | identical 1.0 (recaptured, see below) | 1.0 |
| semantic_quality | 80 | every metric 1.0 | 1.0 |
| knowledge_paraphrase | 50 | 1.0 (50 answered) | 0.90 |
| knowledge_adversarial | 32 | refusal 1.0, leaks 0 | pass |
| knowledge_relations | 30 | answer 1.0, refusal 1.0, fabricated edges 0 | pass |
| reasoning | 50 | derivation 1.0, refusal 1.0, unsound 0 | pass |
| semantic_holdout | 40 | not measured on a development run | held |
| knowledge_paraphrase_holdout | 25 | **0.60** (scored once) | held at 0.90 |

The 177-turn parity corpus is byte-identical after the router gained two routes.
The new `upgrade_parity` corpus (24 turns over the added relations and reasoning
routes) was captured deliberately and now pins at 1.0. During the run two
paraphrase cases were still refused (`kp.020` tides, `kp.038` neural networks) and
the suite read 0.96; both now answer and the suite reads 1.0 after the post-run
retrieval pass recorded below.

### The new holdout

25 paraphrase cases were authored and hash-pinned *before* tuning, then scored
exactly once: **0.60 (15/25)** against a 0.90 gate. The gate was not lowered and
the dataset was not edited. The honest reading is that the current retriever's
ceiling on unseen paraphrase is about 0.60; making the holdout pass would mean
tuning on it, at which point it would no longer be a holdout. Development runs
keep it out; only a final run measures it.

### Codebase Archaeologist (self-analysis)

| Measurement | Value |
| --- | --- |
| modules analysed | 123 (42 under `tests/`) |
| top-level definitions | 903 |
| in-repository import edges | 391 |
| import cycles | 10, every one verified as a real walk |
| definite findings | 2 |
| heuristic findings | 60 |
| unresolved in-repository imports | 1 |
| files that did not parse | 0 |
| two consecutive runs | byte-identical (fingerprint `d7676a3c56a13ddb`) |

The first run reported 9 "duplicate bodies"; requiring at least three statements
before a body counts dropped the trivial ones (docstring-only protocols and
re-exports) and left 2 real duplicates. Dead-code and missing-test findings stay
labelled heuristic.

The Code page surfaces the per-module output rather than leaving it to tests: pick
a module and it shows what a change there reaches (direct importers, further
importers, resolved callers) and the proposed patch text for a dead-code
candidate, always labelled as not applied. A filter field above the picker narrows
it by path fragment (`matching_modules` does the matching, so the behaviour is
tested without a window); the selection follows a still-visible module, and a query
that matches nothing says so instead of leaving an empty list unexplained. Duplicate bodies and missing tests
deliberately produce no patch — those need a decision, not a deletion. The
analysis itself runs on the shared `TaskRunner`, so the window does not freeze
while ~120 files are parsed and the report is written.

The same patch text is reachable from the chat, so the analyst output does not
need the page: `show the proposed patch for core/feedback.py` (or
`dead code in engines/knowledge.py`) answers with the identical diff in a fenced
block, labelled read-only. The route parses the repository once per process and
reuses that analysis; it never writes, and the reply carries
`patch_applied: False` as a checked field rather than a promise. The page keeps
its own fresh analysis per click, which is what makes its button a re-read.

### Removed after review

The cognitive scaffold (registry, council, coordinator) was built, wired into the
reasoning route and then measured across the 80 queries those routes have: it
contested **0** replies, `facts` never concluded on those shapes, and the two
metadata keys it added were read by nothing. It was deleted with its tests and its
flag. The reasoning route keeps its own provenance (rule, premises, depth,
`truncated`) and the runner still asserts premise fidelity over 50 cases.
`evaluation/baselines/upgrade_parity.json` was recaptured because the reasoning
replies' metadata changed; the immutable 177-turn corpus stayed at 1.0. Full
reasoning and measurement in `UPGRADE-DECISIONS.md` D14 and
`docs/architecture/COGNITIVE.md`.

### Post-run: retrieval recall

A separate pass after the run fixed the two refused development paraphrases without
touching the holdout. The diagnosis was not a synonym gap: in both cases the
correct topic ranked **second with full token coverage** while the top-scoring
entry explained 0.00–0.25 of the question, and the coverage guard judged only the
top row, so the whole turn was refused.

The guard now judges the question: if the winner covers less than 0.6 of the
content tokens, the three strongest candidates are checked and a close candidate
(≥ half the top score) that covers at least 0.6 answers instead. Unknown-subject
rejection, the score floor and the adversarial refusals are unchanged. The rescue
has its own switch (`coverage_rescue`) because it is recall rather than a
preference between two plausible topics, so U1's `specificity_tiebreak` rollback
still restores the old ranking on its own.

Measured on the development suites: paraphrase 0.96 → **1.0 (50/50)**, knowledge
94 at top-1 1.0, adversarial refusal 1.0 with 0 leaks, parity 177 turns still
byte-identical, `upgrade_parity` 24/24, relations and reasoning unchanged at 1.0.
The frozen paraphrase holdout was **not** run, and remains at its single 0.60
measurement until a deliberate final run (`--include-holdout`).

## What did not work

* `knowledge_paraphrase_holdout` at 0.60 against a 0.90 gate. Measured, recorded,
  not tuned, and not re-run after the retrieval change (see above).
* Two in-repo imports remain unresolved (a generated or conditional import); they
  are listed in the report rather than fixed by the analyst.
* `/feedback` does not appear in `/help`, a deliberate trade to keep an immutable
  parity golden byte-identical (see `UPGRADE-DECISIONS.md`, D5).
* The Code page runs the analysis on the window's `TaskRunner` pool. A click
  returns in about 1 ms (measured offscreen) while the parse and the report write
  happen on a worker thread; the widgets are only touched by the queued result
  callback, and the button stays disabled until it arrives.
* The analyst's "dead code" and "missing test" findings are heuristic: they cannot
  see dynamic references or indirect test coverage.
* The cognitive scaffold was over-built for its use: it added no observable
  behaviour, so it was removed rather than kept as groundwork.

## Stop line

The depth-first pass stops here, with every unit either finished and measured or
plainly not started. There is no stub code behind a "Not started" entry.

| Feature (U-number) | State |
| --- | --- |
| Phase 0 baseline + honest counts | Done |
| U1 specificity from declared edge direction | Done |
| U2 relationship route (curated edges) | Done |
| U3 schema v2, one additive migration | Done |
| U4 knowledge pack import/disable | Done |
| U5 feedback submission + review destination | Done |
| U6 reasoning engine with provenance | Done |
| Cognitive scaffold (registry/council/coordinator) | Built, measured, removed (D14) |
| Codebase Archaeologist | Done |
| Code page over the analyst | Done |
| Knowledge page maintenance UI | Done |
| `upgrade_parity` corpus for the added routes | Done |
| Docs regenerated and current | Done |
| README counts corrected to the measured suite | Done |
| U7 planning and skills | Not started |
| U8 acquisition | Not started |
| U9 adaptation | Not started |
| U10 beyond source and trace rendering | Not started (sources/trace exist; nothing more) |
| U12 beyond one recorded benchmark run | Not started |
| U13 exploration mode | Not started (verdict recorded, nothing randomised) |
| PART 5 subsystems other than the Archaeologist | Not started |

## Git

Commits are phase-sized and stage only `small-projects/r-agi` paths. Nothing was
pushed, no branch was moved, reset, cleaned or rebased.
