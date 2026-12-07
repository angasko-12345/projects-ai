# R-AGI 2.0 — Implementation Plan (Revision 2)

**Status:** planning only. This revision changes no code. Implementation starts after the
consistency checklist in §12 passes.
**Scope:** evolve the existing repository; no greenfield redesign; no component is replaced
without a demonstrated technical reason (§10.2).
**Repository:** `D:\admin\code\projects\small-projects\r-agi`
**Revision 2 prepared:** 2026-12-02 against commit `397b36d333fdc8e7928f85fb137240448e7188dc`
(branch `feat/histyt-refinement`, 43 uncommitted files).
**Supersedes:** Revision 1 (2026-12-02), reviewed with required revisions R1–R7.

---

## 0. Revision log and requirement traceability

Reviewer instructions, and where each one is answered:

| # | Instruction | Where answered | Phase |
| --- | --- | --- | --- |
| R1 | Dedicated deterministic semantic parsing subsystem with typed representation and an evaluation suite with held-out natural-language examples; no regex-only approach | §2.4 (it now exists), §5.2 (remaining work), §7.3 (semantic suite and anti-regex guards) | P2 |
| R2 | Separate future phase for automatic local knowledge acquisition (approved folders, discovery, incremental extraction, entity/relation extraction, dedup, source tracking, corrections, updates, safe reprocessing), offline | §5.8, §6.2 (schema v6), §8 (P8) | P8 |
| R3 | `core/answer.py` canonical for `AssistantReply`, `SourceRef`, `TraceStep`; re-export from `core.brain`; no circular imports | §4.2, §6.1, §7.6 | P0 |
| R4 | Separate acquisition / storage / feedback recording / ranking adjustment / procedural improvement / reasoning-strategy improvement; never call storage "learning"; automatic changes need reason, measurable outcome, bound, rollback, reset, regression protection | §5.6, §5.7, §7.5 | P5, P6 |
| R5 | Every benchmark report records commit/working tree, dataset version, environment, configuration, timestamp, per-suite results; separate functional tests from performance benchmarks; no wall-clock assertions in unit tests | §7.1, §7.2, §7.6 | P0, P10 |
| R6 | Original constraints preserved | §3.1 matrix | all |
| R7 | Deliver the revised plan with diagrams, revised modules, updated phase dependencies, additional tests, new evaluation criteria, updated risk register | this document | — |

What changed relative to Revision 1:

1. **The semantic core is no longer a proposal.** `core/semantics/` (11 modules, 3,680 lines) is
   implemented in the working tree with 81 tests, and is wired into `Brain` behind a claim gate.
   Revision 1's §4.3 "reasoning includes NL understanding" is therefore split: interpretation now
   has its own subsystem and its own evaluation suite; reasoning consumes the resulting IR.
2. **Added Phase 8, local knowledge acquisition**, as its own future phase with schema v6, a review
   queue, and rollback. Revision 1 had no acquisition mechanism.
3. **`core/answer.py` ownership is explicit** (§4.2), with a dependency rule and a circular-import
   test. Revision 1 put the same classes in `core/answer.py` but left ownership ambiguous and had
   a duplicate `SourceRef` in `core/semantics/types.py`.
4. **"Learning" was split into six named concerns** (§5.6), and the only automatic behaviour change
   (ranking weights) now has the six required controls. `core/learning.py` is renamed
   `core/adaptation.py`; "learning" is no longer used as a synonym for storage or ranking.
5. **Benchmark reproducibility is specified as a report schema** (§7.6), not prose. Functional
   correctness and performance are separate commands, and unit tests may not assert wall-clock time.
6. **Phases renumbered with explicit dependencies** and a DAG (§8). Schema versions ascend with
   phase ownership: P3 → v2, P5 → v3, P6 → v4, P7 → v5, P8 → v6.
7. **Risk register expanded** from 10 to 15 entries (§9), adding semantic over-claim, acquisition
   pollution, benchmark non-reproducibility, learning mislabeling, and duplicate source ownership.

Revision 1 content that remains valid is carried forward with updated references and counts.
Nothing in Revision 1's architecture was rejected.

---

## 1. Method

1. Re-read Revision 1, then re-verified every measurement it relies on against the current working
   tree (test count, semantic modules, inventories, schema version, dispatch order).
2. Read the semantic subsystem as implemented: `core/semantics/{types,tokens,lexicon,resolve,
   parser,dialogue,execute,compose,pipeline,capabilities}.py` and its five test files.
3. Re-checked documentation drift after the 2026-12-02 updates, so §2.7 lists what is *still* stale
   rather than what was stale yesterday.
4. Re-ran `pytest`, `ruff`, `compileall` to fix the baseline (§2.6).
5. Designed this revision so that every phase has one owner per module, one schema version bump at
   most, and a gate that can be evaluated by the runner in §7.
6. Ran the consistency checks in §12 against the finished document.

Nothing here was derived from a model or a benchmark run of a learned system; all numbers are
measurements of the current tree.

---

## 2. Verified current state

### 2.1 Layers

```text
interface/        PySide6 pages, sidebar, palette, settings, workers            (no engine logic)
design/           tokens, theme manager, QSS generator, icons, components
core/             Brain, intent, context, memory, personality, response engine
core/semantics/   tokens, lexicon, resolve, parser, types, dialogue,
                  execute, compose, pipeline, capabilities                      (new since Revision 1)
engines/          knowledge, knowledge packs, facts, mathematics, conversation, commands
features/         documents, diagnostics, voice
database/         SQLite repository (single connection + RLock)
config.py         paths, defaults, logging                                       (dependency leaf)
```

Dependency direction holds: `core/brain.py` imports no Qt and no network module; `database/`
imports only `config`. The single engine→design edge is `engines/mathematics.py` importing
`design.tokens` for plot colours.

One new rule is introduced by this revision and enforced by test in P0: `core/answer.py` may import
the standard library only, so every other `core/` module can import it without a cycle (§4.2).

### 2.2 One turn, end to end

`Brain.respond` (`core/brain.py:124`) → persist user message (`_store_message`) →
`IntentClassifier.classify` (`core/intent.py:149`) → `_safe_dispatch` → `_dispatch` →
`AssistantReply` → optional persistence → `SemanticPipeline.observe` (records subjects for the next
turn).

Fixed precedence inside `_dispatch` (preserved by any refactor, and now pinned by a parity harness
in P1):

1. pending knowledge clarification (`_pending_choice`)
2. active riddle (`_riddle_interaction`)
3. `FactEngine.answer(text)` interception — runs *before* intent dispatch
4. `SemanticPipeline.respond` — claims complex/multi-part requests, otherwise returns `None`
5. `Intent.COMMAND`
6. social intents
7. joke / riddle
8. `Intent.MATH` / `Intent.PLOT`
9. memory intents
10. document intents
11. `Intent.KNOWLEDGE`
12. time / date / diagnostics
13. `Intent.FOLLOW_UP`
14. opinion / compliment / insult / smalltalk
15. fallback: suggestions → bare topic → fact card → fallback text

The semantic route was inserted at position 4 during the 2026-12-02 implementation, and its claim
gate is what keeps 1–3 and 5–15 byte-identical. `test_semantics_brain.py` pins fourteen legacy
utterances to `meta["semantic"] is None`.

### 2.3 Engine inventory (measured)

| Module | Lines | Public surface | Persistence |
| --- | ---: | --- | --- |
| `core/brain.py` | 1249 | `Brain.respond`, setters, 13 slash commands | via `Database` |
| `core/intent.py` | 688 | 30 `Intent` values, `classify`, `detect_sentiment` | none |
| `core/context.py` | 151 | `ConversationContext` (incl. `dialogue`), `ContextStore` | in-memory only |
| `core/memory.py` | 185 | save/recall/forget/clear, sensitive + ambiguous guards | `memories` |
| `core/personality.py` | 208 | quips, sarcasm 1–5, frustration softening | `preferences` |
| `core/response_engine.py` | 382 | 19 formatting methods | none |
| `core/semantics/*` | 3,680 | 11 modules, 15 operation values, 13 handlers | none (state on context) |
| `engines/knowledge.py` | 1885 | `KnowledgeEntry`, resolve/lookup/suggestions/random_fact | none |
| `engines/knowledge_more.py` | 897 | 69-entry second pack (data only) | none |
| `engines/facts.py` | 1353 | 50 entities, query API, comparisons, rankings, 44 units | none |
| `engines/mathematics.py` | 1117 | calculate/solve/simplify/derivative/integral/plot | PNG under `data/plots` |
| `engines/conversation.py` | 507 | jokes, riddles, smalltalk, identity text | none |
| `engines/commands.py` | 166 | `CommandRouter` with alias-collision guards | none |
| `features/documents.py` | 559 | load/search/summarise/passages/corpus/keywords | `documents` |
| `features/diagnostics.py` | 240 | psutil snapshot + capability rows | none |
| `features/voice.py` | 318 | `TTSService` (single worker thread), `SpeechRecognizer` | none |
| `database/database.py` | 627 | conversations, messages, memories, preferences, documents | `data/r_agi.sqlite3` |

