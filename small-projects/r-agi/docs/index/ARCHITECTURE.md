# R-AGI Architecture

Generated 2026-12-01 from source; updated 2026-12-03 for P1, which moved turn
dispatch out of `core/brain.py` into `core/router.py` and engine construction
into `core/services.py`.
Line references point at the indexed revision. Where a claim is inferred rather
than executed, it is marked **source-verified** or **not run-verified**.
References into `core/brain.py` name the method instead of a line number: P1
rewrote that file (1,236 → 362 lines), so only the modules it did not rewrite
carry line numbers here.
Counts live in `docs/index/CODEBASE_INDEX.md`, which is generated; this file
explains runtime ordering and is edited by hand.

## 1. Architectural summary

R-AGI is a layered desktop application with a strict dependency direction:

```text
┌──────────────────────────────────────────────────────────────┐
│ interface/  PySide6 screens, navigation, dialogs, workers    │
├──────────────────────────────────────────────────────────────┤
│ design/     tokens, theme manager, QSS, icons, components    │
├──────────────────────────────────────────────────────────────┤
│ core/       Brain, router, services, intent, context, memory │
│ core/semantics/  parse → dialogue → execute → compose        │
│ core/answer.py   AssistantReply, SourceRef, TraceStep (leaf) │
│ core/router.py   the dispatch precedence table               │
│ core/services.py engine construction, one graph, one owner   │
├──────────────────────────────────────────────────────────────┤
│ engines/    knowledge, facts, math, conversation, commands    │
│ features/   documents, diagnostics, voice                    │
├──────────────────────────────────────────────────────────────┤
│ database/   migrations (schema owner), repositories          │
│ config.py   paths, defaults, logging                         │
├──────────────────────────────────────────────────────────────┤
│ evaluation/ runner, benchmark, report (imports the app; the  │
│             app never imports it)                            │
└──────────────────────────────────────────────────────────────┘
```

`core/brain.py` imports no Qt and no network library (`core/brain.py:1-41`). The GUI
calls it on a worker thread. `design/` is a UI layer but `engines/mathematics.py`
imports `design.tokens` only to pick plot colours (`engines/mathematics.py:25-35`),
which is the one engine→design edge.

```mermaid
flowchart TD
    A["main.py<br/>QApplication + Database"] --> B["interface/window.py<br/>MainWindow"]
    B --> C["interface/chat.py<br/>ChatPage"]
    B --> D["interface/documents.py<br/>DocumentsPage"]
    B --> E["interface/knowledge.py<br/>KnowledgePage"]
    B --> F["interface/diagnostics.py<br/>DiagnosticsPage"]
    B --> G["interface/settings.py<br/>SettingsPage"]
    B --> H["interface/sidebar.py<br/>Sidebar"]
    C --> I["interface/workers.py<br/>TaskRunner / QThreadPool"]
    I --> J["core/brain.py<br/>Brain.respond"]
    J --> K["core/intent.py<br/>IntentClassifier"]
    J --> S["core/semantics/<br/>pipeline"]
    J --> L["engines/*<br/>knowledge, facts, math, conversation, commands"]
    J --> M["features/documents.py<br/>DocumentReader + rank_passages"]
    J --> N["core/memory.py<br/>MemoryManager"]
    J --> O["features/diagnostics.py<br/>Diagnostics"]
    J --> P["database/database.py<br/>Database (RLock + WAL)"]
    J --> AA["core/answer.py<br/>AssistantReply / SourceRef / TraceStep"]
    P --> AB["database/migrations.py<br/>schema v1 → head"]
    S --> AA
    X["evaluation/<br/>runner · benchmark · report"] -.->|"reads, never written to"| J
    B --> Q["design/theme_manager.py<br/>ThemeManager"]
    Q --> R["design/stylesheet.py<br/>generated QSS"]
    G --> Q
```

## 2. Startup sequence

