# Deterministic Semantic Core

Status: implemented, tested, no model involved.
Scope: `core/semantics/` and the small hooks in `core/brain.py` and `core/context.py`.

## 1. Why this layer exists

Before this change, one turn was answered by `IntentClassifier` producing a single
intent, then one handler in `Brain._dispatch`. That design is predictable, but it
has three structural limits:

- **One intent per message.** A second question in the same sentence was either
  ignored or folded into an unrelated fallback.
- **No compositional reading.** "Compare Germany and France economically" and
  "which of Germany and France has the larger economy" were separate hand-written
  patterns; a phrasing nobody registered matched nothing.
- **No real follow-up binding.** "its economy" and "what about France?" depended on
  whichever topic happened to be remembered, with no notion of the subjects a
  comparison actually introduced.

The semantic core replaces those three limits with explicit stages. It does **not**
replace the mature single-intent paths: those still answer most messages, which is
what keeps the 270 pre-existing tests green.

## 2. Placement in the architecture

```text
Brain.respond
  ├─ pending choice / riddle        (unchanged)
  ├─ FactEngine.answer              (unchanged)
  ├─ SemanticPipeline.respond       ← new, may decline
  └─ intent dispatch                (unchanged)
```

`core/semantics/` is a sibling of the engines, not part of `core/brain.py`.
`Brain` owns exactly four lines of the new system: construct the pipeline, offer
it each message, accept a `SemanticReply`, and report each finished turn back to
the dialogue state.

| Module | Responsibility |
| --- | --- |
| `tokens.py` | Tokenisation only: words, numbers, punctuation, decimals kept intact |
| `lexicon.py` | Closed-class word lists, verb→operation table, domains, attributes, superlatives, comparatives, output cues, correction cues, misspelling resolution |
| `resolve.py` | `EntityIndex`: longest-match span resolution over facts, knowledge and loaded documents, plus one conservative fuzzy pass |
| `parser.py` | Clause splitting, operation detection, requirements, subjects, constraints, polarity, temporal, output format, confidence |
| `types.py` | The IR: `Request`, `SemanticFrame`, `ResolvedRequest`, `Outcome`, `Status`, `Ambiguity` |
| `dialogue.py` | Per-conversation subjects, last operation/requirements, corrections, topic switches, summaries |
| `execute.py` | One handler per operation; reads engines; returns structured `Outcome`s with honest statuses |
| `compose.py` | Markdown composition with a distinct shape per result type |
| `pipeline.py` | Claim policy, orchestration, reply metadata |
| `capabilities.py` | Supported/unsupported vocabulary used in refusals |

## 3. Stage 1: structured semantic understanding

### 3.1 Tokenisation and clause splitting

`tokens.tokenize` keeps `8,848.86` as one number, separates sentence punctuation,
and preserves the original spacing for reconstruction. `parser.split_clauses`
then walks the token list and, at every conjunction or comma, looks **ahead**:

- if what follows opens a request (question word + auxiliary, a known verb, an
  unsupported verb, a reference pronoun + verb, `it`/`its`/`they`, a sequencing
  marker), the clause ends;
- otherwise the conjunction stays inside the clause, so `Germany and France` is
  one subject list, not two requests;
- a `then`/`next`/`afterwards` connector marks the new clause as **dependent** on
  the previous one.

### 3.2 Operations

Operation detection is a priority of compositional signals, not a phrase table:

1. an explicit comparison marker (`compare`, `versus`, `vs`);
2. a verb from the verb vocabulary (`describe`, `rank`, `list`, `convert`,
   `calculate`, `summarise`, `search`, `recall`, `diagnose`, …);
3. one fuzzy verb match at the start of the clause (`compair` → `compare`);
4. an unsupported verb (`predict`, `translate`, `write`, `browse`, …), which is
   recorded with its action word;
5. otherwise the clause shape decides: superlative/comparative + `which` → `RANK`;
   two or more named subjects → `COMPARE`; requirements present → `ATTRIBUTE`;
   fragment markers → `FRAGMENT`; summary words → `SUMMARIZE`.

### 3.3 Everything else the parser records

| Field | Source |
| --- | --- |
| Subjects | Longest-match entity spans, title-case words, kind descriptions (`the largest planet`), pronouns/demonstratives left unresolved for dialogue |
| Requirements | Domain triggers (`economically` → economy → GDP + currency) and attribute triggers (`population`, `height`, `depth`), including plurals (`populations`) |
| Kind / metric / direction | `list the planets by size`, `which country has the largest population in Europe` |
| Constraints | Scope (`in Europe`), superlative/comparative evidence |
| Output | `as a table`, `in one sentence`, `step by step`, `as a list` |
| Polarity | Negation markers, with the negated span recorded |
| Temporal | `in 1990`, `now`, `today` |
| Units | `in feet`, and conversion source/target pairs |
| Unknown terms | Capitalised words that resolve to nothing; kept so the answer can name them |