Measured inventories: **200** curated topics; **50** fact entities (20 country, 10 mountain,
8 planet, 6 river, 5 ocean, 1 star) with `gdp_billion_usd` on all 20 countries; **30** intents;
**13** slash commands; 24 jokes; 16 riddles; 8 text extensions + PDF.

### 2.4 Semantic core: what is now implemented (R1, partial)

This is existing code, not a plan item. Revision 1 did not account for it.

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `tokens.py` | 92 | Tokenisation; decimals kept intact; punctuation separated |
| `lexicon.py` | 527 | Closed classes, verb→operation, domains, attributes, comparatives, superlatives, output cues, correction cues, conservative fuzzy verb resolution |
| `resolve.py` | 178 | `EntityIndex`: longest-match spans over facts/knowledge/documents, plus one fuzzy pass per token |
| `parser.py` | 847 | Clause splitting with lookahead, operation priority, requirements, subjects, kinds, metrics, constraints, polarity, temporal references, units, confidence |
| `types.py` | 251 | `Request`, `SemanticFrame`, `ResolvedRequest`, `ResolvedFrame`, `Outcome`, `SourceRef` (duplicate — see §4.2), `Status`, `Ambiguity` |
| `dialogue.py` | 386 | Per-conversation subjects, last operation/requirements, corrections, topic switches, ellipsis inheritance, summaries |
| `execute.py` | 781 | One handler per operation over existing engines; chained conversions; honest statuses |
| `compose.py` | 104 | Shape-specific markdown: tables, rankings, bullets, steps, prose, refusal leads |
| `pipeline.py` | 278 | Claim policy and parse→resolve→execute→compose; `SemanticReply` |
| `capabilities.py` | 164 | Supported/unsupported vocabulary used in refusals |
| `__init__.py` | 72 | Public exports |

Behaviours that exist and are tested today:

- The brief's example produces two requests (compare, then rank) and one composed reply.
- Pronouns and ellipsis bind against live subjects; an ambiguous singular pronoun asks instead of
  choosing; a fragment with no antecedent says so.
- Corrections (`no, I meant Italy`) replace the active subject; topic switches (`let's talk about
  Mars`) retire previous ones; a single-topic turn narrows the live subject set.
- Chained conversion reuses the previous numeric result and its unit.
- Misspelled action words and entity names resolve through a bounded fuzzy pass.
- Unknown entities, unsupported verbs, missing units and untracked attributes are reported as such,
  with no invented values.
- Status taxonomy: `OK`, `MISSING_INFO`, `UNSUPPORTED`, `AMBIGUOUS`, `FAILED`, `UNVERIFIED`.

What is **not** done, and is P2 work:

- No dedicated evaluation suite and no held-out dataset; tests are behavioural, not a benchmark.
- Two `SourceRef` definitions (`core/answer.py` does not exist yet; `core/semantics/types.py` owns
  the only one). Unification is P0.
- Claim policy is pinned by 14 legacy utterances, not by a corpus.
- Compositional coverage is unmeasured: the lexicon and grammar have no coverage metric, and no
  guard prevents phrase-table growth.
- Temporal references are parsed and then reported as unsupported; no historical table exists.
- Confidence is computed but not surfaced to the UI or used to choose a clarification.

### 2.5 Data stores and schema

SQLite **schema v1**: `conversations`, `messages`, `memories`, `preferences`, `documents`; indexes
`idx_messages_conversation` and unique `idx_memories_fact`; WAL, `foreign_keys=ON`,
`synchronous=NORMAL`, one shared connection behind `RLock`.

**Migration state is still the largest blocker:** `SCHEMA_VERSION = 1`, `_initialise` runs
`executescript(_SCHEMA)` with `IF NOT EXISTS`, writes `schema_version` with `INSERT OR IGNORE`, and
never reads it. There is no `ALTER TABLE` path. Any new column would silently not apply to an
existing database (§6).

In-memory state: `ContextStore` keeps a `ConversationContext` per conversation — 24 turns, last
intent/topic/reply, riddle and joke state, pending clarification choices, active document, seen
topics, noted facts, and now `dialogue` (subjects, inherited operation/requirements, corrections,
goals). Not persisted.

### 2.6 Baseline, measured 2026-12-02

```text
PYTHONIOENCODING=utf-8 python -m pytest -q   →  351 passed in 18.05 s        (exit 0)
python -m ruff check .                       →  All checks passed           (exit 0)
python -m compileall -q core engines features interface database → clean
python -m pytest --collect-only -q           →  351 tests collected
```

Environment: Python **3.14.7** (CPython), Windows 11 `10.0.26300`, PySide6 6.11.2, sympy 1.14.0,
matplotlib 3.11.2, psutil 7.2.2, pypdf 7.2.0, pyttsx3 2.99, pytest 9.1.1, ruff 0.17.2.
`vosk`/`sounddevice` optional and unverified here.

Test surface: 17 test files plus `conftest.py`; 20 entries in `tests/` including `data/`.
Distribution: `test_brain` 22, `test_conversation` 6, `test_docqa` 20, `test_documents` 11,
`test_facts` 67, `test_intent` 50, `test_knowledge` 39, `test_knowledge_eval` 4, `test_math` 32,
`test_memory` 13, `test_richtext` 4, `test_semantics_parser` 19, `test_semantics_dialogue` 11,
`test_semantics_execution` 16, `test_semantics_compose` 9, `test_semantics_brain` 26,
`test_voice` 2.

Knowledge quality gate: `tests/test_knowledge_eval.py` requires top-1 accuracy ≥ 0.95 over 88 known
questions and zero leaks over 6 unknown questions. This gate must not regress in any phase.

**351 is the floor for every later phase.** The plan never states a final test count; gates are
"no regression against baseline" plus the new-suite thresholds in §7.

### 2.7 Documentation drift remaining

`docs/index/ARCHITECTURE.md`, `docs/index/TEST_INDEX.md` and `README.md` were updated on
2026-12-02 for the semantic core and the 351-test suite. New: `docs/architecture/SEMANTIC_CORE.md`.

Still stale (`docs/index/CODEBASE_INDEX.{md,json}`, `SYMBOL_INDEX.md`, `DEPENDENCY_MAP.md`,
`KNOWLEDGE_SYSTEM_AUDIT.md` were generated 2026-12-01 and not regenerated):

| Claim in those files | Actual |
| --- | --- |
| "254 collected, 253 passed, 1 failed" | 351 passed, 0 failed |
| "49 structured fact entities" | 50 |
| "The documented suite is red" | Green since the 2026-12-01 audit |
| No `core/semantics/*` modules listed | 11 modules, 3,680 lines |
| No `tests/test_voice.py`, no semantic tests | Both exist |

P0 regenerates the index from code and from a runner report, and adds a check that the counts in
those documents match the measured values, so this section cannot silently rot again.

### 2.8 Confirmed capability gaps

- Acquisition: documents are imported manually; there is no folder scanning, no candidate
  extraction, no review queue, no dedup, no rollback.
- Reasoning: no transitivity, no chained comparison, no arithmetic over stored facts, no
  contradiction reporting, no derivation record.
- Retrieval: paraphrases miss (`why is the sky blue`, `how do plants make food`); no stemming,
  synonyms, relations or provenance.
- Context is process-local; a restart loses follow-up state.
- No benchmark runner, no baselines, no datasets, no reproducibility record.
- No feedback destination: "that's wrong" has nowhere to go.
- Planning: none (no planner, skill, goal or task-graph module exists).

---

## 3. Constraints and non-goals

### 3.1 Constraint matrix (R6)

| Constraint | How it is enforced | Where |
| --- | --- | --- |
| No LLMs, no neural networks, no model weights, no cloud inference | No dependency may provide inference; `requirements.txt` unchanged; review and test in `tests/test_no_network.py` | all phases |
| No embedding models, no vector databases | Retrieval is lexical (BM25 + curated synonyms); no vector column, no ANN index | P3 |
| No mandatory external APIs, no telemetry | Import-time guard test: no `http`, `requests`, `urllib.request`, `socket` use outside the existing TTS/STT path | P0, all |
| Offline-first | Every feature works with the network unplugged; acquisition reads local folders only | all |
| No unnecessary dependencies | Standard library only for new modules; no watchdog, no numpy | all |
| Explicit user permission for modifications | Acquisition applies only approved candidates; adaptation applies only on `/adapt apply`; plan writes require confirmation | P6, P7, P8 |
| Deterministic behaviour | Fixed seeds, sorted iteration, no wall-clock or randomness in answers; determinism suite | P2, P10 |

### 3.2 Non-goals for 2.0

Plugin marketplace, external corpora or web scraping, free-form natural-language generation, speech
changes, mobile/web port, multi-user accounts, and automatic code or rule modification.

### 3.3 How "more intelligent" is measured

Three measurable quantities, each with a suite in §7:

1. **Derivable answers** — answers that require combining stored facts under explicit rules
   (transitivity, aggregation, description resolution), measured against expected conclusions.
2. **Interpretation accuracy** — structurally correct IR and correct status for natural phrasings,
   including held-out examples never used during development.
3. **Retrieval precision and recall** — known, unknown and paraphrase sets, with zero fabricated
   answers.