```mermaid
sequenceDiagram
    autonumber
    participant OS
    participant Main as main.py
    participant Config as config.py
    participant DB as Database
    participant Theme as ThemeManager
    participant Win as MainWindow
    participant Brain as Brain
    OS->>Main: python main.py
    Main->>Config: configure_logging()
    Main->>Config: ensure_directories()
    Main->>Main: import PySide6 (friendly error if absent)
    Main->>Main: QApplication, Fusion style, app font
    Main->>DB: Database(data/r_agi.sqlite3)
    DB-->>Main: schema v4 + WAL + preferences
    Main->>DB: get_preference("theme"), get_float("font_scale")
    Main->>Theme: set_mode(), set_scale(), attach(app)
    Theme->>Theme: build palette + QSS + tinted SVG assets
    Main->>Win: MainWindow(database, theme_manager)
    Win->>Brain: Brain(database)
    Brain-->>Win: engines, commands, personality, context store
    Win->>Win: build pages, connect signals, shortcuts
    Win->>DB: list_conversations() or create_conversation()
    Win->>OS: show() and app.exec()
```

Evidence: `main.py:47-124`; `config.py:86-99,134-164`;
`database/database.py:128-158`; `design/theme_manager.py:33-151`;
`interface/window.py:39-120`.

At startup the database seeds only `schema_version` and `created_at`
(`database/database.py:146-157`). Default preferences are declared in
`config.py:45-58` but are not bulk-inserted: each read passes an explicit fallback
(for example `db.get_bool("document_citations", True)` in `Services.build`), and
the Settings reset action walks `DEFAULT_SETTINGS` (`interface/settings.py:674`).
`MainWindow` constructs one `Brain`, one `TaskRunner(max_threads=3)` and one
`VoiceService` (`interface/window.py:48-50`), then builds the eight pages and the
sidebar (`interface/window.py:67-120`).

## 3. One chat turn, end to end

This is the primary execution path. The GUI thread never runs the engine.

```mermaid
sequenceDiagram
    autonumber
    participant User
    participant Chat as ChatPage
    participant Pool as TaskRunner / Worker
    participant Brain
    participant Intent as IntentClassifier
    participant Router as core/router.py
    participant Engine as route handler
    participant DB as Database
    User->>Chat: text + Enter
    Chat->>Chat: validate, clear composer, append user bubble
    Chat->>Pool: run(Brain.respond, text, conversation_id)
    Pool->>Brain: respond(text, conversation_id)
    Brain->>DB: add_message(user)
    Brain->>Intent: classify(text)
    Intent-->>Brain: IntentMatch(intent, confidence, entities)
    Brain->>Brain: context.record_user + ensure title
    Brain->>Router: _safe_dispatch(turn, timer)
    Router->>Router: routes in order (pending → riddle → facts → semantic → …)
    Router->>Engine: first route that answers
    Engine-->>Router: AssistantReply
    Router-->>Brain: AssistantReply
    Brain->>DB: add_message(assistant) when persist=True
    Brain-->>Pool: AssistantReply
    Pool-->>Chat: queued signal on GUI thread
    Chat->>Chat: render bubble, refresh header, emit updates
    Chat-->>User: reply, optional TTS/action
```

Evidence: `interface/chat.py:409-459`; `interface/workers.py:60-104`;
`core/brain.py` `respond`; `core/router.py:152-167`;
`database/database.py:266-300`.

### 3.1 Exact ordering inside `Brain.respond`

1. Trim input; empty input returns a prompt without persistence.
2. Truncate to `MAX_INPUT_CHARS = 4000` (`core/brain.py:43`).
3. Start a `TurnTimer` (`core/pipeline.py`), bind
   `threading.local().conversation_id` and fetch the conversation context.
4. Persist the user message **before** classification (`_store_message`).
5. Classify (`core/intent.py:149-203`), then mark the `classify` stage.
6. Record the turn and set the conversation title from the first user message
   (`_ensure_title`, `core/brain.py:227`).