The required example produces one frame with two requests:

```python
SemanticFrame(
    text="Compare Germany and France economically, and tell me which has a larger population.",
    requests=(
        Request(operation=COMPARE, subjects=(Germany, France),
                requirements=(economy: gdp_billion_usd, currency)),
        Request(operation=RANK, metric="population", direction="max",
                dependency=None),          # "and" is not sequencing
    ),
    confidence=0.95,
)
```

The requested representation maps directly onto this IR:

```json
{
  "operation": "compare",
  "entities": ["Germany", "France"],
  "domains": ["economy"],
  "outputs": ["economic_comparison"],
  "secondary": {"operation": "rank", "metric": "population"}
}
```

Confidence is structural, not statistical: resolution of subjects, certainty of
the operation, and presence of unknown terms. It never decides an interpretation
by itself.

## 4. Stage 2: dialogue management

`DialogueState` lives on `ConversationContext.dialogue`, so it is per conversation
and dies with the context. It stores the last four resolved subjects, the last
operation and requirements, the last request, a correction log, goals and a short
turn summary.

Resolution order for each request:

1. **Topic switch** (`let's talk about Mars`, `switch to …`) retires the previous
   subjects before binding.
2. **Correction** (`no, I meant Italy`) records `(old, new)`, clears the subject
   list and binds the corrected entity.
3. **Fragments** (`what about its economy?`, `and France?`) inherit the previous
   operation and, when the fragment names no attribute, the previous requirements.
   `and France?` keeps the metric; `what about France?` after a comparison widens
   the comparison instead of describing.
4. **Binding**: an entity mention binds by name; a plural pronoun binds the last
   two subjects; a singular pronoun binds only when exactly one subject is live.

Ambiguity is explicit. A singular pronoun with two live subjects produces a
clarification listing both. A fragment with no antecedent produces a clarification
saying so. Nothing is chosen at random, and the pipeline stops before execution
when an ambiguity is unresolved.

`DialogueManager.summarize` renders the conversation from the context turns;
`observe_legacy` records subjects from turns answered by the classic dispatch path
so the next semantic turn has something to bind to.

## 5. Stage 3: multi-intent execution

`SemanticExecutor.execute` runs resolved requests in order and threads two pieces
of carry state: the last numeric result and the last conversion target. That is
what makes `convert 3 km to miles, then convert it to feet` work without a special
case: the second request has a dependency, no value and no source unit, so it
reuses both the result and the unit of the first.

Requests are never dropped. Each one produces an `Outcome`; the composer renders
them in order, so a knowledge answer and a conversion appear in the same reply.

## 6. Stage 4: response composition

`ResponseComposer` has one renderer per result shape:

- **Comparison** → title, markdown table, a directional note when both values are
  numeric, and a source line.
- **Ranking** → a lead sentence naming the winner and the runner-up, then bullets.
- **Attribute** → a one-row table when one attribute was requested, a full table
  when the request was a description.
- **List** → ordered bullets with the metric that ordered them.
- **Conversion** → value line, exactness note, numeric result for chaining.
- **Calculation** → answer plus numbered steps from the math engine.
- **Explanation** → prose paragraph, no title-and-bullets wrapper.
- **Refusals** → a status lead plus the reason and, where useful, what is possible.

Follow-up suggestions are emitted only for a single-result reply, and sources whose
kind is `fact` are hidden because the curated table is cited once, not per row.

## 7. Stage 5: capability awareness

Every outcome carries one `Status`:

| Status | Meaning | Example |
| --- | --- | --- |
| `OK` | Answered from a named source | GDP comparison |
| `MISSING_INFO` | The request is answerable but data or a reference is absent | `compare Germany and Narnia`, `convert km to miles` |
| `UNSUPPORTED` | The operation is outside the system | `translate this sentence`, mixed-kind comparison |
| `AMBIGUOUS` | Multiple plausible bindings | `what about its economy?` after two subjects |
| `FAILED` | An engine raised | invalid math expression |
| `UNVERIFIED` | Reserved for results that cannot be checked | not currently produced |

Refusals name the missing thing. Nothing is fabricated: a metric that an entity
does not track renders as `not tracked`; an entity that is not in the table is
named as unknown and the table size is stated.

## 8. Claim policy (backward compatibility)

The pipeline claims a message only when the compositional reading adds something:

- more than one request;
- a comparison or ranking with two or more resolved subjects;
- a pronoun/demonstrative fragment;
- an explicit output format;
- a conversion, list, document search, summary, recall or diagnostics request;
- a correction cue with exactly one named subject;
- an explicit topic switch;
- an unsupported operation;
- a non-simple operation (not `EXPLAIN`/`DESCRIBE`/`ATTRIBUTE`).

It declines, leaving the legacy chain untouched:

- guarded intents (commands, greetings, jokes, riddles, math, memory save/recall/
  forget/clear, document summary/search/question, time, date, diagnostics,
  small talk, opinion, follow-ups);