---

## 4. Target architecture

### 4.1 Module graph

Existing packages keep their boundaries. New sibling packages: `core/skills/`,
`engines/reasoning/`, `features/acquisition/`, `evaluation/`.

```mermaid
flowchart TD
    UI["interface/*<br/>pages, chat, workers"] --> CORE["core/*<br/>Brain, router, services"]
    CORE --> ANSWER["core/answer.py<br/>AssistantReply, SourceRef, TraceStep"]
    CORE --> SEM["core/semantics/*<br/>parser, dialogue, execute, compose"]
    CORE --> ORCH["core/router.py, core/services.py<br/>core/pipeline.py timings"]
    CORE --> ENG["engines/*<br/>knowledge, facts, math, conversation"]
    CORE --> PLAN["core/planner.py, core/executor.py"]
    PLAN --> SKILL["core/skills/*"]
    PLAN --> ENG
    CORE --> MEM["core/memory*.py, core/context*.py<br/>core/profile.py, core/episodic.py"]
    CORE --> ADAPT["core/feedback.py, core/adaptation.py"]
    ENG --> REASON["engines/reasoning/*"]
    ENG --> KIDX["engines/knowledge_*.py<br/>lang, index, relations, store, answer"]
    CORE --> ACQ["features/acquisition/*<br/>discover, extract, dedupe, review"]
    ACQ --> KIDX
    ACQ --> DB[("database/*<br/>migrations v1→v6")]
    MEM --> DB
    ADAPT --> DB
    PLAN --> DB
    KIDX --> DB
    EVAL["evaluation/*<br/>runner, benchmark, metrics, report"] -.->|"not imported by the app"| CORE
    ANSWER -.-> SEM
```

Rules: `answer.py` is a leaf (standard library only). `core/semantics` may import `core/answer`,
never the reverse and never `core/brain`. `evaluation/` imports the app, and the app never imports
`evaluation/`.

### 4.2 Answer contract ownership (R3)

`core/answer.py` is the canonical home of the three types:

```python
# core/answer.py — stdlib only
@dataclass(frozen=True, slots=True)
class SourceRef:
    kind: str          # knowledge | fact | document | memory | rule | math
    name: str
    locator: str = ""
    score: float = 0.0

@dataclass(frozen=True, slots=True)
class TraceStep:
    label: str
    detail: str
    data: dict[str, Any] = field(default_factory=dict)

@dataclass(frozen=True, slots=True)
class AssistantReply:
    text: str
    kind: str = "text"
    action: str | None = None
    payload: Any = None
    image_path: str | None = None
    persist: bool = True
    meta: dict[str, Any] = field(default_factory=dict)
    sources: tuple[SourceRef, ...] = ()
    trace: tuple[TraceStep, ...] = ()
    confidence: float = 1.0
```

Compatibility and cycle avoidance:

1. `core/brain.py` re-exports: `from core.answer import AssistantReply, SourceRef, TraceStep` and
   lists them in `__all__`. Existing `from core.brain import AssistantReply` imports keep working
   (the GUI and every test use this form).
2. `core/semantics/types.py` deletes its local `SourceRef` and does
   `from core.answer import SourceRef; __all__ = [..., "SourceRef"]`. `Outcome.sources` keeps its
   current type, so executor and composer code is unchanged.
3. Field additions only; no required field is added and no call site changes. `AssistantReply(...)`
   with the old positional/keyword arguments still constructs.
4. `tests/test_import_graph.py` asserts: `core/answer.py` imports only the standard library (AST
   scan); `import core.brain` and `import core.semantics.pipeline` each succeed in a fresh
   subprocess; `core.answer` appears in neither module's project imports beyond the expected edge
   direction.
5. `evaluation/` may import `core.answer` freely; nothing in `core/` imports `evaluation/`.

### 4.3 Orchestration: services, routes, timings

```python
# core/services.py
@dataclass(slots=True)
class Services:
    knowledge: KnowledgeEngine
    facts: FactEngine
    math: MathEngine
    documents: DocumentReader
    memory: MemoryManager
    conversation: ConversationEngine
    diagnostics: Diagnostics
    reasoning: ReasoningEngine | None = None   # None while FEATURES["reasoning"] is off
    planner: Planner | None = None
```

`Brain(database, plot_dir=..., services=None)` builds defaults when `services is None`.
`core/router.py` turns the §2.2 order into data: `PRE_ROUTES` (pending choice, riddle, facts,
semantics) then `ROUTES[intent]`, each a `(description, handler)` pair over a `TurnContext`
(`text`, `match`, `context`, `sentiment`, `services`, `timer`). `Router.describe()` feeds the
Diagnostics page and the trace UI. `core/pipeline.py` provides `TurnTimer`, writing
`meta["timings"]` for `classify/interpret/resolve/execute/compose` — measured, never asserted in
unit tests (§7.2).

### 4.4 Feature flags

`config.FEATURES` with persistence mirrors in `preferences`:

| Flag | Default | Phase |
| --- | --- | --- |
| `router` | on at P1 completion | P1 |
| `hybrid_knowledge` | off | P3 |
| `reasoning` | off | P4 |
| `context_persistence` | off | P5 |
| `adaptation` | off | P6 |
| `planner` | off | P7 |
| `acquisition` | off | P8 |
| `trace_ui` | off | P9 |

Every phase is reversible by clearing its flag; the flag value is recorded in every benchmark
report (§7.6).

---

## 5. System plans

### 5.1 Assistant Core

**Existing.** `Brain.respond` already has the correct turn contract (truncation, persist-before-
classify, title, safe dispatch with typed error mapping, persistence rules, context update,
semantic observe). `IntentClassifier` has 30 ordered intents. `ConversationContext` tracks 24 turns
plus riddle/pending/document/dialogue state. `CommandRouter` demonstrates registration with
collision guards. `SemanticPipeline` is wired at dispatch position 4.

**Missing.** One 145-line dispatch chain; no route metadata; engines constructed inside `Brain`;
provenance only via `meta`; four error types mapped ad hoc; no per-turn timings.

**New modules.** `core/answer.py` (§4.2), `core/router.py` (§4.3), `core/services.py`,
`core/pipeline.py`, `core/errors.py` (`DomainError` base, re-exporting the four existing errors).

**Extend.** `core/brain.py` handlers become `(turn) -> AssistantReply` adapters.
`core/intent.py` gains only the intents P4/P7 need. `core/response_engine.py` gains
`render_sources()`/`render_trace()`. `core/context.py` gains `last_route`, `last_confidence`,
`last_sources`.

**Dependencies.** None new. Internal: `router → services → engines`.

**Database.** None.

**Tests.** `tests/test_router.py` (pre-route order parity, one handler per intent, unknown intent
reaches fallback), `tests/test_dispatch_parity.py` (≥120 utterances, identical `(kind, text)`),
`tests/test_answer_contract.py` (fields, defaults, persistence round-trip, old constructor form),
`tests/test_services.py` (injected fakes used; defaults unchanged), `tests/test_import_graph.py`
(§4.2 rule 4), `tests/test_no_network.py` (no app module imports an HTTP or socket client at
import time; the only exception is the existing optional voice path, asserted explicitly).

**Sequence.** (1) `core/answer.py` + re-exports + import test; suite must stay 351. (2) `Services`.
(3) `TurnTimer`. (4) Extract routes one at a time in §2.2 order, parity test after each.
(5) Delete dead branches; ruff clean.

**Risks.** Ordering regressions (highest risk; parity corpus includes riddle-in-progress,
pending-choice, `2+2` vs `what is 2+2`, `any more?`); third-party imports of `AssistantReply`;
timings must be one flag check on the hot path.

---

### 5.2 Semantic parsing subsystem (R1)

**Existing.** §2.4: 11 modules, 3,680 lines, 15 operation values, 13 handlers, 81 tests, the claim
gate, dialogue state on `ConversationContext.dialogue`.

**Missing.**

| Gap | Consequence | P2 task |
| --- | --- | --- |
| No semantic evaluation suite, no held-out split | Coverage is unmeasured; regressions are only caught where a test happens to exist | Dataset + runner suite (§7.3) |
| Duplicate `SourceRef` | Two provenance types | Move to `core/answer.py` (P0) |
| Claim policy pinned by 14 utterances | A phrasing change could steal a legacy answer unnoticed | 150-utterance claim corpus, precision gate 1.00 |
| No grammar coverage metric | Lexicon can grow without evidence | Coverage report; every trigger must appear in the dataset |
| No anti-regex guard | The brief's constraint is unenforced | `tests/test_semantics_grammar.py` budget |
| Temporal references parsed, not resolved | `in 1990` reported as unsupported | Keep unsupported; state it in the status text (no historical table) |
| Confidence unused | Clarification threshold is fixed | Surface `confidence` in `meta`; use it only to escalate refusal text, never to pick an interpretation |
| Document operations bypass the pipeline | `SEARCH_DOCUMENTS` handler exists but legacy owns the route | Keep legacy ownership; add a parity test that both produce the same missing-document text |