7. Build a `Turn(text, match, context)` and hand it to `_safe_dispatch`
   (`core/brain.py:207`) → `Router.dispatch` (`core/router.py:152`).
8. Persist the assistant reply only when `reply.persist` and text is non-empty;
   then mark the `persist` stage.
9. Record the assistant turn in the context even when the reply was not
   persisted.
10. Report the finished turn to `SemanticPipeline.observe`, which records the
    subjects, operation and requirements for pronoun bindings on later turns.
    This runs for every reply, including ones the semantic layer declined.
11. Attach diagnostic stage timings to `reply.meta["timings"]` (`classify`,
    `route.<name>`, `persist`, `total`). Nothing reads them; no test asserts a
    duration.

A reply carries `text`, `kind`, `action`, `payload`, `image_path`, `persist` and
`meta` (`core/answer.py`). The GUI reacts to `action` values such as
`clear_chat`, `open_diagnostics`, `open_settings` and `exit`
(`interface/chat.py:448-459`; `interface/window.py:372-405`).

## 4. Dispatch order (and why it matters)

The precedence rules are data: an ordered tuple of `Route` records built in
`Router._build_routes` (`core/router.py:185`). A route
with an empty intent tuple is always considered and returns `None` to pass the
turn on. The first route that returns a reply wins, and `Router.dispatch`
records its name on the turn (`core/router.py:152`).

| # | Route | Answers |
| --- | --- | --- |
| 1 | `pending_clarification` | a numbered answer or topic name while `pending_choices` is set |
| 2 | `riddle` | hint, guess, reveal or give-up while a riddle is pending |
| 3 | `facts` | anything `FactEngine.answer` claims |
| 4 | `semantic` | anything the semantic pipeline claims |
| 5 | `command` | `Intent.COMMAND` |
| 6 | `social` | greeting, farewell, thanks, apology, how-are-you, identity, capabilities, help |
| 7 | `joke` | `Intent.JOKE` |
| 8 | `riddle_start` | `Intent.RIDDLE` |
| 9 | `math` | `Intent.MATH` |
| 10 | `plot` | `Intent.PLOT` |
| 11 | `memory` | `MEMORY_SAVE`, `MEMORY_RECALL`, `MEMORY_FORGET`, `MEMORY_CLEAR` |
| 12 | `documents` | `DOCUMENT_SUMMARY`, `DOCUMENT_SEARCH`, `DOCUMENT_QUESTION` |
| 13 | `knowledge` | `Intent.KNOWLEDGE` |
| 14 | `clock` | `Intent.TIME`, `Intent.DATE` |
| 15 | `diagnostics` | `Intent.DIAGNOSTICS` |
| 16 | `follow_up` | `Intent.FOLLOW_UP` |
| 17 | `social_reply` | `OPINION`, `COMPLIMENT`, `INSULT`, `SMALLTALK` |
| 18 | `fallback` | any turn: bare topic, fact card, suggestions, apology |

`Intent.UNKNOWN` has no route of its own on purpose: the fallback answers it.
`tests/test_router.py` pins this order, proves every other intent is claimed by
exactly one route, and requires `RouteError` instead of a crash when the table
cannot answer.

Consequences an extender must know:

- **Facts run before intent dispatch.** Any input that `FactEngine.answer`
  claims is answered as `kind="knowledge"` even if the classifier chose another
  intent. This is intentional - numeric fact queries often look like knowledge
  questions - but it means new handlers can be pre-empted by the fact parser.
- **Riddles run before facts and intents.** An active riddle captures any input,
  including text that would otherwise be a command, until it is solved, given up
  or the context is cleared (`core/router.py:1408-1506`).
- **The semantic route runs after facts and before intent dispatch.** It claims
  multi-part messages, comparisons with two or more known entities, fragments,
  conversions, lists and unsupported verbs, and declines everything the classic
  routes answer better. The full claim policy is in
  [SEMANTIC_CORE.md](../architecture/SEMANTIC_CORE.md) §8.
