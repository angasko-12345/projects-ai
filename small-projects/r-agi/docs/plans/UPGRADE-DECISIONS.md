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

## D16 — The second client is a web app over a loopback bridge

The desktop client shipped with a periwinkle-on-near-black palette: the default
costume of an AI product. The brief was to stop looking AI-generated, allow
layout changes, and keep both themes. Two claims were tested before building:

1. *shadcn/ui cannot be installed into PySide6.* True. Porting its design
   language into QSS would have meant rewriting 1,126 lines of generated style
   and 47 widgets for a look React gets for free, and the desktop layout was
   already dense and well structured.
2. *The look is the part that reads as generated.* True. Saturated accent,
   gradient-friendly surfaces, blue-purple focus rings and uniform rounded cards
   were the signal, not the toolkit.

Decision: keep the PySide6 client and give it the new palette immediately
(tokens → QSS, no per-widget work), and build the long-term client as a React app
served by a **local stdlib bridge** over the same core. `main.py` now launches the
web client; `--desktop` keeps Qt. The bridge adds no Python dependency and owns no
answer logic: `Brain.respond`, `Database`, `DocumentReader`, `CodeintelService`
and `Diagnostics` remain the only implementation.

Consequences worth recording:

- **One token source.** `design/tokens.py` is authoritative for both clients;
  `scripts/export_web_tokens.py` generates `web/src/styles/tokens.css` and a test
  fails while it is stale. Type is exported in rem so the interface-scale setting
  multiplies one root size instead of rewriting every size at runtime.
- **shadcn is vendored, not themed.** The CLI wrote real component files into
  `web/src/components/ui/`; its Geist webfont, default palette, `cn` package and
  `shadcn/tailwind.css` were removed and replaced with local utilities and this
  token set. `components.json` records the style so a future `add` stays
  consistent.
- **The look is ink, not hue.** Warm neutral base, near-white/near-black accent,
  one tight radius family, hairline borders, shadows only on floating layers.
  Documented in `DESIGN.md`.
- **Honesty over animation.** The chat shows one "Working" line while a turn is in
  flight and the real stage timings afterwards. There is no fabricated thinking
  feed. The bridge's SSE route emits exactly two true events: started, reply.
- **Security is transport, not trust.** Loopback bind, per-run token from a
  same-origin-only `/api/session`, HttpOnly SameSite session cookie for images,
  foreign-Origin refusal on mutations, strict static root, 20 MB upload cap and
  an extension allow-list.
- **Measured latency.** A chat round trip through the bridge measured ~5 ms cold
  and ~12 ms warm in the browser (small talk, local machine), not the 15 s first
  reading, which was CPU contention while the client was being built.
- **The bundle is committed.** `web/dist` is in the repository so a clone runs the
  web client with no Node toolchain. Rebuilding is `cd web && bun install &&
  bun run build`.
- **Voice input stays a desktop feature.** The web client can speak a reply
  through the bridge, but it does not record audio; Settings says so instead of
  offering a dead control.