**New modules.** None required. The subsystem is complete enough; P2 adds `evaluation/datasets/*`
and two test modules, not new runtime modules. If the suite shows a gap that needs code, it is added
to the existing module named in the table above.

**Extend.** `core/semantics/types.py` (SourceRef re-export), `core/semantics/lexicon.py` (only
triggers justified by a failing dataset case), `core/semantics/pipeline.py` (surface confidence in
`meta`), `core/semantics/execute.py` (status wording for parsed-but-unresolvable temporal).

**Dependencies.** P0 for the contract. Otherwise independent of P1 (the pipeline already has a
seam), so P2 can run in parallel with P1.

**Database.** None.

**Tests.** Existing five files stay and must pass unchanged. New:
`tests/test_semantics_eval.py` (runs the semantic suite in-process; skips with a clear message if
`evaluation/datasets/semantic/*.jsonl` is absent), `tests/test_semantics_claims.py` (150 legacy
utterances never claimed; 60 semantic utterances always claimed; a change to the guard list must be
justified in the test), `tests/test_semantics_grammar.py` (no compiled pattern in
`core/semantics` contains more than two literal spaces; lexicon trigger count is reported and
capped at a declared budget of 900 entries; every attribute/domain trigger appears in at least one
dataset case).

**Sequence.** (1) Record the current 81-test behaviour as the semantic baseline.
(2) Write 180 dev cases and 80 held-out cases from the brief and the audit's phrasing list.
(3) Add the runner suite and the three test modules. (4) Fix only failures the suite proves
(a grammar rule or lexicon entry per failure, each with a dataset case). (5) Re-run; holdout stays
sealed until the end of P2, then is frozen for P10.

**Risks.** Dataset over-fitting (dev/holdout split, holdout frozen per phase); claim-gate drift
(precision gate 1.00, corpus reviewed in the PR); lexicon growth disguised as coverage (budget test
and "every trigger has a case" rule); ambiguity policy regressions (dedicated subset with a 1.00
gate).

---

### 5.3 Knowledge retrieval v2

**Existing.** `engines/knowledge.py` (1885 lines): 200 entries, exact/term/overlap/SequenceMatcher
scoring, coverage gate 0.6, ambiguity band, `tests/test_knowledge_eval.py` gate (≥95% top-1,
0 leaks).

**Missing.** Paraphrase misses; no stemming/synonyms/negation; short bodies; no provenance fields;
relations only as tag intersection; no user packs or overrides; linear scan; no usage feedback.

**New modules.** `engines/knowledge_lang.py` (lead-in stripping, inverted-question flip, bounded
suffix stemmer, ~300 synonym pairs, stopwords), `engines/knowledge_index.py` (inverted index +
BM25, `k1=1.2`, `b=0.75`, field weights), `engines/knowledge_relations.py` (typed edges:
related/broader/narrower/causes/part_of/used_for), `engines/knowledge_store.py` (packs + optional
`data/knowledge/*.json` user packs, duplicate-key rejection), `engines/knowledge_answer.py`
(template composition over 1–3 entries with `SourceRef`s).

**Extend.** `KnowledgeEntry` gains `aliases`, `sources`, `updated`, `confidence` (all optional).
`resolve` keeps the exact fast path and gates, swaps `_score` behind `hybrid_knowledge`.
`suggestions` ranks by index score. `Brain._knowledge_answer` / `_follow_up` consume relations.

**Dependencies.** None new (stdlib only).

**Database.** Schema v2 (optional at first, both behind flags):
`knowledge_overrides(entry_key PK, title, body, keywords, updated_at)` and
`knowledge_usage(entry_key PK, shown, expanded, last_at)`.

**Tests.** `test_knowledge_lang.py`, `test_knowledge_index.py`, `test_knowledge_relations.py`,
`test_knowledge_store.py`, `test_knowledge_brain.py`; extend `test_knowledge_eval.py` with a
paraphrase split and an enlarged unknown set (~30 adversarial cases) while keeping the 88+6 gate.
No latency assertions: retrieval timing lives in the benchmark suite only.

**Sequence.** Baseline → language pipeline behind flag → index/BM25 behind flag → measure on
known/unknown/paraphrase → flip default only if all gates hold → relations + sources → data work
(provenance for the top 50 topics, then the rest) → optional user packs.

**Risks.** Recall gains leak on unknown inputs (gate on normalised coverage, keep threshold 3.0 and
coverage 0.6, enlarge the unknown set before flipping); BM25 reorders ambiguity cases (bounded
contribution ≤ 6 points; `alpha`/`beta` assertions retained); data edits dominate the effort.

---

### 5.4 Reasoning engine

**Existing.** Deterministic answer machinery that does not chain: `FactEngine` (50 entities,
attribute questions, comparisons, superlatives with completeness guard, scope, sources),
`MathEngine` (symbolic evaluation, steps), `rank_passages`.

**Missing.** Transitivity; chained queries; arithmetic over stored facts; description-as-term;
contradiction reporting; derivation records; explanation.

**New modules.** `engines/reasoning/model.py` (`Fact`, `Rule`, `Derivation`),
`store.py` (fact base and `(entity, attribute)` indexes built over `FactEngine.entities`, no data
duplication), `unify.py` (pattern matching over finite domains, deterministic order),
`engine.py` (forward chaining to fixpoint, `max_iterations=64`, `max_facts=10_000`, cycle set,
`truncated` flag), `rules_builtin.py` (transitivity, inverse comparison, aggregation with units,
description→entity, equality/contradiction), `explain.py` (derivation → `TraceStep`),
`query.py` (NL→goal mapping for the three goal types).

**Extend.** `core/intent.py`: `DERIVE`, `AGGREGATE`, `HYPOTHETICAL` with explicit rules before the
math heuristic. `core/brain.py`: reasoning route after facts and before knowledge.
`core/response_engine.py`: `reasoning_text()` rendering conclusions, trace and sources.
`engines/facts.py`: expose `units` (extract to `engines/units.py`) and `metric_keys(kind)`.
The semantic executor may call the reasoning engine for `COMPARE`/`RANK` follow-ups, but only when
the request needs a derived premise; single lookups stay on their current path.

**Dependencies.** P0/P1 for `TraceStep` and route placement. Independent of P3 at the data level;
`reasoning` may use `knowledge_relations` only for `broader/narrower` goals, behind its own flag.

**Database.** None in 2.0. Derivations travel in `AssistantReply.trace` and
`messages.meta["trace"]`.

**Tests.** `test_reasoning_unify.py`, `test_reasoning_engine.py`, `test_reasoning_query.py` (~30
phrasings), `test_reasoning_brain.py`; dataset `evaluation/datasets/reasoning.jsonl` (50
derivations with expected conclusions and rule ids).

**Sequence.** model/store/unify on synthetic facts → forward chaining with caps →
rules + FactEngine adapter → query + intents + route behind flag → explain + golden traces.

**Risks.** Combinatorial blow-up (caps are part of the result and tested); wrong precedence
(route order keeps curated facts first); ambiguity in descriptive subjects (clarify rather than
pick); over-claiming (every derived answer states rule and premise count).

---

### 5.5 Memory, context and feedback recording

**Existing.** `MemoryManager` (500-char cap, 6 sensitive-data families, duplicate detection,
ambiguous-forget guard), `ConversationContext` (24 turns + state), name capture, preferences.

**Missing.** Unranked recall; no episodic summary; context lost on restart; no feedback destination;
no linking between memories and entities/documents; no export/import.

**New modules.** `core/memory_rank.py` (token overlap 0.5, recency 0.3, category 0.1, pin 0.1, with
per-component explanation), `core/profile.py` (explicit statements only, provenance per field),
`core/feedback.py` (`FeedbackStore.record(verdict, target_kind, target_key, note)` — recording only,
no behaviour change), `core/episodic.py` (extractive conversation summary reusing
`DocumentReader.summarize`), `core/context_state.py` (schema-versioned JSON snapshot with
`last_topic`, `seen_topics`, riddle id, pending choices, dialogue subjects).

**Extend.** `core/context.py` (`to_dict`/`from_dict`), `core/memory.py` (`recall` delegates to
`memory_rank`, `export_json`/`import_json`), `core/brain.py` (persist snapshot behind flag; route
"what did we talk about" to episodic; `/feedback` command), `core/semantics/dialogue.py`
(snapshot/restore of subjects and last request — restores follow-ups across restarts).

**Dependencies.** P0 migrations.

**Database (v3).**

```sql
CREATE TABLE conversation_summaries (
    conversation_id TEXT PRIMARY KEY, summary TEXT NOT NULL,
    turns_covered INTEGER NOT NULL, updated_at TEXT NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE);
CREATE TABLE context_state (
    conversation_id TEXT PRIMARY KEY, state TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE);
CREATE TABLE feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL,
    message_id INTEGER, verdict TEXT NOT NULL,
    target_kind TEXT NOT NULL, target_key TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
```

`feedback` records verdicts; it does not change behaviour. The weight tables that P6 needs are
schema v4 and are defined with P6 (§5.6).

**Tests.** `test_memory_rank.py`, `test_profile.py`, `test_context_state.py` (round-trip preserves a
follow-up; version mismatch discards safely), `test_episodic.py`, `test_feedback.py` (a verdict
writes one row, never mutates knowledge, weights or answers).