- **Pending clarification runs first.** A numbered answer or a topic name
  resolves the ambiguity before any other rule (`core/router.py:302-313`).
- **Slash commands are classified at the top of `IntentClassifier.classify`**,
  not by the router (`core/intent.py:158-166`).
- **Knowledge lookup has a second fallback path.** If `KnowledgeEngine.resolve`
  fails, `_knowledge_reply` tries a fact card, then memory recall, then
  suggestions and the fallback formatter (`core/router.py:770-807`).
- **Bare topic words** are handled by the fallback route and require an
  unambiguous resolution with confidence >= 0.8 (`core/router.py:359-377`).
- **Reordering is a behaviour change.** Inserting a route between facts and
  semantic (or between pending and riddle) changes precedence; add a parity case
  in `evaluation/datasets/parity.jsonl` when you do it deliberately.

## 5. Component responsibilities

| Component | Owns | Must not own |
| --- | --- | --- |
| `main.py` | Process lifecycle, Qt bootstrap, shutdown | Chat logic |
| `config.py` | Paths, defaults, logging, uptime | Mutable app state |
| `core/brain.py` | Turn orchestration, persistence, configuration, the failure boundary | Dispatch rules, Qt widgets, rendering |
| `core/router.py` | The dispatch precedence table, every route handler, command registration | Engine construction, persistence |
| `core/services.py` | The engine construction graph; active-document and saved-name lookups | Routing, formatting |
| `core/errors.py` | Mapping engine failures to replies; `RouteError` | Swallowing unexpected exceptions |
| `core/pipeline.py` | Per-turn stage timings | Any behaviour |
| `core/intent.py` | Text → `IntentMatch` | Answer generation |
| `core/context.py` | Per-conversation in-memory state | Long-term storage |
| `core/semantics/pipeline.py` | Claim policy and the parse→resolve→execute→compose orchestration | Engine internals, Qt |
| `core/semantics/parser.py` | Tokens → clauses → structured `Request`s | Answering anything |
| `core/semantics/dialogue.py` | Subjects, pronouns, inheritance, corrections, topic switches | Parsing raw text |
| `core/semantics/execute.py` | One handler per operation, statuses, honest refusals | Rendering markdown |
| `core/semantics/compose.py` | Response shapes and source lines | Choosing an interpretation |
| `core/memory.py` | Explicit facts + privacy checks | Automatic fact extraction |
| `core/personality.py` | Tone, quips, sarcasm level | Domain answers |
| `core/response_engine.py` | Deterministic formatting | Business rules |
| `engines/knowledge.py` | Curated topics + lexical resolution | Document retrieval |
| `engines/facts.py` | Structured numeric attributes/comparisons | World-scale claims beyond the table |
| `engines/mathematics.py` | SymPy evaluation/plotting/safety | Natural-language word problems |
| `engines/conversation.py` | Static social content, jokes, riddles | General reasoning |
| `engines/commands.py` | Slash registry + help | Intent classification |
| `features/documents.py` | Safe file extraction, search, summaries, passage ranking | Answer synthesis |
| `features/diagnostics.py` | Local system snapshot | Continuous monitoring |
| `features/voice.py` | Optional local TTS/STT | Cloud speech |
| `database/database.py` | Connection, repositories, persistence | Schema definition (now `migrations.py`) |
| `database/migrations.py` | Owns the schema; versioned, transactional, backed-up upgrades | Feature logic |
| `core/answer.py` | The answer contract: reply text, sources, trace, confidence | Any project import (stdlib leaf) |
| `evaluation/*` | Functional suites, gates, benchmarks, reproducibility reports | Reaching into the GUI |
| `interface/*` | Widgets, signals, worker marshalling | Domain logic |
| `design/*` | Visual language and reusable widgets | App data |

