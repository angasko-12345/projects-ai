# The cognitive layer: contracts, derivation, disagreement

This document describes what was built in the upgrade run and, more importantly,
what each part is allowed to do. The short version: R-AGI still answers from
curated tables and a small parser. What is new is that one class of question is
answered by **derivation with recorded premises**, and that a **council** reports
when two engines disagree instead of one of them quietly winning.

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

## The cognitive scaffold (`core/cognitive/`)

Orchestration only. It exists so that "which engine answered this, and do the
others agree?" has a real answer.

* `contract.py` — `EngineDescriptor` (id, version, capabilities, accepts,
  returns, limits, modes, errors) and `EngineOutcome`. An outcome is *admissible*
  only if it has a conclusion with premises or evidence, or is an explicit
  refusal with a reason.
* `registry.py` — validation, capability lookup, mode lookup, a deterministic
  id-ordered listing. A descriptor that fails validation cannot be registered.
* `council.py` — convenes outcomes. It groups identical conclusions as agreement.
  Two different conclusions are a `conflicting_conclusions` disagreement with both
  sides attached; a conclusion with no evidence is a `constraint_violation`; a
  raised exception is an `engine_error`; a refusal from an engine the question
  was not for is `missing_evidence` and does **not** block an answer. There is no
  majority vote anywhere in the file.
* `coordinator.py` — plans from requested capabilities (never a fixed engine
  list), runs at most `max_engines`, and composes: one admissible conclusion is
  the answer, agreeing engines produce one answer with several citations, and a
  conflict produces both answers with both evidence sets.

### Where the coordinator is used

The reasoning route cross-checks every derivation with the other registered
engines (facts, relations) before publishing it. If the council reports a
conflict, the reply shows both sides instead of the derivation. The reply's
metadata records `composition` and the engines that were asked, and every
derivation contributes `SourceRef`s and `TraceStep`s, so the answer is
inspectable.

The coordinator is **not** a second router: it never sees a turn before the
dispatch table does, and no route was reordered for it.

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
self-modification and no exploration mode. The council reports disagreement; it
does not learn from it. The reasoner derives only what a declared rule and real
premises support.