- a single simple describe/explain/attribute request without a reference;
- any message whose only claim would be one entity and no added structure.

`test_semantics_brain.py` pins this: fourteen representative legacy utterances must
produce `meta["semantic"] is None`, and their content is asserted separately.

One refinement, fixed in P2: a bare pronoun or demonstrative forces a claim only
when there is actually an antecedent to bind it to (`state.subjects` or a subject
resolved in the same frame). Before the fix, *any* reference mention forced a
claim, so a guarded intent carrying a pronoun was hijacked into an ambiguity
clarification: `what time is it` asked "what does *it* refer to?" instead of
reporting the time, and `sorry about that` stopped apologising. Both are now
answered by their own routes, and `evaluation/datasets/semantic_quality.jsonl`
pins them (`semq.041`, `semq.071`).

The explicit-output-format rule deliberately does **not** force a claim over a
guarded intent (`_forced(..., allow_format=False)`): the route that owns the
intent already decides the shape, so `summarize the document` reaches the
documents handler and honours the citation setting instead of being answered by
the semantic summariser (fixed in the P2 follow-up; `semq.044`).

One conflict remains, recorded as an expectation rather than silently corrected
(see `docs/plans/P2-STATUS.md` §8.4): a single `RANK` with a `KNOWLEDGE` intent
and no resolved subject is declined, so `which planet is the largest` is answered
by the fact route (correct) while an untracked metric such as `which planet is
the coldest` falls through to the fallback.

## 9. Facts change required by the brief

"Economically" could not be answered honestly from the previous table, so
`engines/facts.py` gained `gdp_billion_usd` for all 20 countries:

- label `GDP (nominal)`, format `$X billion`, alias `economy`/`economic`/`gdp`;
- source note says rounded 2024 nominal USD estimates;
- a public query API (`find`, `of_kind`, `attributes_of`, `members`, `rank`,
  `format_value`, `format_attribute`, `known_units`, `convert_units`) so the
  semantic layer reads the table instead of duplicating it.

This is data curation, not inference: the numbers are static table entries, and the
composer labels them as estimates.

## 10. Determinism and limits

- No model, no embeddings, no network, no randomness. Every decision is a function
  of tokens, the closed vocabulary and the curated tables.
- Knowledge is limited to 200 topics and 50 entities; the layer says so instead of
  generalising.
- Temporal references are parsed but not resolved against history: the fact table
  has one vintage, so a question about 1990 is answered from the current table and
  the vintage is stated.
- The parser understands English clause structure in the forms the vocabulary
  covers; unfamiliar phrasings fall back to the legacy chain rather than guessing.
- Dialogue state is in memory only, like the rest of `ConversationContext`.

## 11. Testing

`tests/test_semantics_parser.py`, `test_semantics_dialogue.py`,
`test_semantics_execution.py`, `test_semantics_compose.py` and
`test_semantics_brain.py` add 81 tests. Since P2 the measured surface is wider:
`evaluation/datasets/semantic_quality.jsonl` (73 authored conversations, gated on
case/claim/operation/status accuracy and refusal correctness) and the frozen
`evaluation/datasets/semantic_holdout.jsonl` (40 conversations, run only by a
final pass). See `docs/plans/P2-STATUS.md`.

They cover, by requirement:

| Requirement | Where |
| --- | --- |
| Complex questions | parser frame for the required example; execution comparison and ranking |
| Multiple requests | clause splitter, secondary-request brain test |
| Follow-up references / pronouns / ellipsis | dialogue tests and brain follow-up |
| Ambiguity | singular pronoun with two subjects, unresolved fragment |
| Misspellings | `compair Germny and Fance` end to end |
| Topic changes | switch clears subjects; brain test moves Germany → Mars |
| Contradictory context | correction replaces the active subject |
| Unknown concepts / unsupported operations | unknown entity, translate, poem |
| Response composition | shape, sources, follow-ups, clarifications |
| Existing behaviour | legacy route regression list and content assertions |

Run:

```bash
PYTHONIOENCODING=utf-8 python -m pytest -q
python -m ruff check .
python -m compileall -q core engines features interface database
```

## 12. Extending it

- **New operation**: add the enum value and verb mapping, a handler in
  `execute.py`, a renderer branch if the shape is new, and a claim rule if the
  legacy chain must not answer it.
- **New attribute**: add the label, alias and formatter in `engines/facts.py`, then
  the trigger in `lexicon.ATTRIBUTE_TRIGGERS`. Requirements and composition need no
  further change.
- **New domain wording**: add the trigger to `lexicon.DOMAIN_TRIGGERS`; the
  requirements stage and refusal text pick it up automatically.
- **New correction or switch phrasing**: `lexicon.CORRECTION_CUES` or
  `_TOPIC_SWITCH_CUES` in `dialogue.py`.
- **New follow-up form**: extend the fragment rules in `dialogue.resolve`, not the
  parser; fragments are a dialogue concept.