## 6. State model

### 6.1 Persistent state (SQLite)

The schema (version 4) is owned by `database/migrations.py`, not by an inline script.
`Database.__init__` calls `migrate(conn, path=self.path)`, which validates the
registry, applies each pending version in its own `BEGIN IMMEDIATE` transaction,
records it in `schema_migrations(version, description, checksum, applied_at)` and
writes `preferences.schema_version` as a mirror. A failing version rolls back
completely and leaves the recorded version unchanged; upgrading an existing file
writes a verified backup (`<db>.before-v<n>.bak`) first. Version 1 creates the
five original tables:

| Table | Key columns | Purpose |
| --- | --- | --- |
| `conversations` | `id TEXT PK`, `title`, `created_at`, `updated_at`, `pinned` | Chat sessions |
| `messages` | `id INTEGER PK`, `conversation_id FK`, `role`, `content`, `kind`, `meta JSON`, `created_at` | Transcript |
| `memories` | `id INTEGER PK`, `fact UNIQUE NOCASE`, `category`, `source`, timestamps | Explicit memory |
| `preferences` | `key TEXT PK`, `value TEXT` | Theme, sarcasm, TTS, citations, font scale, active document |
| `documents` | `id INTEGER PK`, `path UNIQUE`, `name`, `kind`, `text`, `pages`, `words`, timestamps | Imported document text |

The migration bookkeeping table (`schema_migrations`) is the sixth; it holds no
user data.

The connection is shared with `check_same_thread=False`, an `RLock`, WAL,
foreign keys, `synchronous=NORMAL` and a busy timeout
(`database/database.py:128-143`). `messages.conversation_id` cascades on delete
(`database/database.py:41`).

### 6.2 In-memory state

`ContextStore` keeps one `ConversationContext` per conversation behind an
`RLock` (`core/context.py:96-142`). A context holds a 24-turn deque, last
intent/topic/reply, semantic dialogue state (`dialogue`: last four subjects, last
operation and requirements, corrections, goals), riddle state, pending
clarification choices, active document, seen topics and noted facts
(`core/context.py:27-60`). It is **not persisted**:
restarting the application loses follow-up and riddle state, while SQLite keeps
the transcript and memory.

`DocumentReader` caches parsed passages by document id and text length in a
16-entry dict guarded by an `RLock`; when full it is cleared wholesale
(`features/documents.py:176-181,344-357`).

`Brain` owns one `Services` graph (`core/services.py` `Services.build`) for
the process lifetime and uses `threading.local()` for the current
conversation id (`core/brain.py` `respond`). `Brain.knowledge`, `.memory`,
`.commands` and the other engine attributes are read/write properties onto
that graph, so P0-era call sites keep working.

## 7. Threading and concurrency

```mermaid
flowchart LR
    G["GUI thread<br/>Qt widgets"] -->|"run(callable)"| P["QThreadPool<br/>max 3 workers"]
    P -->|"queued finished(object)"| G
    P -->|"queued failed(str)"| G
    P -->|"Brain.respond"| B["Brain + engines"]
    B -->|"RLock"| DB["SQLite connection<br/>WAL, check_same_thread=False"]
    G -->|"RLock"| DB
```

- `TaskRunner` wraps `QThreadPool`, defaults to 3 threads, and connects
  `finished`, `failed` and `started` with `QueuedConnection`
  (`interface/workers.py:51-104`).
- `ChatPage._submit` binds the reply to the conversation id that asked, so a
  reply arriving after the user switches conversations is persisted but not
  rendered into the wrong transcript (`interface/chat.py:418-446`).
- All database methods take the shared `RLock` (`database/database.py:131-143`);
  every SQL statement is parameterized.
- `TaskRunner.wait_for_done` is used on close: 2.5 s, then up to 10 s more, and a
  warning if a speech/math worker still runs (`interface/window.py:495-519`;
  `interface/workers.py:109-115`).
