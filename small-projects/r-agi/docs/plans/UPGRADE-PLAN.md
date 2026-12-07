# R-AGI upgrade plan — what comes after P3

A plan for the next stage of work, written against the measured state rather than
the original 2.0 wishlist. Each upgrade below carries a falsifiable gate, the files
it touches, its risk, and a rollback. Nothing here adds a dependency, a network
call, or an inference model.

## 0. Where the project actually stands

Measured at the end of P3 (`python -m evaluation.runner --suite all --check`):

| Area | State |
| --- | --- |
| Tests | 499 passing; ruff and compileall clean; generated docs checked by `docs_truth` |
| Suites | intent 1.0, knowledge 94 cases (top-1 1.0, 0 leaks), facts 1.0, math 1.0, semantics 1.0, determinism 1.0, parity 135 cases / 177 utterances identical, semantic quality 1.0 (5 metrics) |
| New in P3 | paraphrase 0.94 (47/50), adversarial 32/32 refused, 162 typed edges over 191 topics, validated JSON packs |
| Schema | `SCHEMA_VERSION = 1` — the migration framework exists, is tested, and has never been used |
| Context | process-local `ContextStore`; a restart loses pending follow-ups |
| Missing entirely | reasoning, feedback destination, adaptation, planner/skills, acquisition, trace UX |
| Frozen holdout | 0.825 case accuracy against a 1.0 gate — a corpus ceiling, documented, not met |

The honest reading: retrieval, routing and evaluation are strong; *derivation*,
*continuity* and *provenance UX* are absent. That is the order this plan follows.

## 1. Rules every upgrade obeys

1. **No new dependencies.** Standard library only; `requirements.txt` unchanged.
2. **No LLM, embeddings, vector store, cloud inference, telemetry.** Retrieval stays lexical.
3. **Deterministic.** Sorted iteration, no wall clock or randomness in an answer; the determinism suite stays at 1.0.
4. **No fabricated facts.** A missing fact is refused, never guessed; every source-backed answer is traceable.
5. **Nothing is replaced without evidence.** A replacement needs a failing measurement, a written comparison and a rollback.
6. **Gates are falsifiable and frozen before the work starts.** Datasets authored *before* tuning, holdout split untouched.
7. **Each upgrade ships:** code, tests, a suite or measured gate, regenerated docs, and an honest status note.

## 2. Tier 1 — finish P3's owned debt (small, unblocking)

### U1. Discriminative tie-break for near-miss retrieval

**Why.** The three paraphrase misses (kp.020 Tides/Pacific Ocean, kp.030
Hashing/Password security, kp.038 Neural networks/Human brain) all rank the right
topic second, within 5% of a *broader host* that shares body vocabulary. The
coverage guard then refuses. Tuning thresholds against 50 cases would be overfitting.

**What.** A curated specificity signal, not a slider:

* give each edge a *specificity* role so `uses`, `part_of`, `caused_by` and
  `narrower` say "the source is the general case of the target";
* when the top two candidates are within `SPECIFICITY_MARGIN` (10%) and one is the
  general case of the other, prefer the specific topic and say why in the answer's
  provenance line (`ranked over a broader topic: Password security`).

**Gate.** paraphrase ≥ 0.96 (48/50) with knowledge still 88/88 and 0 leaks, plus
**25 newly authored paraphrase cases held out** and scored once, so the rule is
proven to generalise rather than fit the existing 50.

**Files.** `engines/knowledge_graph.py` (edge roles), `engines/knowledge.py`
(tie-break), `evaluation/datasets/knowledge_paraphrase.jsonl`,
`knowledge_paraphrase_holdout.jsonl`. **Risk:** the tie-break fires on genuine
ambiguity → the ambiguity suite and the Alpha/Beta clarification tests must stay green.
**Rollback:** one boolean, `SPECIFICITY_TIEBREAK`.

### U2. Relationship answers in chat

**Why.** P3 built 162 curated edges with bounded traversal (`links()`,
`traverse()`), used only for browsing and the "Related topics" line. A user cannot
ask a relationship question. Traversal exists and is tested; it has no route.

**What.** A deterministic relation route for `what causes X`, `what does X cause`,
`what is X part of`, `how are X and Y connected`, `what is related to X`:

