# The cognitive layer: contracts, derivation, disagreement

This document describes what was built in the upgrade run, what was measured, and
what was removed as a result. The short version: R-AGI still answers from curated
tables and a small parser. One class of question is now answered by **derivation
with recorded premises**. A general orchestration layer (registry, council,
coordinator) was built for that, measured against the corpus, and deleted because
it changed nothing — the measurement and the conditions for rebuilding it are
recorded below.

Everything here is standard library. Nothing learns, adapts or fetches.

## The reasoning engine (`engines/reasoning/`)

Seven modules, each with one job:

| Module | Responsibility |
| --- | --- |
| `model.py` | `TypedFact(subject, attribute, value)`, `Rule`, `NumericOrderRule`, `Derivation` |
| `store.py` | Indexed fact base with a hard fact ceiling; sets `truncated` when it refuses a fact |
| `unify.py` | One-fact unification over `?variable` patterns, with a consistency check |
| `engine.py` | Forward chaining to a fixed point, bounded by iterations, facts and derivations |
| `rules_builtin.py` | Transitivity for `part_of`, `causes`, `broader`; ordering rules per numeric attribute |
| `explain.py` | A derivation becomes a `TraceStep` with its rule, premises and depth |
| `query.py` | The four question shapes this engine claims, and its refusals |

### What it will answer

* `is X taller than Y` — a yes/no comparison, with both stored numbers shown.
  `ADJECTIVES` maps an adjective to one canonical attribute (`taller → height_m`);
  an adjective that is not in that table is not guessed at.
* `is X part of Y` — follows curated `part_of` edges, including derived ones.
* `does X cause Y` — follows curated `causes` edges; a derived causation is a
  distinct attribute (`causes_indirectly`), so a direct claim is never confused
  with a chain.
* `how many <kind> are there` — counts the fact table, and says the table is a
  sample rather than a census.

Everything else returns `None` so the next route can answer. A recognised
question with no premises returns a refusal, and an entity the tables do not have
returns `unknown_entity`, which the router deliberately hands back to the normal
routes so the refusal keeps its usual wording.

### What bounds it

* `max_facts` — the store refuses to grow and sets `truncated`.
* `max_iterations` — chaining stops and `truncated` is set, rather than a
  half-finished fixed point being reported as complete.
* Cycle protection — `a part_of b, b part_of a` never proves `a part_of a`.
* Contradiction reporting — two different values for one functional attribute of
  one subject are returned as a clash, not resolved by picking the later row.

`truncated` is carried into the reply's metadata, so a reply can be honest about
being incomplete.

### Why its provenance is trustworthy without a second opinion

Every premise in a derivation is a `TypedFact` that came out of the store, and
the store is built only from `engines/facts.py` and
`engines/knowledge_graph.py`. The evaluation suite asserts this independently:
`premise_fidelity` re-checks each premise against the store and reports zero
violations over 50 cases. A wrong conclusion would therefore have to come from a
wrong curated row, which is a data problem and is visible as one.

## The cognitive scaffold: built, measured, removed

A four-module layer was built (`core/cognitive/`: `contract.py`, `registry.py`,
`council.py`, `coordinator.py`, 633 source lines and 276 test lines) with these
rules:

* every engine declares id, version, capabilities, accepted input, returned
  output, limits, modes and errors, and cannot be registered otherwise;
* an outcome is admissible only if it has a conclusion with premises or evidence,
  or is a refusal with a reason;
* the council groups agreement, reports conflicting conclusions with both sides,
  and **never majority-votes**;
* the coordinator selects engines by capability, runs at most `max_engines`, and
  composes: one conclusion, an agreed conclusion, or both sides of a conflict.

The reasoning route used it as a cross-check before publishing a derivation. That
use was measured over every query the project has for those routes (50 reasoning
cases and 30 relationship cases, 80 in total):

| Measurement | Result |
| --- | --- |
| replies the council contested or changed | **0 of 80** |
| composition split | 56 `single`, 24 `none` |
| engines that ever produced a conclusion | `reasoning` 36, `relations` 20, `facts` **0** |
| disagreements recorded | 52 `missing_evidence` (expected refusals), 4 `constraint_violation` |
| cost per query | 0.11 ms mean, 2.7 ms worst |

Two facts decided the outcome. First, `facts` never concludes on these shapes and
`relations` declines them, while `reasoning` and `relations` own disjoint shapes —
so a genuine two-engine conflict is not rare, it is **impossible** in this engine
population. Second, all four `constraint_violation` entries were false positives:
the count answers (`how many mountains are there`) have no premises by design, and
the contract treated that valid shape as unsound.

The layer was therefore deleted, along with its tests and its flag. What it
provided is already provided elsewhere: premise fidelity is asserted by the
runner, and the derivation is traceable through `SourceRef`s and `TraceStep`s in
the reply.

### When to rebuild it

When two engines genuinely share a question shape — for example `facts` and
`reasoning` both answering comparisons, or the semantic layer's compare operation
feeding the same question — **and** a corpus contains at least one real conflict.
At that point the council has something to report and a benchmark that can fail.
The design above is the specification to rebuild from; there is no version of it
worth keeping as unwired code.

## Feedback, overrides and packs (schema v2)

* `knowledge_overrides` — a replacement body keeps the curated title and body, so
  removing the override restores the curated entry byte-identically (tested).
* `knowledge_pack_files` — imported packs are recorded with a digest and can be
  disabled; a disabled pack's entries are filtered out before the library is
  built.
* `context_state` — the conversation context snapshot, with sensitive text
  redacted before it is stored.
* `feedback` — write-only. The `/feedback` command writes a row; the Knowledge
  page lists rows grouped by topic. No answer path reads the table, and a test
  asserts that a recorded verdict leaves an answer byte-identical.

`/feedback` is registered but hidden from `/help`, because the `/help` golden is
one of the immutable parity cases. It is documented here and on the Knowledge
page, which is its review destination.

## What this layer is not

There is no planner, no skill library, no acquisition, no adaptation, no
self-modification and no exploration mode. There is no orchestrator: each route
owns its shapes, and the one class of question that needs several premises is
answered by the reasoner alone, with its premises shown.

## Backward proofs, contradictions and the logic pack

Forward chaining is bounded. When the fact or iteration cap is reached the
closure is incomplete, and a real chain can look absent. `backward.py` answers
that with a goal-directed prover: it starts at the question and walks only the
chains that can reach it, with a depth cap, a step budget and a visited set so a
cycle terminates. Its proof is a list of ordinary `Derivation`s, so the answer
cites the same premises a forward derivation would.

Contradictions were already detected (`Reasoner.contradictions`: two values for
one functional attribute, ignoring multi-valued relations and derived facts).
They are now *used*: a comparison whose subjects have disagreeing stored facts is
refused and names both values instead of silently picking the first row.

`ReasoningEngine.metrics()` reports facts, derivations, contradictions, rules
and iterations. The `logic` evaluation suite attaches those numbers to its report,
so knowledge size is visible next to accuracy rather than inferred from it.