- TTS uses its own lock because `pyttsx3.runAndWait()` blocks
  (`features/voice.py:62-109`). STT runs on a worker and checks a stop event
  (`features/voice.py:136-233`; `interface/chat.py:615-695`).
- `Source-verified`: the GUI thread performs short SQLite reads during page
  refresh and conversation listing; long work is dispatched to the pool.

## 8. Failure handling

`Brain._safe_dispatch` (`core/brain.py:207`) routes the turn and turns every
failure into a reply instead of letting it reach Qt. The mapping is data, in
`core/errors.py` (`FAILURES`, `classify`, `failure_reply`):

| Exception | Result |
| --- | --- |
| `MathError` | `kind="error"`, **Mathematics** heading |
| `MemoryError` (from `core.memory`) | `kind="error"`, **Memory** heading |
| `DocumentError` | `kind="error"`, **Documents** heading |
| `RouteError` | Not a user error: logged as a programming fault, generic reply |
| Any other `Exception` | Logged; generic error reply mentioning the log path |

The GUI independently wraps worker callbacks and shows an error bubble
(`interface/chat.py:461-470`). `main.py` installs a global `sys.excepthook` and a
startup `QMessageBox.critical` path (`main.py:36-44,108-115`). Startup database
close is best-effort (`main.py:116-122`).

## 9. Knowledge, facts and document retrieval inside the architecture

### Knowledge resolution

`KnowledgeEngine.resolve` normalises the query, tokenises it, scores every entry,
sorts by score then key, applies a 3.0 threshold, rejects weak coverage, computes
close alternatives and confidence, and returns a `LookupResult`
(`engines/knowledge.py:1722-1767`). Scoring is described in detail in
[KNOWLEDGE_SYSTEM_AUDIT.md](KNOWLEDGE_SYSTEM_AUDIT.md).

### Structured facts

`FactEngine.answer` is tried for every turn before intent dispatch
(`core/router.py:317`). It parses attribute, comparison, superlative and unit
queries over a 50-entity tuple (`engines/facts.py:763-1117`). `FactEngine.card`
renders a full entity card when no specific question matches
(`engines/facts.py:791-820`).

### Semantic routing

`SemanticPipeline.respond` parses the message into one or more `Request` records,
binds pronouns and ellipses against `ConversationContext.dialogue`, executes each
request against the same engines, and composes one reply. It returns `None` when
the reading adds nothing to the classic chain, which is the mechanism that keeps
existing behaviour intact. Details: [SEMANTIC_CORE.md](../architecture/SEMANTIC_CORE.md).

### Document Q&A

For `Intent.DOCUMENT_QUESTION`, `Brain` loads at most 15 documents from SQLite,
builds a passage corpus, ranks up to 3 sentences with an active-document boost,
and formats answers plus citations
(`core/router.py:620-688`). A setting stored in
`preferences` can disable the feature (`core/router.py:637-641`;
`database/database.py:364-368`).

## 10. Theming lifecycle

```text
SQLite preference "theme"
        │
        ▼
ThemeManager.set_mode("dark" | "light")
        ├─ build palette from design.tokens
        ├─ build QSS from design.stylesheet
        ├─ apply to QApplication
        ├─ write tinted SVG assets under data/theme_assets
        ├─ emit theme_changed(palette)
        └─ update window icon
                │
                ▼
components re-tint icons, repaint custom widgets, re-render rich text
```

Evidence: `design/theme_manager.py:76-151`; `design/stylesheet.py:20-33`;
`design/richtext.py:37-103`; `interface/window.py:477-492`. The theme is persisted
by `MainWindow.set_theme` (`interface/window.py:480-485`), not by the manager
itself.

## 11. Extension seams