* match endpoints by exact key/alias only — never fuzzy — so it cannot invent an edge;
* `traverse()` at depth 2, sorted, capped, cycle-safe;
* render the path with relation names and provenance (`curated · knowledge_graph`);
* refuse plainly when no curated edge exists ("I have no curated relationship for that").

**Gate.** new `knowledge_relations.jsonl` (~30 cases): answer correctness ≥ 0.90,
**0 fabricated edges** (every returned edge asserted to exist in the table), refusal
1.0 on 10 relationship questions with no edge. Parity must stay identical or the
diff is explained turn by turn.

**Files.** `core/router.py`, `core/response_engine.py`, `engines/knowledge_graph.py`
(`path()`), dataset + runner suite. **Risk:** stealing a knowledge or facts answer →
route precedence asserted after the existing guards, with a regression list.

### U3. Pack import, override and rollback — the first real migration

**Why.** P3 loads packs from `data/knowledge/`, but there is no in-app import, no
override of a curated entry, and no removal. `SCHEMA_VERSION` is still 1, so the
migration framework has never been exercised on a real version.

**What.** Schema **v2**: `knowledge_overrides` (key, title, body, source, verification,
created_at, active) and `knowledge_pack_files` (path, hash, imported_at, entry_count).

* import a pack file from the Knowledge page, previewed as a diff before it lands;
* disable a pack or an override → the curated answer returns;
* override a curated entry → answer shows `override · <source>`; the curated body is kept in the row for rollback.

**Gate.** v1→v2 migration tests on a v1 fixture including a failed-migration rollback;
override applies to an answer and removal restores it **byte-identically**; disabling a
pack restores the count; docs regenerated.

**Files.** `database/migrations.py`, `database/database.py`, `engines/knowledge_packs.py`,
`core/services.py`, `interface/knowledge.py`, new tests. **Risk:** a bad migration on a
user's DB → backup-before-apply is already mandated and tested; add a v1 fixture test.

## 3. Tier 2 — continuity (cheap, high user-visible value)

### U4. Persistent conversation context (schema v3)

**Why.** Context is process-local: closing the app loses "any more?", the pending
clarification and the last topic. This is the most visible gap in daily use.

**What.** Snapshot `ConversationContext` to SQLite per conversation: recent turns
(bounded), pending question and choices, last topic, seen topics, active document.
Redact with the existing `is_sensitive` check before writing. Restore lazily on open.

**Gate.** Restart test: a clarification asked before restart is answerable after;
"any more?" continues the previous topic; parity and determinism unchanged; a
sensitive snapshot writes nothing.

### U5. A destination for "that's wrong" (schema v4)

**Why.** There is nowhere for a correction to go, so the same mistake repeats forever
and no future adaptation has data to work from.

**What.** Record a feedback row (conversation, turn, question, answer kind, intended
topic if offered, verdict, note, timestamp). **Writes only — changes no answer.**
A review list in the Knowledge page grouping repeats by topic.

**Gate.** Rows written for all three verdict kinds; answers byte-identical before and
after; sensitive text refused; no answer path reads feedback (asserted by test).

## 4. Tier 3 — capability (the real jump)

### U6. Reasoning engine (P4)

**Why.** Every other subsystem answers one hop: a fact lookup, a curated topic, a
document passage. Nothing combines them. This is the largest capability gain on the list.

**What.** `engines/reasoning/`: facts + graph as premises, unification over typed
slots, bounded forward chaining (`max_iterations`, `max_facts`, cycle set), numeric
aggregation over `FactEngine` (counts, sums, extremes), contradiction reporting, and an
explanation trace (rule, premises, conclusion) rendered as a citation block.

**Gate.** ≥ 50 benchmarks with ≥ 0.95 derivation correctness, **0 unsound conclusions**
against a curated forbidden list, caps proven by a truncation test, and
facts/math/knowledge/parity gates unchanged. Every answer cites its premises.

**Risk.** Combinatorial blow-up and confident nonsense — the forbidden list is the
guard, plus `truncated` surfaced in the answer, never hidden.

### U7. Planning and skills (P7)