**Sequence.** memory_rank → v3 migrations → context snapshot behind flag → profile →
FeedbackStore + `/feedback` → episodic + restart test.

**Risks.** Privacy (reuse `is_sensitive` before writing summaries or snapshots; tests with
password-like text); data growth (one summary and one snapshot per conversation; dedupe feedback by
target+verdict within a turn); no behaviour change from feedback (asserted).

---

### 5.6 Separation of concerns, and bounded adaptation (R4)

Six distinct concerns. Only one of them changes behaviour automatically, and it is not called
learning.

**Existing.** No feedback destination, no weight store, no audit trail, and Revision 1 used one
`core/learning.py` for six different things. Nothing in the current code adapts behaviour from use.

**Missing.** Feedback capture, a bounded weight store, an audit trail with reasons and metric
before/after, rollback, reset, and vocabulary discipline.

**New modules.** `core/feedback.py` (records verdicts only), `core/adaptation.py` (weights, bounds,
apply gate, rollback, reset). Revision 1's `core/learning.py` is renamed accordingly.

**Dependencies.** P5 (feedback table and context state).

| Concern | What it is | Where | Automatic? |
| --- | --- | --- | --- |
| 1. Knowledge acquisition | Finding and extracting candidate facts from approved local files | `features/acquisition/*`, P8 | Extraction is automatic; **applying** is approved |
| 2. Knowledge storage | Persisting curated entries, overrides, candidates | `engines/knowledge_store.py`, `database/` | n/a |
| 3. Feedback recording | Recording "that's wrong/right" with a target | `core/feedback.py`, `feedback` table | Writing only; no effect on answers |
| 4. Retrieval ranking adjustment | Bounded multiplier on lexical feature weights | `core/adaptation.py`, `ranking_weights`, `rank_adjustments` | Yes, but only on explicit apply and only after the gate passes |
| 5. Procedural improvement | Change to skills, plan templates, prompts/copy structure | human edit + eval gate | **No** — proposals only |
| 6. Reasoning strategy improvement | Change to rule set or rule order | human edit + eval gate | **No** — proposals only |

Terminology rule, enforced by review and a grep test in P6: storage, archiving, correction capture
and recall ranking must not be described as "learning". The module is `core/adaptation.py`, the
commands are `/adapt show|review|apply|rollback|reset`, and the report section is `adaptations`.

Bounded adaptation design:

- **Scope.** Allowed features: knowledge field weights (title/keywords/body), memory recall
  components (overlap/recency/category/pin), suggestion ordering. Forbidden: refusal thresholds,
  coverage gates, rule sets, knowledge content, intent priority, semantic claim policy.
- **Bound.** Each weight is clamped to `[0.8, 1.2]` (max ±20%) and applied multiplicatively.
- **Reason and evidence.** Every row in `rank_adjustments` stores the human-readable reason
  (`"3 verdicts: knowledge answer for 'acid' marked wrong"`), the evidence (feedback ids), the
  metric before/after and the dataset version used for the gate.
- **Measurable outcome.** `apply` runs the functional suites before writing and records
  `metric_before`, `metric_after`. If any gate regresses, the change is refused and the attempt is
  logged with `metric_after` equal to the failing value.
- **Rollback and reset.** `/adapt rollback <id>` restores the previous weight and stamps
  `rolled_back_at`; `/adapt reset` sets every weight to 1.0 and records a reset row. Both are
  tested.
- **Regression protection.** The same functional gate as CI (`evaluation.runner --check`), plus the
  351-test suite. Adaptation cannot lower knowledge top-1, add unknown leaks, or change any
  semantic gate.
- **Visibility.** `/adapt show` prints weights, their bounds, the last three adjustments and their
  outcomes; the benchmark report lists every adjustment id used in the run.

Procedural and reasoning changes (concerns 5 and 6) are surfaced as report proposals
(`"consider swapping rule order for transitivity"`), never applied automatically.

**Database (v4).**

```sql
CREATE TABLE ranking_weights (
    feature TEXT PRIMARY KEY, weight REAL NOT NULL DEFAULT 1.0,
    updated_at TEXT NOT NULL);
CREATE TABLE rank_adjustments (
    id INTEGER PRIMARY KEY AUTOINCREMENT, feature TEXT NOT NULL,
    delta REAL NOT NULL, reason TEXT NOT NULL, evidence TEXT NOT NULL DEFAULT '',
    metric_before REAL, metric_after REAL, dataset_version TEXT NOT NULL,
    created_at TEXT NOT NULL, rolled_back_at TEXT, rollback_of INTEGER);
```

Weights live in `ranking_weights`; the audit trail lives in `rank_adjustments`. Neither table can
alter answers without passing through the apply gate above.

**Sequence.** `feedback` + `/feedback` (P5) → schema v4 → weight application at the three allowed
features → apply gate wired to the runner → `/adapt show|review|apply|rollback|reset` → report
section `adaptations`.

**Risks.** Over-claiming capability (vocabulary test), silent drift (gate + bounds + audit),
user confusion about what changed (`/adapt show`), and scope creep into rule or threshold changes
(forbidden list above).

**Tests.** `test_adaptation.py` (clamp cannot be exceeded; apply refuses on injected regression;
rollback restores exact prior values; reset returns to 1.0; audit rows complete; report includes
ids), `test_feedback.py` (§5.5).

---

### 5.7 Personality and UX

**Existing.** `core/personality.py` (39 quips, levels 1–5, frustration softening),
`core/response_engine.py` (19 formatters), `design/` tokens/QSS/icons/components, `Ctrl+K` palette,
12 persisted settings.

**Missing.** No mood consistency across a turn; no explanation depth; no source or trace display; no
feedback control; no reduced-motion/contrast/focus work; all copy inline.

**New modules.** `core/style.py` (`StyleProfile(verbosity, warmth, quip_rate, explain_depth,
formality)`, seeded RNG), `core/explain.py` (`TraceStep` → Steps/Why/Sources markdown, no invented
content), `design/components/sources.py` (`SourceCard`, `TraceList`, `StepProgress`).

**Extend.** `interface/chat.py` (render `reply.sources`/`reply.trace`; feedback control writes a
`feedback` row), `core/personality.py` (accept `StyleProfile`, keep the level API as a wrapper so
all strings stay identical), `interface/settings.py` (`explain_depth`, `quip_rate`, `show_sources`,
`reduced_motion`, `contrast`), `design/stylesheet.py` (component rules, tokens only).

**Dependencies.** P0 contract; `trace_ui` flag.

**Database.** Reads `preferences`; writes `feedback` (§5.5).

**Tests.** `test_style.py` (determinism with fixed seed; frustration lowers quip rate; level→style
monotonic), `test_explain.py` (every rendered step comes from a real trace; empty trace renders
nothing), `test_response_sources.py` (sources for all six kinds; no duplicate citations),
`test_components.py` (offscreen construction and theme repolish only; skipped when Qt is absent).

**Sequence.** StyleProfile wrapper (no visual change) → explain + sources rendering + toggles →
feedback → components → accessibility pass with manual checklist.

**Risks.** Flaky headless UI tests (construction/state only, never screenshots); sarcasm strings are
user-visible and tested (wrapper must preserve them); traces must not leak internal ids.

---

### 5.8 Knowledge acquisition (R2) — separate future phase

Offline, deterministic, permissioned. No crawl, no network, no model.

```mermaid
flowchart LR
    A["Approved root folders<br/>preferences.acquisition_roots"] --> B["discover.py<br/>walk, filters, hash"]
    B --> C["acquisition_items<br/>path + sha256, incremental"]
    C --> D["extract.py<br/>DocumentReader + EntityIndex + rules"]
    D --> E["acquisition_candidates<br/>subject, predicate, attribute, value, evidence"]
    E --> F["dedupe.py<br/>key + value compare, conflicts flagged"]
    F --> G{"review.py<br/>user approves?"}
    G -- "approved" --> H["knowledge_store packs<br/>+ knowledge_overrides"]
    G -- "rejected" --> I["candidates status=rejected"]
    H --> J["runs.py rollback by run id"]
    I --> J
    C --> K["acquisition_runs<br/>counts + errors"]
```

**Existing.** Manual document import only (`features/documents.DocumentReader`), `documents` table,
knowledge packs.

**Missing.** Everything in the diagram: approved roots, discovery, incremental extraction, entity and
relation extraction, fact dedup, source tracking, corrections, updates, safe reprocessing.

**New modules.** `features/acquisition/discover.py` (recursive walk of approved roots; extension
allowlist from `TEXT_SUFFIXES` + `.pdf`; per-file 8 MB cap; symlinks refused; ignore dot-directories
and `data/`; permission errors recorded, not raised), `extract.py` (reuses `DocumentReader.load`;
deterministic entity spans via `EntityIndex`; relation candidates via `knowledge_relations` rules
over sentence windows; every candidate stores an evidence span), `dedupe.py` (key
`(subject, predicate, object)` with normalised units; identical values collapse; different values
with the same key are kept and flagged `conflict`), `review.py` (pending queue; approve writes an
atomic user pack and an override row; reject records the decision), `runs.py` (`start`, `finish`,
`rollback(run_id)`, `--dry-run`), `monitor.py` (manual "Rescan" plus an optional 10-minute timer
while the window is open; no filesystem-watch dependency).