| Goal | Correct seam | Avoid |
| --- | --- | --- |
| Add a knowledge topic | Append an entry in `engines/knowledge.py` or the second pack | Editing scoring thresholds without evaluation |
| Add a structured fact / entity | `engines/facts.py` tuple constructors and query handlers | Hard-coding an answer in `Brain` |
| Add a slash command | Register a `CommandSpec` + handler in `Router._register_commands` (`core/router.py:1023`) | Checking raw text in the UI |
| Add an intent | `Intent`, explicit rules, dispatch branch, tests | Catch-all regex that shadows existing intents |
| Add a semantic operation | `Operation`, verb mapping, an executor handler, a composer shape, a claim rule | Growing `core/brain.py` or a phrase table |
| Add a tracked attribute | `engines/facts.py` label/alias/formatter + `lexicon.ATTRIBUTE_TRIGGERS` | Hard-coding values in the parser |
| Add a document format | `TEXT_SUFFIXES` + reader path | Executing or rendering document content |
| Add a GUI page | Build a widget, add to `MainWindow._pages`, sidebar entry | Putting domain logic in the page |
| Add a reusable widget | `design/components/` + tokens/QSS | Literal colours, radii or font sizes |
| Add a preference | `config.DEFAULT_SETTINGS` + Database getter + Settings row | Writing to a new file outside `data/` |
| Change the model/tone | `core/personality.py` + `ResponseEngine` | Scattering strings across handlers |
| Add a reply field | `core/answer.py` (defaulted field) | A second reply class per engine |
| Add or reorder a route | Insert a `Route` in `Router._build_routes` and add a parity case | Reordering branches for convenience |
| Add a collaborator | `core/services.py` `Services.build` | Reaching back into `Brain` |
| Prove a refactor changed nothing | A case in `evaluation/datasets/parity.jsonl` with a refreshed golden | Regenerating the golden to silence a failure |
| Change the schema | Append a `Migration` in `database/migrations.py` and raise `SCHEMA_VERSION` | `ALTER TABLE` at startup, `executescript` in `Database` |
| Add an evaluation suite | A dataset in `evaluation/datasets/`, a gate in the manifest, a `run_*` function | Asserting thresholds inside `tests/` |
| Freeze a dataset as a holdout | `"holdout": true` in the manifest, measured only by `--include-holdout` / `--mode final` | Reading holdout failures to tune the same dataset |

## 12. Architecture-level risks (not confirmed defects)

- **One dispatch path.** P1 replaced the inline chain with `core/router.py`;
  this build contains no second path. `config.FEATURES["router"]` records the
  phase and is mirrored to `preferences.feature.router` at startup, but turning
  it off only logs a warning - rolling dispatch back means reverting the commit.
  The parity corpus (177 turns) is the evidence the replacement was exact.

- **Fact pre-emption** (see §4) is by design but is the first thing to check when
  a new intent appears not to fire. The semantic route sits behind it, so a fact
  answer always wins over a semantic comparison.
- **Two answer paths** now exist by design. `test_semantics_brain.py` pins the
  boundary, but a new phrasing can legitimately fall into either one; check
  `reply.meta["semantic"]` when debugging which path answered.
- **In-process context** is lost on restart; follow-ups and riddles do not resume.
  This is documented behaviour, not a persistence bug.
- **Document corpus cap** of 15 documents and in-memory passage lists means a
  large library silently ignores documents beyond the 15 most recent
  (`core/services.py:45`; `core/router.py:636`). `list_documents(limit=...)`
  ordering determines which.
- **Lexical knowledge matching** can flag a correct answer as ambiguous; two of
  the 88 benchmark questions do so end-to-end (`what is an acid`,
  `what is the berlin wall`). See the audit.
- **SQLite connection sharing** is protected by an RLock, but a single connection
  means a long-running write still serialises readers; WAL mitigates this but
  does not remove the lock.
- **`Source-verified`, not run-verified:** this index did not launch the GUI. The
  worker/UI flow is read from code; the README's offscreen smoke test is not an
  automated test in `tests/`.