**What.** A read-only planner producing a task graph, four skills (compare two entities,
summarise a document set, build a study checklist, plan a multi-step calculation), a
confirmation gate before any write, compensation on cancel, and a Tasks page.

**Gate.** planning suite ≥ 0.90; 0 unconfirmed side effects (asserted by intercepting the
DB); cancel and compensation proven; determinism 1.0.

### U8. Local knowledge acquisition (P8)

**What.** Allow-listed folder scan → candidate extraction → dedupe key → review queue →
approve into knowledge with provenance → rollback by run id. Local files only, no network,
sensitive-content scan, dry-run that writes nothing.

**Gate.** acquisition suite; re-run adds 0 rows; rollback restores exactly; dry-run writes
nothing; the no-socket test still passes.

### U9. Bounded adaptation (P6)

**What.** Weights over documented ranking knobs with a ±20% clamp, audit rows with the
reason and the report id, apply only when a gate passes, exact rollback, reset to 1.0,
`/adapt` command. Never described as "learning" (grep test).

**Gate.** clamps enforced; an injected regression is refused; rollback exact; reset 1.0;
vocabulary test passes.

## 5. Tier 4 — quality and operations

### U10. Provenance and trace UX (P9)

Source blocks, reasoning traces, feedback buttons on answers, a StyleProfile wrapper with
deterministic output, and an accessibility pass (focus order, labels, contrast). Gate:
trace fidelity test (every rendered premise is a real premise), style determinism, manual
accessibility checklist recorded in the status doc.

### U11. Evaluation hardening (P10)

* CI gate on `evaluation.runner --suite all --check` as the single pass/fail signal;
* one baseline per phase, compared against `DEFAULT_BASELINE` rather than overwritten;
* holdout rotation: freeze a new unseen set, retire the old one to dev, and **decide the
  holdout gate from evidence** — the current 0.825 against 1.0 is a corpus ceiling, not a
  quality claim, and should be restated honestly rather than left as a permanently failing gate;
* reproducibility block: commit, dirty flag, tree hash, dataset hashes, environment, seed,
  per-suite results, determinism check.

### U12. Measured performance budgets

Cold start, per-turn latency (p50/p95), index build time and DB write cost recorded by
`evaluation/benchmark.py` and compared against the previous run. Budgets live only in the
benchmark path — unit tests stay free of wall-clock assertions. Gate: no regression beyond
the recorded budget on the reference machine, with the machine documented.

### U13. Knowledge operations

A pack authoring guide plus a machine-checked JSON schema document, a decision log with one
short entry per upgrade (what changed, why, measured evidence), and a "knowledge health"
section in the audit: topics with no edges, edges whose endpoints are stale, tags used once.

## 6. Recommended sequence

```text
U1 tie-break ──> U2 relationship route ──> U3 packs/overrides (schema v2)
                                                   │
U4 context persistence (v3) ──> U5 feedback (v4) ──┤
                                                   ▼
                                    U6 reasoning (biggest gain)
                                                   │
                        ┌──────────────────────────┼───────────────────┐
                        ▼                          ▼                   ▼
                   U7 planning                U8 acquisition      U9 adaptation
                        └──────────────────────────┼───────────────────┘
                                                   ▼
                              U10 trace UX ──> U11 eval hardening ──> U12 perf
                                                   │
                                                   ▼
                                              U13 knowledge ops (continuous)
```

Start with U1–U3: they are small, they close P3's documented gaps, and U3 is the first
exercise of the migration framework that everything from U4 onward depends on.

## 7. Explicitly not planned

Embeddings, vector databases, LLM text generation, web fetching or crawling, a plugin
marketplace, automatic code or rule rewriting, multi-user accounts, a web or mobile port,
and speech changes. Each conflicts with a constraint in §1 and would break either the
determinism suite or the offline contract.

## 8. Definition of done (every upgrade)

1. Code with docstrings; no new dependency; no network path.
2. Tests for the new behaviour and for its refusals.
3. The suite or gate measured and recorded in a status doc, with the actual numbers.
4. Parity and determinism re-run; any changed golden turn diffed and explained.
5. Docs regenerated (`scripts.docs_index --write` then `--check`).
6. `pytest -q`, `ruff check .`, `compileall` clean.
7. Known limitations written down, including what was *not* attempted.