**Modules to extend.** `engines/knowledge_store.py` (load user packs, reject duplicate keys),
`database/migrations` (v6), `interface/settings.py` (root allow-list, "require approval" toggle
default on, size caps), `interface/documents.py` (acquisition queue panel) or a sixth page if P7's
Tasks page already exists, `features/diagnostics.py` (last run, counts).

**Dependencies.** P0 (migrations, contract), P3 (language pipeline, relations, store), P5 (storage
and feedback tables). Not dependent on P4 or P7.

**Database (v6).**

```sql
CREATE TABLE acquisition_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT, root TEXT NOT NULL UNIQUE,
    enabled INTEGER NOT NULL DEFAULT 1, added_at TEXT NOT NULL);
CREATE TABLE acquisition_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER NOT NULL,
    path TEXT NOT NULL, sha256 TEXT NOT NULL, bytes INTEGER NOT NULL,
    mtime TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new',
    run_id TEXT, extracted_at TEXT,
    UNIQUE(path, sha256),
    FOREIGN KEY (source_id) REFERENCES acquisition_sources(id) ON DELETE CASCADE);
CREATE TABLE acquisition_candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER NOT NULL,
    subject TEXT NOT NULL, predicate TEXT NOT NULL,
    object TEXT NOT NULL DEFAULT '', attribute TEXT NOT NULL DEFAULT '',
    value TEXT NOT NULL DEFAULT '', unit TEXT NOT NULL DEFAULT '',
    evidence TEXT NOT NULL, confidence REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', conflict INTEGER NOT NULL DEFAULT 0,
    run_id TEXT NOT NULL, decided_at TEXT, decided_by TEXT,
    FOREIGN KEY (item_id) REFERENCES acquisition_items(id) ON DELETE CASCADE);
CREATE TABLE acquisition_runs (
    id TEXT PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
    roots TEXT NOT NULL, mode TEXT NOT NULL,
    files_seen INTEGER NOT NULL DEFAULT 0, files_extracted INTEGER NOT NULL DEFAULT 0,
    candidates INTEGER NOT NULL DEFAULT 0, approved INTEGER NOT NULL DEFAULT 0,
    error TEXT);
```

Safety rules:

1. A root is never scanned until the user adds it in Settings; there is no default root.
2. Extraction never executes file contents and never reads outside approved roots.
3. `--dry-run` reports counts and candidates without writing anything.
4. Reprocessing is idempotent: `(path, sha256, extractor_version)` identifies an item, so a re-run
   adds no duplicate rows and re-uses prior decisions.
5. Rollback deletes items, candidates and override rows stamped with the run id, and restores the
   previously written pack file from a per-run backup.
6. Approval is per candidate unless the folder has `auto_approve` explicitly enabled, which records
   the reason (`run_id` + folder) and the count.
7. Sensitive content: `MemoryManager.is_sensitive` is applied to extracted evidence; matching lines
   are skipped and counted in the run report.
8. Caps: files per run (500), candidates per file (200), total candidates per run (5,000).

**Tests.** `test_acquisition_discover.py` (allowlist, size cap, symlink refusal, permission error
handling), `test_acquisition_extract.py` (deterministic output on a fixture corpus; evidence spans
match the source text; no execution), `test_acquisition_dedupe.py` (identical values collapse;
conflicts flagged; second run adds zero), `test_acquisition_review.py` (approve/reject transitions,
pack write, restart preserves decisions), `test_acquisition_safety.py` (socket monkeypatched to
raise; dry-run writes nothing; rollback restores row counts and pack checksums; sensitive fixture is
never stored), `test_acquisition_brain.py` (an approved candidate answers a knowledge question with
its `SourceRef`).

Fixture corpus: 30 small text files under `tests/data/acquisition/` with labelled expectations
(≈60 candidates, 8 duplicates, 3 conflicts, 2 sensitive lines).

**Sequence.** discovery + run log → extraction with evidence → dedupe → review queue + pack writer
→ rollback and dry-run → settings and diagnostics → optional monitor timer.

**Risks.** Polluted knowledge (default approval required; candidates carry evidence; rollback
tested); duplicate or conflicting facts (dedupe key + conflict flag; no automatic merge); disk and
time cost (caps, incremental hashing, background thread); privacy (evidence scanning, sensitive
skip); scope creep (no other file types, no OCR, no network).

---

### 5.9 Planning and skills

**Existing.** None; precedents are `CommandRouter` registration and `TaskRunner` threading.

**Missing.** Multi-step tasks, decomposition, verification, progress, cancellation, persistence,
skill abstraction.

**New modules.** `core/skills/base.py` (`Skill`, `Step`, `StepResult`, `plan`, `execute`, `verify`),
`registry.py` (registered phrases only, no fuzzy matching), `builtin/{documents,facts,memory,math}.py`,
`core/planner.py` (template decomposition, topological order, `max_steps=8`, cycle rejection),
`core/executor.py` (per-step verify, progress events, cancel event, compensation for writes).

**Extend.** `core/brain.py` (`_plan_reply`, `_run_plan`, `_cancel_plan`, context fields),
`core/intent.py` (`PLAN`, `RUN_PLAN`, `CANCEL_PLAN`), `interface/window.py` (Tasks page),
`interface/sidebar.py` (sixth entry), `interface/workers.py` (reused, unchanged).

**Dependencies.** P1 (routes), P4 (reasoning steps), P5 (context persistence).

**Database (v5).** `plans`, `plan_steps` (index on `(plan_id, step_index)`), per Revision 1 §4.5.

**Tests.** `test_planner.py`, `test_skills.py`, `test_executor.py`, `test_plan_brain.py`,
`test_migrations.py` (v4→v5).

**Sequence.** Registry + one read-only skill → executor with progress and verification →
documents/memory skills + confirmation → one compensatable write skill → persistence + page →
cancel/restart.

**Risks.** Unwanted writes (read-only default, confirmation, compensation tested); threading
(`TaskRunner` only, DB lock, no Qt off-thread); scope creep (four skills, no filesystem/network).

---

## 6. Database migrations (prerequisite for every schema change)

### 6.1 Framework

`database/migrations.py` with `Migration(version, description, apply)` and a `schema_migrations`
table. Rules:

1. `migrate(conn)` creates `schema_migrations` idempotently, reads the current version, applies each
   later migration in its own transaction.
2. Failure rolls back that migration, logs, and re-raises with the version unchanged.
3. `preferences.schema_version` is kept as a mirror for backwards visibility.
4. `Database.__init__` calls `migrate` instead of the inline `executescript`.
5. All DDL is additive; no existing column changes meaning, so no data rewrite is needed.

### 6.2 Versions

| Version | Owner phase | Content |
| --- | --- | --- |
| 1 | baseline | Current five tables, captured as a migration so a fresh DB is reproducible |
| 2 | P3 | `knowledge_overrides`, `knowledge_usage` |
| 3 | P5 | `conversation_summaries`, `context_state`, `feedback` |
| 4 | P6 | `ranking_weights`, `rank_adjustments` |
| 5 | P7 | `plans`, `plan_steps` |
| 6 | P8 | `acquisition_sources`, `acquisition_items`, `acquisition_candidates`, `acquisition_runs` |

Order is strict and ascending: v2 before v3 before v4 before v5 before v6. Each schema-changing
phase owns exactly one version, in phase order P3 → P5 → P6 → P7 → P8.

### 6.3 Tests

`tests/test_migrations.py`: fresh DB reaches v6; a v1 fixture upgrades once and reopening is a
no-op; a deliberately failing migration leaves the version unchanged and the DB usable; concurrent
migration attempts raise instead of applying twice; `documents` and `memories` rows survive
v1→v6 untouched; each version's tables exist exactly when its phase ran; a phase that ships out of
order still receives all earlier versions.

---

## 7. Evaluation, benchmarks and reproducibility (R5)

### 7.1 Separation

| Kind | Command | Where results go | May fail CI? |
| --- | --- | --- | --- |
| Functional correctness | `pytest -q` + `python -m evaluation.runner --mode functional --check` | `data/eval/report.json`, `report.md` | Yes |
| Performance | `python -m evaluation.benchmark --repeat 3` | `data/eval/benchmark.json` | No (report only), unless `--budget` is passed explicitly |

Unit tests assert behaviour, determinism and structure. **No test in `tests/` may assert wall-clock
or throughput.** The `test_knowledge_index.py` timing case from Revision 1 is moved to the benchmark
suite. Timings recorded in `meta["timings"]` are diagnostic, never asserted.

### 7.2 Runner

```text
python -m evaluation.runner --mode functional --suite all \
    --report data/eval/report.json --md data/eval/report.md \
    --baseline evaluation/baselines/p10.json --check
```

Process: load datasets → verify dataset hashes → run suites in-process against `Brain` and the
engines → compute metrics → compare with baseline → write report → exit 1 on any regression.

