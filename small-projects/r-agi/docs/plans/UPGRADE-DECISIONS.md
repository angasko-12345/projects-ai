# Upgrade run: decisions and their reasons

Every entry records a decision made during this run, why, and what would make it
wrong. Numbers are the ones the run measured, not estimates.

## D1 — Depth-first, not breadth-first

Six units were finished and measured instead of twelve started. The alternative
produced one working subsystem and eleven half-wired ones, and a half-wired
reasoner is worse than none: it answers confidently from premises it cannot show.

## D2 — Specificity may come only from a declared edge direction

A preference between two topics is licensed only by an edge type whose meaning is
provably general → specific (`broader`/`narrower`, `part_of`). `related`,
`causes` and `used_for` are symmetric or ambiguous for this purpose and never
license one. `tests/test_knowledge_specificity.py` asserts the declared direction
of every type that is used.

The tie-break also moved *before* the coverage guard: coverage decides whether an
answer is possible, the margin decides which of two possible answers is better.
Running coverage first meant a specific question with thin coverage lost to a
general topic that happened to be well covered.

## D3 — One `narrower` edge was added

`hashing narrower password-security` was added because it only restates the
direction of an existing `used_for` claim; without it the specificity test would
have had no second example in that family. No other edge changed.

## D4 — The parity harness normalises one clock stamp

A memory citation embeds "saved 3 Dec 2026". A parity turn replayed a day later
produced "saved 4 Dec 2026" and failed the byte comparison. The fix is a narrow
normalisation of that stamp inside `evaluation/runner.py`. The golden file was
**not** edited: editing it to match new behaviour is how a parity gate stops
meaning anything.

## D5 — `/feedback` is hidden from `/help`

`/help`'s reply is a golden. Registering any new command changes its text, and
the goldens are immutable this run. `CommandSpec.hidden` keeps the command fully
functional while keeping `/help` byte-identical. The cost is discoverability, so
`/feedback` is documented in the README and surfaced on the Knowledge page.

## D6 — The relationship route claims only exact endpoints

Fuzzy matching would let the route answer a question about a topic that was never
named. Exact key/alias resolution plus a plain refusal is less fluent and
checkable; the 30-case suite asserts `fabricated_edges == 0` against the real
edge table, not against the route's own output.

## D7 — Reasoning claims only shapes no other engine answers

`is X taller than Y` is a yes/no question; the fact engine answers "which is
taller". Claiming the fact engine's shapes inside the reasoning route would have
changed parity replies. The route therefore runs after `relations` and before
`semantic`, and refuses rather than reaching for a nearby question it could
answer.

## D8 — The coordinator verifies, and does not route

A coordinator placed before the dispatch table is a second router with no tests.
Instead it cross-checks each derivation with the other engines and can replace
the reply with a two-sided disagreement. This keeps the parity corpus meaningful
and still makes the council a live component rather than a library.

## D9 — The new holdout is frozen and scored once

25 paraphrase cases were authored and hash-pinned in `manifest.json` before any
tuning, then scored exactly once: **0.60** (15/25) against a 0.90 gate. The gate
was left at 0.90 and the dataset was not edited. A holdout you tune against is a
development set; the number is reported as the measured ceiling of the current
retriever, not as a pass.

## D10 — Numeric ordering rules are applied per goal, not chained

Chaining every ordering pair over 50 entities would add ~1,200 facts per
attribute for conclusions nobody asked for. The rule is declared once and applied
to the two premises a comparison actually has, and the derivation names it.

## D11 — The Archaeologist labels certainty

Duplicate bodies are a fact about the source (definite). "Dead code" and "no
test" are judgements from names (heuristic). Mixing them into one list would let a
name-based guess read as a proof, so the report keeps two sections and every
finding carries `certainty`.

## D12 — The Archaeologist writes only under `data/codeintel/`

The service refuses any output directory whose path does not contain
`data/codeintel`. It reads with `ast.parse` and never imports or executes the
repository it examines; a test points it at a module that raises on import and
the analysis still completes.

## D14 — The cognitive scaffold was deleted after measurement

The registry, council and coordinator (633 source lines, 276 test lines) were
built, wired into the reasoning route as a cross-check, and then measured over
every query the project has for those routes: 50 reasoning cases and 30
relationship cases.

* The council contested **0 of 80** replies.
* `facts` produced a conclusion **0** times on those shapes; `reasoning` and
  `relations` each concluded only on their own disjoint shapes, so a genuine
  conflict was impossible rather than merely absent.
* Four `constraint_violation` entries were false positives: count answers have no
  premises by design, and the contract called that unsound.
* The two metadata keys it added (`composition`, `engines`) were read by nothing.

What it claimed to provide — every conclusion rests on real premises — is
already asserted by the runner's premise-fidelity metric (50 cases, zero
violations) and guaranteed by construction. Keeping a framework for a second
opinion that cannot exist is how code nobody can delete gets written. The design
is preserved in `docs/architecture/COGNITIVE.md` with the measurement and the
conditions under which it is worth rebuilding (two engines sharing a shape, and
a corpus with a real conflict). `upgrade_parity.json` was recaptured deliberately
because the reasoning replies' metadata changed; the immutable 177-turn corpus was
not touched.

## D15 — The coverage guard judges the question, and has its own switch

The guard used to ask one question: does the *top-ranked* entry explain the
question? For an unseen phrasing that is the wrong unit of judgement. Two held-out
style paraphrases had the right topic at rank 2 with coverage 1.0 while rank 1
covered 0.00–0.25, because a broader host repeated one title word. The guard then
refused a question whose answer covered every token.

The guard now checks the three strongest candidates and answers a close one
(at least half the top score) that covers at least 0.6 of the content tokens. The
score floor, the unknown-subject rejection and the refusal path are untouched.

It carries its own switch rather than riding on `specificity_tiebreak`. The
tie-break is a preference between two plausible topics; the rescue is recall. A
single flag would have made rolling back one policy silently roll back the other,
and the existing rollback test caught exactly that. The holdout was not consulted:
the fix came from the two *development* failures, whose refusal reason was visible
in the diagnostics without reading any frozen case.

## D13 — U13 gets a verdict, not an assumption

Exploration mode is **not built**. There is nothing to randomise until the
discovery lab exists, and shipping a "random" mode over a fixed library would be
theatre. This is recorded in the matrix as `Not started`, not as "planned".