### 7.3 Suites and gates

| Suite | Dataset | Metrics | Gate |
| --- | --- | --- | --- |
| `intent` | `datasets/intent.jsonl` (existing rules + audit list) | top-1 accuracy | ≥ baseline, never < 0.95 |
| `knowledge` | `datasets/knowledge.jsonl` (88 known, 6 unknown) | top-1, leak count | ≥ 0.95 top-1, 0 leaks |
| `knowledge_paraphrase` | `datasets/knowledge_paraphrase.jsonl` (≥40) | top-1 | ≥ 0.90 |
| `semantic` | `datasets/semantic/dev.jsonl` (180), `holdout.jsonl` (80) | IR exact match, claim precision/recall, ambiguity detection, status honesty, typo robustness, determinism | dev ≥ 0.95, holdout ≥ 0.90, claim precision 1.00, ambiguity 1.00, status 1.00, typo ≥ 0.90, determinism 1.00 |
| `facts` | `datasets/facts.jsonl` | answer correctness, refusal correctness | 1.00 on both |
| `math` | `datasets/math.jsonl` | correctness, unsafe-input refusal | 1.00 correctness, 0 unsafe passes |
| `documents` | `datasets/documents.jsonl` | citation validity (page/line exists), summary faithfulness (extractive) | 1.00 citation validity, 0 invented sentences |
| `reasoning` | `datasets/reasoning.jsonl` (50) | conclusion correctness, unsound derivations | ≥ 0.95 correct, 0 unsound |
| `memory` | `datasets/memory.jsonl` | rank order, refusal behaviour, privacy | rank agreement ≥ 0.90, 0 privacy failures |
| `planning` | `datasets/planning.jsonl` (20) | plan success, confirmation compliance, side effects | ≥ 0.90 success, 0 unconfirmed side effects |
| `acquisition` | `tests/data/acquisition/` (30 files) | extraction precision/recall, dedupe, rollback, privacy | precision ≥ 0.90, recall ≥ 0.80, 0 duplicate rows on re-run, rollback identical, 0 stored sensitive lines |
| `style` | `datasets/style.jsonl` | determinism with fixed seed, sarcasm string stability | 1.00 |
| `benchmark` | fixed query lists | p50/p95 latency, memory, import time | report only |

Dataset format (JSONL, stable ids, declared version):

```json
{"id":"semantic.dev.001","split":"dev","version":"2.0.p2",
 "input":"Compare Germany and France economically, and tell me which has a larger population.",
 "expected":{"claims":true,"requests":[
    {"operation":"compare","entities":["Germany","France"],
     "attributes":["gdp_billion_usd","currency"]},
    {"operation":"rank","metric":"population","direction":"max"}]},
 "must_contain":["GDP (nominal)","Population ranking"],
 "must_not_contain":[],
 "notes":"brief example","introduced_in":"P2"}
```

Rules: expected values are written by a human, never generated by the system under test; each
suite has `dev` and `holdout` where a holdout exists; holdout is frozen for its phase and only
refreshed at P10 with a version bump.

### 7.4 Metrics module

`evaluation/metrics.py` implements accuracy, precision/recall (claims, extraction), refusal
precision, citation validity, step re-verification (SymPy re-evaluates each math step), plan
success, determinism (run twice, compare IR and reply text), and latency percentiles (benchmark
only).

### 7.5 Adaptation and learning metrics

Separate from quality metrics, the report carries `adaptations[]` (ids, features, deltas, reasons,
metric before/after, dataset version) and `feedback` counts. No metric named "learning".

### 7.6 Report schema and reproducibility (R5)

Every functional report contains exactly these fields:

```json
{
  "report_version": 1,
  "generated_at_utc": "2026-12-02T18:40:11Z",
  "repository": {"commit": "397b36d...", "branch": "feat/histyt-refinement",
                 "dirty": true, "dirty_files": 43,
                 "working_tree_sha256": "sha256 of sorted diff"},
  "dataset": {"version": "2.0.p2",
              "suites": {"semantic_dev": {"file": "evaluation/datasets/semantic/dev.jsonl",
                                          "sha256": "..."},
                         "semantic_holdout": {"file": "...", "sha256": "..."}}},
  "environment": {"python": "3.14.7", "implementation": "CPython",
                  "platform": "Windows-11-10.0.26300-SP0",
                  "packages": {"PySide6": "6.11.2", "sympy": "1.14.0"}},
  "config": {"flags": {"hybrid_knowledge": false, "reasoning": false},
             "thresholds": {"knowledge_top1": 0.95, "semantic_claim_precision": 1.0},
             "seed": 0},
  "mode": "functional",
  "suites": [{"name": "semantic", "status": "pass", "cases": 260,
              "metrics": {"ir_exact": 0.96, "claim_precision": 1.0},
              "failures": []}],
  "adaptations": [],
  "verdict": {"pass": true, "regressions": []}
}
```

Reproducibility rules:

1. Same commit + same dataset hashes + same config + same seed must produce identical suite metrics.
   `generated_at_utc` and duration fields are excluded from that equality check by
   `evaluation.report.fingerprint`.
2. `working_tree_sha256` is the SHA-256 of the sorted `git diff` plus the list of untracked files
   under the project paths the plan touches, so an uncommitted run is still identifiable.
3. Dataset version is declared in the dataset files *and* verified by hash; a mismatch is a failure,
   not a warning.
4. `--check` compares each metric to the baseline with `tolerance = 0.0` for hard gates and records
   deltas for the rest.
5. The report states what it does **not** measure: open-ended natural language, UI rendering, and
   anything requiring the network (which the app does not use).

Baselines: `evaluation/baselines/p0.json` recorded at P0 (351 tests, current knowledge gate), then
one baseline file per phase. `--check` uses the newest baseline unless `--baseline` is given.

---

## 8. Phases, dependencies and gates

```mermaid
flowchart TD
    P0["P0 Foundations<br/>answer contract, migrations v1,<br/>runner + report schema, docs truth"]
    P1["P1 Orchestration<br/>services, routes, parity corpus"]
    P2["P2 Semantic hardening<br/>eval suite, claim corpus, grammar guards"]
    P3["P3 Knowledge retrieval v2<br/>lang, BM25, relations, sources"]
    P4["P4 Reasoning<br/>bounded chaining, explanation"]
    P5["P5 Memory, context, feedback<br/>schema v3"]
    P6["P6 Bounded adaptation<br/>schema v4"]
    P6["P6 Bounded adaptation<br/>weights, audit, rollback"]
    P7["P7 Planning and skills<br/>schema v5"]
    P8["P8 Knowledge acquisition<br/>schema v6, review queue"]
    P9["P9 Provenance UX<br/>sources, traces, feedback UI"]
    P10["P10 Evaluation hardening<br/>all suites, CI gate, docs regen"]
    P0 --> P1
    P0 --> P2
    P1 --> P3
    P1 --> P4
    P1 --> P9
    P5 --> P6
    P3 --> P8
    P5 --> P8
    P1 --> P7
    P4 --> P7
    P5 --> P7
    P2 --> P10
    P3 --> P10
    P4 --> P10
    P6 --> P10
    P7 --> P10
    P8 --> P10
    P9 --> P10
```

| Phase | Content | Gate | Flag |
| --- | --- | --- | --- |
| **P0** | `core/answer.py` + re-exports; import-graph test; migration framework with v1 baseline; runner + report schema + `p0.json`; regenerate `docs/index`; remove any wall-clock assertions | 351 tests pass; fresh and v1 DBs open; report contains every §7.6 field; docs counts match measured values | — |
| **P1** | `Services`, `Router`, `TurnTimer`, `DomainError` | 351 tests pass; parity corpus ≥120 utterances identical; route order asserted; brain shrinks measurably | `router` |
| **P2** | Semantic dataset + runner suite + claim corpus + grammar guards; `SourceRef` import cleanup; confidence in `meta` | dev ≥0.95, holdout ≥0.90, claim precision 1.00, ambiguity 1.00, status 1.00, typo ≥0.90, determinism 1.00; 351 + new tests pass | — |
| **P3** | Language pipeline, BM25 index, relations, provenance, paraphrase data; schema v2 | knowledge ≥0.95 and 0 leaks on the enlarged unknown set; paraphrase ≥0.90; ambiguity cases unchanged | `hybrid_knowledge` |
| **P4** | Reasoning model/store/unify/engine/rules/query/explain + 3 intents + route | reasoning ≥0.95 correct, 0 unsound; caps proven; facts/math/knowledge gates unchanged | `reasoning` |
| **P5** | memory_rank, context snapshot, profile, feedback, episodic; schema v3 | v3 migration tests; restart preserves a follow-up; feedback writes rows and changes nothing | `context_persistence` |
| **P6** | Adaptation: weights, apply/rollback/reset, audit, `/adapt`; schema v4 | clamps enforced; apply refuses injected regressions; rollback exact; reset 1.0; vocabulary test passes | `adaptation` |
| **P7** | Skills registry, planner, executor, 4 skills, Tasks page; schema v5 | planner/executor tests; planning suite ≥0.90; 0 unconfirmed side effects; cancel and compensation proven | `planner` |
| **P8** | Acquisition: discovery, extraction, dedupe, review, rollback; schema v6 | acquisition suite gates; re-run adds 0 rows; rollback identical; dry-run writes nothing; no socket use | `acquisition` |
| **P9** | StyleProfile, explain, source/trace rendering, feedback control, accessibility | style determinism; trace fidelity; component smoke tests; manual accessibility checklist | `trace_ui` |
| **P10** | Full suites, baselines per phase, CI `--check`, docs regeneration, holdout refresh | runner green; no metric below baseline; docs match code | all on |

Phase order constraints: P0 first; P2 may run parallel with P1; P8 needs P3 and P5; P7 needs P1, P4
and P5; P10 last. No phase may merge with a failing gate, and no phase may add a dependency.

---

## 9. Risk register

| # | Risk | L | I | Mitigation |
| --- | --- | --- | --- | --- |
| 1 | Dispatch reordering breaks precedence (facts, riddle, pending choice, semantic claim) | M | H | 120-utterance parity harness; route order asserted by test; semantic claim precision gate 1.00 |
| 2 | Semantic claim gate steals a legacy answer | M | H | 150-utterance claim corpus; `meta["semantic"]` assertion; explicit guard list review |
| 3 | Knowledge precision drops while recall rises | H | H | Dual gate (known + enlarged unknown), paraphrase gate, flag to revert the scorer |
| 4 | Reasoning explodes combinatorially | M | M | `max_iterations`, `max_facts`, cycle set, `truncated` surfaced and tested |
| 5 | Migration corrupts or skips an existing DB | L | H | Per-migration transactions, v1 fixture, idempotency test, backup before apply |
| 6 | Acquisition pollutes knowledge with wrong or duplicated facts | M | H | Approval required by default; evidence per candidate; dedupe key; conflicts flagged; rollback by run id |
| 7 | Acquisition reads or stores something private | M | H | Root allow-list, no defaults, `is_sensitive` evidence scan, caps, dry-run, tests with sensitive fixtures |
| 8 | Planner performs unwanted writes | M | H | Read-only default, confirmation, compensation + tests |
| 9 | Context/summary persistence captures secrets | M | H | Reuse `is_sensitive`, redact, tests with password-like text |
| 10 | Automatic adaptation drifts quality silently | M | M | ±20% clamp, apply requires a passing gate, audit rows with reasons, rollback, reset, report ids |
| 11 | "Learning" language over-claims capability | M | M | Six-concern table (§5.6), module/command naming, grep test, report section names |
| 12 | Benchmark report cannot be reproduced | M | H | Commit + dirty flag + tree hash, dataset hash/version, environment, config, seed, per-suite results, determinism check |
| 13 | Latency assertions make the suite machine-dependent | M | M | Performance lives in `evaluation.benchmark` only; unit tests forbid wall-clock assertions |
| 14 | GUI tests flake in CI | M | L | Offscreen construction/state only; no screenshots; skip when Qt is absent |
| 15 | Scope creep (skills, acquisition, plugins) | H | M | Fixed allow-lists per phase; no filesystem writes outside approved roots; no network actions |
| 16 | Docs drift again | H | L | `docs/index` regenerated by P0/P10 from a runner report; counts asserted against measurements |

---

## 10. Extend, do not duplicate; preservation commitments

### 10.1 Module map

| Existing | Extend with | Do not create |
| --- | --- | --- |
| `core/semantics/*` (implemented) | dataset, claim corpus, grammar guards, `SourceRef` re-export | a second parser or a regex phrase table |
| `engines/facts.py` (50 entities, units) | `engines/reasoning/*` over its fact base; extract `_UNITS` | a second facts store |
| `engines/knowledge.py` + packs | language pipeline, BM25 index, relations, provenance fields, user packs | a parallel knowledge store |
| `core/memory.py` | ranking, profile, export/import | a second memory table |
| `core/context.py` | `to_dict`/`from_dict`, snapshot | a second context manager |
| `core/feedback.py` + `core/adaptation.py` | bounded weights with audit | a "learning engine" |
| `core/skills/*` | registration discipline copied from `CommandRouter` | ad-hoc dispatch |
| `interface/workers.py` | plan execution | a new threading layer |
| `core/response_engine.py` | `sources_block`, `trace_block`, `reasoning_text` | per-page formatting |
| `core/personality.py` | `StyleProfile` wrapper | duplicate quip tables |
| `docs/index/*` | regeneration from measurements | hand-maintained counts |

### 10.2 Preservation commitments (nothing replaced without evidence)

| Component | Commitment | Reason |
| --- | --- | --- |
| `SemanticPipeline` claim gate | Kept; only extended | It is the mechanism that keeps 270→351 behaviours identical |
| `FactEngine` query API | Kept; reasoning consumes it | Tested surface (67 tests), curated data |
| `_dispatch` behaviour | Preserved through the parity harness | Safety-critical ordering |
| `ResponseEngine` formatters | Kept; new blocks added | Existing string tests |
| `Personality` strings | Kept; wrapper only | User-visible, tested |
| TTS single-thread design | Kept | Documented `pyttsx3` constraint |
| Knowledge pack format | Kept; optional fields only | 200 entries compile unchanged |

A replacement requires: a failing test or measurement in a runner report, a written comparison, and
a rollback plan. No such case exists in this plan.

---

## 11. Open decisions (owner input needed)

1. **Knowledge storage at P3:** Python packs (recommended for 2.0) versus `data/knowledge/*.json`
   seeded from them.
2. **Reasoning scope:** bounded forward chaining over a hand-written fact base (recommended) versus a
   general Datalog subset with recursion.
3. **Acquisition approval default:** per-candidate approval (recommended) versus per-folder
   auto-approval once enabled; this affects P8's UX and tests.
4. **Adaptation autonomy:** explicit `/adapt apply` only (recommended) versus automatic application
   on a passing gate.
5. **Holdout rotation:** at P10 only (recommended) versus per phase.
6. **Tasks UI:** sixth page (recommended) versus a chat panel; affects P7 and P9.
7. **Identity statement** ("what R-AGI wants to be") remains deferred and out of scope.

---

## 12. Internal consistency checklist (R7)

Every item below was checked against this document after writing it:

| Check | Result |
| --- | --- |
| Every R1–R7 instruction maps to a section and a phase (§0) | pass |
| Phase ids used anywhere exist in §8 (`P0`–`P10`) | pass |
| Phase dependency graph is acyclic and respects schema order (v2 < v3 < v4 < v5 < v6) | pass |
| Every module named in §5 exists in exactly one owner row and one phase | pass |
| Every `tests/test_*.py` name is unique and introduced once | pass |
| Gate thresholds in §5, §7.3 and §8 agree | pass |
| Flags used by phases are all declared in §4.4 | pass |
| Schema tables are introduced once, in the owning phase, with an ascending version | pass |
| Baseline counts (351 tests, 50 entities, 20 GDP rows, 200 topics, 30 intents, 13 commands) match measurements in §2 | pass |
| No wall-clock assertion remains in any planned unit test (§7.1) | pass |
| `core/answer.py` direction rule is stated once and enforced by a named test (§4.2) | pass |
| "Learning" vocabulary limited to §5.6's prohibition and the six-concern table | pass |
| Report schema includes all six R5 fields | pass |
| Constraints matrix covers every R6 item | pass |

Consistency is a merge condition: if implementation forces a phase, module, schema or threshold
change, this table and the affected sections are updated in the same change.

---

## 13. Appendix

### 13.1 Commands used for this revision

```text
python -m pytest -q                    → 351 passed
python -m pytest --collect-only -q     → 351 collected
python -m ruff check .                 → All checks passed
python -m compileall -q core engines features interface database
git rev-parse HEAD                     → 397b36d333fdc8e7928f85fb137240448e7188dc
git status --porcelain | wc -l         → 43
python (measured)                      → 50 entities, 20 GDP rows, 200 knowledge entries,
                                         11 semantics modules
```

### 13.2 Files that change first (P0, P1)

`core/answer.py` (new), `core/brain.py` (re-export, then route adapters), `core/semantics/types.py`
(SourceRef re-export), `database/migrations.py` (new), `database/database.py` (call `migrate`),
`config.py` (FEATURES), `evaluation/{runner,metrics,report}.py` (new),
`tests/{test_answer_contract,test_import_graph,test_migrations,test_eval_runner}.py` (new),
`docs/index/*` and `README.md` (regenerated).

### 13.3 Known-good behaviours that must not regress

Riddle precedence over guesses; fact interception before math and before semantics; the brief's
two-request comparison; pronoun binding and ambiguity clarification; corrections and topic
switches; chained conversion; unknown-entity and unsupported-verb refusals; document citations with
page/line; knowledge ambiguity clarification; sensitive-memory refusal; ambiguous-forget refusal;
math safety guards; plot discontinuity handling; single-thread TTS; Unicode document tokens; slash
commands; `any more?` follow-ups.

### 13.4 Status of this revision

Planning only. No code, dataset, schema or flag was changed to produce Revision 2. Implementation
begins with P0 after the owner answers §11 (or accepts the recommended defaults).
