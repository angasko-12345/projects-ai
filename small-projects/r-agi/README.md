# R-AGI (Real AGI)

A local-first intelligence system: it classifies intent with patterns, keywords
and fuzzy matching, answers from a hand-curated knowledge base, solves
mathematics with SymPy, reads your documents, analyses this repository and
remembers facts in SQLite. It runs entirely on your machine, without an LLM.

There are two clients over one core: a **web client** served by a local Python
bridge (the default), and a **PySide6 desktop client**. Both read the same
database, engines and design tokens.

> **The name is a joke, not a claim.** R-AGI is not artificial general
> intelligence. It contains no language model, no neural network, no model
> weights and no cloud inference. Every response is produced by deterministic
> code you can read, debug and extend.

Built with Python, PySide6, SQLite, SymPy, Matplotlib, psutil, pypdf and pyttsx3.

---

## Contents

- [Highlights](#highlights)
- [Requirements](#requirements)
- [Installation](#installation)
- [Running R-AGI](#running-r-agi)
- [Using R-AGI](#using-r-agi)
- [Command reference](#command-reference)
- [Keyboard shortcuts](#keyboard-shortcuts)
- [Voice](#voice)
- [Documents](#documents)
- [Where your data lives](#where-your-data-lives)
- [Architecture](#architecture)
- [Design system](#design-system)
- [Testing](#testing)
- [Troubleshooting](#troubleshooting)
- [Limitations](#limitations)
- [License](#license)

---

## Highlights

| Area | What you get |
| --- | --- |
| Chat | Intent classification (30 intents), a deterministic semantic core for multi-part requests, comparisons, pronoun follow-ups and conversions, 200 curated topics, 50 structured fact entities with comparisons and rankings, 24 jokes, 16 riddles |
| Personality | Sarcastic, witty, friendly; five intensity levels |
| Memory | `/remember`, `/recall`, `/forget`, `/clear`; SQLite persistence; sensitive-data guardrails |
| Mathematics | Arithmetic, fractions, powers, roots, logarithms, trigonometry, factorials, equation solving, simplification, derivatives, integrals, plots and step-by-step explanations |
| Documents | TXT, Markdown and PDF import, text extraction, keyword search, extractive summaries, page-wise preview, use-in-chat, cross-document Q&A with sentence and page citations |
| Voice | Offline text-to-speech with pyttsx3; optional fully offline speech recognition with Vosk + sounddevice |
| Diagnostics | CPU, RAM, disk, Python/OS details, uptime, message counts, capability checks |
| Interface | Web client (React, vendored shadcn components, monochrome tokens) served from a loopback bridge, plus the PySide6 desktop client: sidebar, conversation history, search, transcript, composer, both themes, interface scaling, empty states |
| Privacy | No network calls, no telemetry, no accounts, no API keys. Everything lives under `data/` in this folder |
| Quality | Type hints, docstrings, logging, parameterized SQL, background workers, an automated pytest suite (see [Testing](#testing)) |

---

## Requirements

- **Windows 10/11** (the UI is cross-platform; Windows is the primary target)
- **Python 3.11 or newer** (verified on Python 3.14.7)
- No GPU, no internet connection at runtime, no API key

Runtime packages:

| Package | Purpose |
| --- | --- |
| `PySide6` | Desktop GUI |
| `sympy` | Symbolic mathematics |
| `matplotlib` | Local PNG plots |
| `psutil` | CPU/RAM/disk diagnostics |
| `pypdf` | PDF text extraction |
| `pyttsx3` | Offline text-to-speech |
| `pytest` | Automated test suite |

Optional, only for microphone input (see [Voice](#voice)): `vosk`, `sounddevice`.

Bun or Node is needed only to rebuild the web client
(`cd web && bun install && bun run build`). The built client is
committed under `web/dist`, so running R-AGI does not require either.

---

## Installation

All commands are run **from the project folder**:

```bat
cd /d D:\admin\code\projects\small-projects\r-agi
```

### 1. Create a virtual environment (recommended)

```bat
py -3.11 -m venv .venv
```

If `py` is not available, use `python -m venv .venv`. Any Python 3.11+ version
works.

### 2. Install dependencies

```bat
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Activating the environment (`\.venv\Scripts\activate`) is optional; calling the
interpreter directly avoids PowerShell execution-policy issues.

### 3. Start the application

```bat
python main.py
```

This starts the local bridge on `127.0.0.1` and opens the web client in your
browser. The desktop client is still there:

```bat
python main.py --desktop
```

On first launch R-AGI creates `data/`, initializes the SQLite database, applies
the dark theme and opens a new conversation. No setup wizard and no network
access are involved.

---

## Running R-AGI

The web client and the desktop client share one layout: a compact sidebar, a
page header, and a content column that never stretches chat lines across a wide
screen.

**Web client** — `python main.py`. The bridge binds to `127.0.0.1`, serves the
built client from `web/dist`, and opens the default browser. `--port 8765` pins
the port; `--no-browser` leaves the browser alone. Every API call needs a
per-run token, foreign origins are refused, and uploads are size- and
type-checked. To work on the client itself, run `python main.py --port 8765
--no-browser` and `cd web && bun run dev`.

The desktop window is organised around a collapsible sidebar:

- **New chat** (`Ctrl+N`) starts a conversation.
- **Command palette** (`Ctrl+K`) searches pages, commands, recent conversations
  and all 200 knowledge topics in one place. Pick a topic to ask about it
  immediately, or pick a command to stage it in the composer.
- **Search conversations** (`Ctrl+Shift+K`) filters history by title and message
  text. The palette also includes recent conversations.
- **Recents** lists conversations with relative timestamps. Right-click a row to
  rename or delete it, or use the trash button shown on hover.
- **Workspace pages** — Chat, Documents, Knowledge, Gaps, Code, Diagnostics,
  Trash, Settings. The Knowledge page browses all 200 topics with full-text
  search, tags, related topics, and a one-click **Ask about this** action.
- **Theme toggle** in the sidebar footer switches dark/light immediately.
- The sidebar footer also shows the application version.

Type in the composer and press **Enter** to send, **Shift+Enter** for a new line.
Replies are generated on a background worker and rendered when complete, so the
interface stays responsive.
Use the copy action under any message to put its raw text on the clipboard; when
text-to-speech is enabled, a speaker action reads the reply aloud.

If a conversation has no messages yet, pressing **New chat** reuses it instead of
creating an empty duplicate.

---

## Using R-AGI

### Conversation

R-AGI recognises greetings, thanks, apologies, compliments, capabilities,
identity questions, preferences, jokes, riddles, follow-ups, memory requests,
document requests, diagnostics, time/date questions, maths and general knowledge.
Typos such as `helo` are handled with fuzzy matching. Unknown input gets a
graceful, in-character fallback rather than a stack trace or a fake answer.

A bare topic word is a valid prompt, and follow-ups are contextual:

```text
gravity                     → opens the Gravity topic
photosynthesis              → opens the Photosynthesis topic
tea                         → opens the Tea topic
any more?                   → next related topic, or another joke if one was just told
anything else               → same as any more?
hello
tell me a joke
give me a riddle
what can you do?
what is a prime number?
I prefer dark mode
tell me more
```

Riddle mode remembers the current riddle, accepts fuzzy answers, gives hints
after wrong attempts and reveals the solution after three misses. Type
`give up` to end it.

The code analyst is reachable from the chat too, without opening the Code page:

```text
show the proposed patch for core/feedback.py
what patch would you suggest for core.feedback
dead code in engines/knowledge.py
```

It returns the same diff the Code page shows, labelled read-only. Nothing is ever
applied: `patch_applied` is always `False` and the file on disk is untouched. The
first question parses the repository once; later questions reuse that analysis.

On the Code page the module picker has a filter field above it, so a module does not
have to be hunted down in a list of every analysed file. Type part of a path (`core/`,
`router`, `.py`) and the picker narrows to the matches, staying on a module the
inspector can show; clearing the field or its clear action restores the full list.

### Knowledge library

R-AGI ships **200 hand-written knowledge entries** across space, Earth science,
biology, chemistry, geography, countries and capitals, history, civics,
computing, technology, mathematics and statistics, economics, arts and music,
religion, philosophy, psychology and everyday health. Every entry carries
aliases, alternate phrasings and tags. Retrieval is a deterministic inverted
index with Okapi BM25 and documented field weights (title 3.0, keywords 2.0,
aliases 2.0, body 1.0, tags 0.5) — no embeddings, no vector store, no network. An
exact topic name is resolved before ranking so a body mention never displaces it,
curated multi-word phrasings are matched as phrases, and stemming plus a bounded
synonym table let a question asked in different words reach the right topic. It
reports a confidence score and refuses instead of answering the wrong topic: a
match floor, a content-coverage guard, an unknown-subject check and an ambiguity
margin all have to pass. When two topics are genuinely close, R-AGI asks a
clarification question with numbered choices; reply with a number or the topic
name and the conversation continues from there.

```text
what is the capital of Australia      → Australia / Canberra
what is the tallest mountain          → Mount Everest
what is the ozone layer               → The ozone layer
who was Shakespeare                   → William Shakespeare
what is quantum computing             → Quantum computing
what is correlation                   → Correlation and causation
what is the sun                       → The Sun
what is mesopotamia                   → Mesopotamia
what is cybersecurity                 → Cybersecurity
```

A second curated pack lives in `engines/knowledge_more.py`; the core set and the
pack are merged into one searchable library. Topics are connected by **curated
typed relationships** (`related`, `broader`, `narrower`, `causes`, `part_of`,
`used_for`) in `engines/knowledge_graph.py`: 163 hand-written edges over 190
topics, walkable to a bounded depth, never inferred from shared vocabulary. The
**Knowledge** page shows each topic's alternate phrasings, its provenance line
(`verification · source · updated`), its curated connections and the lexical
neighbours that share its vocabulary, with ranked search over the whole library.

You can extend the library without touching code: drop a validated JSON pack in
`data/knowledge/`. Packs are schema-checked (`version: 1`, slug keys, bounded
body length, no unknown fields), cannot replace a curated key, are marked
`unverified` with their own source and date, and a broken pack is skipped whole
with a logged reason. If a topic is missing, R-AGI says so instead of inventing
an answer.

### Structured facts, comparisons and rankings

Country, planet, mountain, ocean and river attributes come from a separate
curated fact table in `engines/facts.py`, so numeric questions do not depend on
paragraph wording. It holds **20 countries, 8 planets, 10 mountains, 5 oceans
and 6 rivers**.

```text
what is the population of France       → about 68,400,000
what is the area of Japan              → 377,975 km²
how tall is Everest                   → 8,848.86 m
how many moons does Saturn have       → 146 known
how far is Mars from the sun          → 227.9 million km
which is taller, Everest or K2        → Mount Everest, by 237.86 m
which is closer, Mars or Earth        → Earth
compare France and Japan              → shared attributes side by side
```

The same table answers several other shapes of question:

```text
how many people live in Nigeria       → about 223,000,000
what language is spoken in Brazil     → Portuguese
what continent is Egypt in            → Africa
where is Mount Everest                → Nepal and China
how deep is the Pacific               → 4,280 m
how long is the Nile                  → about 6,650 km
what is the mouth of the Danube       → Black Sea
which is longer, the Nile or the Amazon → Nile, by 250 km
how tall is Everest in feet           → 29,031.7 feet
how far is Mars from the sun in miles → 141.6 million miles
what is the area of France in square miles → 213,011 square miles
which is taller, Everest or K2 in feet → Everest, by 780.38 feet
which is deeper, the Pacific or the Atlantic → Pacific Ocean
tell me about Norway                  → every stored attribute as a card
Germany                               → the same card from a bare name
```

Rankings are computed over the table and say so:

```text
what is the tallest mountain          → Mount Everest, ranked across 10 mountains
what is the deepest ocean             → Pacific Ocean, ranked across 5 oceans
which planet has the most moons       → Saturn
which country has the largest population → India
which country has the biggest area    → Russia
what is the largest country in Europe → Russia
what is the smallest planet           → Mercury
```

Answers convert units on request. The stored value stays canonical — metres,
kilometres and square kilometres — and the conversion happens at render time for
the attribute, comparison or ranking being answered. Lengths accept metres,
centimetres, kilometres, feet, miles and nautical miles; areas accept square
metres, square kilometres, square miles, acres and hectares. A unit the
attribute cannot be measured in is refused rather than ignored:
`what is the population of France in feet` gets an honest fallback, not a
nonsense number.

Because the table is a sample rather than a survey, superlatives that would be
false about the world are refused instead of guessed: `what is the smallest
country` gets an honest fallback, not the smallest country R-AGI happens to
know. Population figures are rounded 2024 estimates, moon counts change as new
satellites are confirmed, and river lengths are disputed between sources; each
answer states the source and the uncertainty it carries.

### Memory

Memory is explicit. R-AGI only saves a fact when you ask it to, either with
natural language or a command:

```text
remember that my favourite editor is Neovim
/remember the deploy key lives in the team vault
/recall
/recall editor
/forget 3
/forget favourite editor
```

Facts survive restarts and are listed in **Settings → Memory**, where each entry
can be deleted. `/clear` clears the current conversation's messages, not memory.

Sensitive-looking values are refused rather than stored: API keys, passwords,
PINs, private keys, payment-card-like numbers, government ID numbers and similar
credentials. The refusal is explicit, so nothing is silently saved.

### Mathematics

Ask naturally or use `/math`. SymPy parses expressions after a strict character
and identifier allowlist; there is no unrestricted `eval()` and no network
access. Answers include steps where meaningful.

| You type | You get |
| --- | --- |
| `2+2` | `4` |
| `5!` | `120` |
| `sqrt(2)` | `sqrt(2) = 1.414213562` |
| `10 / 4` | `5/2 = 2.5` |
| `solve 2x + 3 = 7 for x` | `x = 2` |
| `solve x^2 - 4 = 0` | `x = -2, x = 2` |
| `derivative of x^3 + 2x` | `3*x^2 + 2` |
| `integrate x^2 dx` | `x^3/3 + C` |
| `factor x^2 - 1` | `(x - 1)*(x + 1)` |
| `expand (x + 1)^2` | `x^2 + 2*x + 1` |
| `simplify (x^2 - 1)/(x - 1)` | `x + 1` |
| `plot sin(x)` | a PNG written to `data/plots/`, previewed in chat |

Supported areas include arithmetic, exact fractions, percentages, exponents,
roots, logarithms, trigonometry, factorials, equation solving, simplification,
expansion, factoring, derivatives, definite/indefinite integrals, and function
plotting. Very large power towers and huge factorials are rejected to keep the
process safe.

### Documents

Open **Documents** to import a `.txt`, `.md` or `.pdf` file. R-AGI extracts its
text, shows a page-aware preview, and offers:

- **Keyword search** with highlighted snippets.
- **Extractive summary** — selected sentences from the document, never invented.
- **Use in chat** — attaches the document to the current conversation so you can
  ask `summarize the document` or `search the document for <term>`.

#### Cross-document questions with citations

Ask a question about your whole library and R-AGI ranks every sentence in every
imported file, then quotes the best matches with the page or line they came
from:

```text
what do my documents say about the travel policy
according to my files, when are receipts due
which document mentions the leasing contract
search my documents for capital budget
```

```text
**From your documents — “auditors”**

1. Auditors flagged the leasing contract in November.

**Sources**
1. `report.pdf`, page 2

_Ranked locally across 2 imported documents; every line above is quoted from the source file._
```

Scoring is plain code: term frequency inside a sentence against how rare the term
is across your corpus, with a bonus for an exact phrase and for the document you
have open. Nothing is paraphrased and nothing is invented — if no sentence
scores, R-AGI says it found nothing rather than fabricating an answer. PDFs store
page breaks, so citations point at the real page; text files cite the line.

The feature is controlled by **Settings → Documents → Multi-document Q&A with
citations**. With it switched off, document questions return a pointer to that
setting instead of an answer.

Imported files are treated strictly as data. Nothing from a document is executed,
imported or interpreted as code.

### Diagnostics

**Diagnostics** (`Ctrl+D`) shows CPU, RAM and disk usage sampled with psutil,
Python and operating-system details, application uptime, conversation/message
counts, and the status of optional capabilities (TTS, speech-to-text, PDF, plots).
Refresh on demand.

### Themes and preferences

**Settings** (`Ctrl+,`) contains appearance, personality, voice, documents,
chat, feature-flag, memory and data sections. Theme changes, timestamp
visibility, personality level, font scale, send-on-Enter, the typing indicator
and the document-Q&A toggle apply immediately and persist in SQLite; no restart
is required. Feature flags apply to the running engines as soon as the switch is
flipped, and the labels both clients render come from `settings_registry.py`.

---

## Command reference

Commands work in the chat composer and are case-insensitive. Commands do not need
to be the only thing in the input, but they must start with `/`.

| Command | Arguments | Description | Aliases |
| --- | --- | --- | --- |
| `/help` | — | List every command with usage. | — |
| `/about` | — | What R-AGI is, and what it is not. | — |
| `/time` | — | Current local time. | — |
| `/date` | — | Today's date. | — |
| `/math` | `<expression>` | Evaluate, solve, differentiate or integrate. | — |
| `/history` | `[count]` | Recent messages from this conversation (default 10). | — |
| `/clear` | — | Delete this conversation's messages (keeps memory). | `/reset` |
| `/remember` | `<fact>` | Save a fact to persistent memory. | `/save` |
| `/recall` | `[query]` | List saved memories, optionally filtered. | `/memories` |
| `/forget` | `<id or text>` | Remove a matching saved memory. | — |
| `/diagnostics` | — | Live system vitals and runtime statistics. | `/sysinfo` |
| `/settings` | — | Open the settings page. | `/prefs` |
| `/exit` | — | Close R-AGI. | `/quit` |

`/help` is generated from the router's registered specifications, so the
in-app list always matches the actual handlers.

---

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| `Enter` | Send message (when "Send on Enter" is on) |
| `Shift+Enter` | Insert a newline |
| `Ctrl+N` | New conversation |
| `Ctrl+K` | Open the universal command palette |
| `Ctrl+Shift+K` | Focus conversation search |
| `Ctrl+B` | Collapse/expand the sidebar |
| `Ctrl+,` | Open Settings |
| `Ctrl+L` | Clear the current conversation (confirmation) |
| `Ctrl+M` | Start/stop dictation |
| `Ctrl+D` | Open Diagnostics |
| `Ctrl+Q` | Quit |

---

## Voice

### Text-to-speech (works out of the box)

`pyttsx3` uses Windows SAPI5 locally. Enable **Speak replies aloud** in
Settings or press the speaker button under a reply. A Stop button appears while
speaking. Nothing is uploaded, and no audio file is written.

If no TTS voice is installed, the capability check in Settings and Diagnostics
says so; enabling speech shows a toast instead of crashing.

### Speech-to-text (optional, offline)

Microphone transcription is deliberately optional:

```bat
.venv\Scripts\python.exe -m pip install vosk sounddevice
```

1. Download an offline Vosk model, for example `vosk-model-small-en-us-0.15`.
2. Unpack it **inside this project**, e.g.
   `D:\admin\code\projects\small-projects\r-agi\models\vosk-model-small-en-us-0.15`.
3. In **Settings → Voice**, select the unpacked model directory (or set the
   `vosk_model_path` preference directly in SQLite).
4. Enable voice input, then press the microphone button (or `Ctrl+M`) and speak.

R-AGI records a short local clip, transcribes it with Vosk and puts the text into
the composer. It never contacts a transcription service. Without `vosk` and
`sounddevice`, the microphone button reports that the optional add-ons are
missing and the rest of the application keeps working.

---

## Documents

Supported formats: `.txt`, `.md`, `.pdf`.

- Text is decoded as UTF-8 (with BOM support), falling back to Windows-1252 for
  legacy files.
- PDFs are read with pypdf. Scanned/image-only PDFs have no text layer and are
  reported as such; OCR is not included.
- Summaries are extractive: R-AGI scores sentences by word frequency and position
  and returns real sentences from the document. It does not paraphrase.
- Keyword search returns matching snippets with page numbers where available.
- Cross-document Q&A cites the exact page (PDF) or line (text) of every sentence
  it quotes, and never paraphrases.
- Imported documents are stored as text inside SQLite. The original file is never
  modified.

---

## Where your data lives

Everything is inside this project directory:

```text
data/
├── r_agi.sqlite3        conversations, messages, memories, preferences, documents
├── logs/r-agi.log       rotating application log (max 1.5 MB × 3 backups)
├── plots/               generated PNG plots
└── theme_assets/        SVG assets tinted for the active theme
```

- SQLite uses WAL journaling and parameterized queries throughout.
- No data is written to AppData, the registry, or anywhere outside this folder.
- To wipe everything: close R-AGI and delete `data/`. The next launch recreates
  it with a fresh database.
- To back up: close R-AGI and copy `data/r_agi.sqlite3`.

---

## Architecture

```text
r-agi/
├── main.py                  Entry point: web client by default, --desktop for Qt
├── bridge/                  Local HTTP bridge for the web client (stdlib only)
│   ├── core_api.py          JSON methods over Brain, Database and features
│   └── server.py            Token/origin guard, routes, chat, static files
├── web/                     Web client (React + TypeScript + Tailwind)
│   ├── src/components/ui/   Vendored shadcn components, re-skinned to the tokens
│   ├── src/styles/          global.css + generated tokens.css
│   ├── src/pages/           Chat, Documents, Knowledge, Code, Diagnostics, Settings
│   └── dist/                Built client, served by the bridge
├── config.py                Metadata, paths, defaults, logging, uptime
├── requirements.txt
├── README.md
├── DESIGN.md               Identity, voice and the monochrome rationale
├── DESIGN_SYSTEM.md
├── LICENSE
├── pytest.ini
│
├── core/                    Qt-free orchestration
│   ├── brain.py             Brain.respond(): classify → route → persist (+ timings)
│   ├── router.py            Explicit route table, one handler per route, commands
│   ├── services.py          Engine construction: one graph, one owner
│   ├── errors.py            Engine failure → reply mapping, RouteError
│   ├── pipeline.py          TurnTimer: diagnostic per-stage timings
│   ├── answer.py            AssistantReply, SourceRef, TraceStep (canonical contract)
│   ├── intent.py            30 intents, regex/keyword/fuzzy classifier
│   ├── context.py           Per-conversation state (last intent, riddle, document)
│   ├── personality.py       Tone, openers, closers, sarcasm level
│   ├── memory.py            Explicit facts + sensitive-data refusal
│   ├── semantics/           Deterministic semantic core (docs/architecture/SEMANTIC_CORE.md)
│   │   ├── parser.py        Tokens → clauses → structured requests
│   │   ├── dialogue.py      Subjects, pronouns, ellipsis, corrections, switches
│   │   ├── execute.py       One handler per operation, honest statuses
│   │   ├── compose.py       Tables, lists, steps, prose, follow-ups
│   │   └── pipeline.py      Claim policy and brain-facing facade
│   └── response_engine.py   Chat formatting, dates, clocks, fallbacks
│
├── engines/                 Pure-Python domain engines
│   ├── mathematics.py       SymPy parsing, solving, calculus, plots, steps
│   ├── knowledge.py         200 curated topics with aliases and tags
│   ├── knowledge_more.py    Second curated knowledge pack (69 topics)
│   ├── knowledge_index.py   Inverted index, BM25, field weights, stemming
│   ├── knowledge_synonyms.py Curated alternate phrasings per topic
│   ├── knowledge_graph.py   Curated typed relationships, bounded traversal
│   ├── knowledge_packs.py   Validated user JSON packs with provenance
│   ├── facts.py             Structured attributes, comparisons and rankings
│   ├── conversation.py      Jokes, riddles, identity and small talk
│   └── commands.py          Slash-command router, aliases, help generation
│
├── features/                Capability modules
│   ├── documents.py         Loading, search, summaries, citable passage ranking
│   ├── diagnostics.py       psutil sampling and runtime statistics
│   └── voice.py             pyttsx3 TTS, optional Vosk STT
│
├── interface/               PySide6 layer
│   ├── window.py            MainWindow, pages, shortcuts, actions, dialogs
│   ├── chat.py              Transcript, composer, voice controls, copy/read
│   ├── sidebar.py           Brand, new chat, search, recents, navigation
│   ├── settings.py          Appearance, conversation, voice, memory, about
│   ├── documents.py         Import, library, preview, search, summary
│   ├── diagnostics.py       Live metric cards
│   └── workers.py           QThreadPool task runner with queued callbacks
│
├── design/                  Design system (see DESIGN_SYSTEM.md)
│   ├── tokens.py            Colour, type, spacing, radius, elevation, motion
│   ├── theme_manager.py     Singleton theme state, QSS application, signals
│   ├── stylesheet.py        Complete QSS generated from tokens
│   ├── icons.py             Hand-written SVG icon set, tinted at runtime
│   ├── richtext.py          Small, safe Markdown subset for QLabel
│   └── components/          Buttons, inputs, cards, bubbles, dialogs, toasts…
│
├── database/
│   ├── migrations.py        Versioned, transactional schema upgrades (v1 → head)
│   └── database.py          Connection, repositories (WAL, RLock)
│
├── evaluation/              Measurement, not part of the app
│   ├── runner.py            Functional suites, gates, baseline comparison
│   ├── benchmark.py         Latency and memory (report only)
│   ├── metrics.py           Accuracy, precision/recall, percentiles
│   ├── report.py            Reproducibility record (git, dataset hashes, env)
│   ├── datasets/            JSONL suites (parity, semantic quality/holdout, knowledge paraphrase/adversarial) + manifest
│   └── baselines/           Per-phase baselines (p0–p2) + parity goldens
│
├── scripts/docs_index.py    Generates docs/index from the measured code
├── scripts/export_web_tokens.py  Generates web/src/styles/tokens.css
├── assets/icons, assets/fonts
├── tests/                   pytest suite
└── data/                    Created at runtime
```

### Request flow

1. `ChatPage` validates the input and appends the user bubble.
2. `TaskRunner` runs `Brain.respond()` on a `QThreadPool` worker.
3. `Brain` stores the user message, classifies intent, and hands the turn to
   `core/router.py`, which walks the documented route table (pending
   clarification → riddle → facts → relations → reasoning → patch →
   compositional → semantic → command → one route per intent → fallback) and
   returns the first reply. The route that answered is recorded on
   the turn; stage timings go into `reply.meta["timings"]` as a diagnostic.
4. Before intent dispatch, the semantic pipeline tries to claim the message. It
   handles multi-part requests, comparisons, pronoun follow-ups, conversions,
   lists and unsupported verbs; if it declines, the classic chain answers as
   before. See [SEMANTIC_CORE.md](docs/architecture/SEMANTIC_CORE.md).
5. The worker's result is queued back to the GUI thread.
6. `ChatPage` renders the reply, refreshes the header, and emits
   `conversation_updated` so the sidebar and window title stay in sync.

`Brain` imports no Qt, which keeps it unit-testable and thread-safe. The SQLite
connection is shared behind a re-entrant lock; every query is parameterized.
Schema changes go through `database/migrations.py` (one transaction per version,
verified backup first), and every reply is a `core/answer.py` `AssistantReply`,
which now also carries `sources`, `trace` and `confidence` for provenance-aware
surfaces.

`docs/index/` is generated by `python -m scripts.docs_index --write` and checked
against the code by the test suite, so its counts cannot drift from the source.

---

## Design system

The palette is monochrome: a warm-tinted neutral base with an ink accent
(near-white on dark, near-black on light). There is no brand hue and no gradient;
semantic colour appears only for state. [DESIGN.md](DESIGN.md) explains why.

`design/tokens.py` is the only source of colour, type, spacing, radius, elevation
and motion. The desktop client reads it through generated QSS in
`design/stylesheet.py`; the web client reads a generated stylesheet,
`web/src/styles/tokens.css`, and a test fails while that file is stale:

```bat
python scripts/export_web_tokens.py --write
```

Components never hard-code hex colours, padding, radii or font sizes. Both themes
switch live through `ThemeManager` in Qt and a `data-theme` attribute on the web.

See [DESIGN_SYSTEM.md](DESIGN_SYSTEM.md) for tokens, component inventory,
theming lifecycle, accessibility rules and extension guidance.

---

## Testing

Run the suite from the project root:

```bat
.venv\Scripts\python.exe -m pytest -q
```

Current suite (run `python -m pytest --collect-only -q` for the live case count;
`docs/index/TEST_INDEX.md` records the measured test surface):

| File | Covers |
| --- | --- |
| `tests/test_math.py` | Arithmetic, fractions, roots, logs, trig, solving, calculus, plotting, rejection of unsafe expressions |
| `tests/test_intent.py` | Greetings, math/document/diagnostics routing, fuzzy matching, fallbacks, memory commands |
| `tests/test_memory.py` | Save/recall/forget/clear, filtering, persistence across reopen, sensitive-data refusal, truncation |
| `tests/test_brain.py` | End-to-end replies, bare topic words, contextual “any more?” follow-ups, expanded knowledge routes, ambiguous-topic clarification and resolution, joke rotation, small talk, riddle state, document summaries, all slash commands, history/clear semantics |
| `tests/test_documents.py` | TXT/MD/PDF loading, encoding fallback, search snippets, extractive summaries, non-execution |
| `tests/test_knowledge.py` | Topic routing across space, Earth science, biology, chemistry, geography, history, computing, statistics, arts and finance; 200-topic breadth, unique keys and unknown-topic handling |
| `tests/test_knowledge_eval.py` | 88-question top-1 accuracy evaluation plus 6 unknown questions, confidence and ambiguity behavior |
| `tests/test_knowledge_graph.py` | Every edge names a real topic; duplicate, self-loop and untyped edges refused; inverse links; bounded cycle-safe traversal |
| `tests/test_knowledge_packs.py` | Valid packs add topics with provenance; version, field, slug, length, duplicate and collision errors; broken packs skipped whole |
| `tests/test_facts.py` | Country/planet/mountain/ocean/river attributes, comparison direction, compare tables, rankings and their honesty guards, unit conversions and their refusals, entity cards, unknown entities and brain integration |
| `tests/test_docqa.py` | Passage splitting with page and line numbers, tf-idf ranking, phrase and active-document boosts, every document-question phrasing, cited brain answers, and the settings toggle |
| `tests/test_conversation.py` | Joke/riddle inventory and unique IDs, every riddle solution, expanded small-talk rules, whole-word matching, capability text |
| `tests/test_semantics_parser.py` | Clause splitting, operation detection, entity resolution, domains, constraints, negation, temporal references, misspellings, the required comparison example |
| `tests/test_semantics_dialogue.py` | Pronouns, plurals, ellipsis, ambiguity, corrections, topic switches, multiple active subjects, summaries |
| `tests/test_semantics_execution.py` | Comparisons, rankings, attributes, chained conversions, lists, maths, memory, documents and every refusal status |
| `tests/test_semantics_compose.py` | Tables, lists, numbered steps, status leads, sources, follow-ups and clarifications |
| `tests/test_semantics_brain.py` | End-to-end multi-intent answers, corrections, ambiguity, misspellings, unsupported requests and the legacy-behaviour regression list |
| `tests/test_answer_contract.py` | Reply/source/trace defaults, immutability, the closed source-kind vocabulary |
| `tests/test_import_graph.py` | `core/answer.py` is a stdlib-only leaf, no cycles from a cold start, the app never imports `evaluation` |
| `tests/test_migrations.py` | Fresh and v1 databases upgrade, rows survive, failing migrations roll back, ordering is enforced, concurrent migrators cannot apply twice, backups verify |
| `tests/test_evaluation_report.py` | Report schema, fingerprint stability, dataset hash enforcement, metric helpers, committed baseline |
| `tests/test_evaluation_runner.py` | Declared datasets pass their gates, gate and regression detection, harness isolation |
| `tests/test_router.py` | Route order, one route per intent, `RouteError`, command registration, pending-clarification precedence, the flag mirror, diagnostic timing keys |
| `tests/test_services.py` | Engine graph wiring, engine replacement through `Brain`, active-document and saved-name lookups |
| `tests/test_errors.py` | Engine failure → reply mapping, unknown errors fall through |
| `tests/test_pipeline.py` | Turn-timer arithmetic against an injected clock (no wall-clock assertions) |
| `tests/test_parity_corpus.py` | Corpus size and ids, golden coverage, provenance, gate threshold |
| `tests/test_holdout.py` | Holdout is declared, hash-pinned, not measured on a development run, executed by a final run, ignored by the verdict; semantic datasets are well-formed and use real operations/statuses |
| `tests/test_docs_truth.py` | `docs/index` is generated, current and consistent with live measurements |
| `tests/test_bridge_api.py` | Token auth, foreign-origin refusal, path traversal, conversations, chat, documents, knowledge, code and settings against a live loopback server |
| `tests/test_design_tokens.py` | Palette role parity, WCAG AA contrast in both themes, generated web CSS is current |
| `tests/test_richtext.py` | Bold/code rendering, safe italics, no corruption of multiplication in math answers |
| `tests/test_knowledge_recall.py` | The coverage guard judges the question rather than the top row: a close candidate that explains every token answers it, unknown subjects stay refused, and the rescue has its own rollback switch |
| `tests/test_knowledge_specificity.py` | Per-type edge direction, the margin, the tie-break flag and its provenance, rollback |
| `tests/test_relations.py` | Exact endpoints only, bounded traversal, typed edges, refusals, no fabricated edges |
| `tests/test_migrations_v2.py` | One additive v2 group, v1 fixture upgrade, failed migration rolls back, stores survive reopen |
| `tests/test_context_persist.py` | Snapshot/restore across a relaunch, sensitive text redacted, missing rows tolerated |
| `tests/test_feedback.py` | Three verdicts write rows, answers stay byte-identical, no answer path reads feedback |
| `tests/test_knowledge_overrides.py` | Override applies, removal restores the curated body byte-identically, pack disable |
| `tests/test_reasoning.py` | Unification, transitive chaining, cycle safety, fact and iteration caps, contradictions, citations, route |
| `tests/test_codeintel.py` | Allow-listed discovery, AST index, real import cycles, definite vs heuristic labels, per-module impact and proposed patch text (Code page and chat), the module picker's path filter, deterministic byte-identical reports, writes confined |
| `tests/conftest.py` | Temporary databases and isolated plot directories |

Useful invocations:

```bat
python -m pytest -q tests/test_math.py
python -m pytest -q -k "memory or riddle"
```

The GUI smoke test is checked in (`tests/test_interface_smoke.py`): it builds
the real main window offscreen against a temporary database and switches every
page. Set `QT_QPA_PLATFORM=offscreen` on a headless machine. Theme switching,
document import and summary, settings signals, diagnostics and graceful voice
fallback were additionally exercised by hand.

If a failure message contains mathematical Unicode on a legacy Windows console,
set `PYTHONIOENCODING=utf-8` for the test process.

### Evaluation and benchmarks

Unit tests assert behaviour. Measurements live outside `tests/`:

```bat
python -m evaluation.runner --mode functional --suite all --check
python -m evaluation.benchmark --repeat 3
python -m scripts.docs_index --check
```

The runner executes the suites in `evaluation/datasets/`, compares each metric
with the manifest gate and `evaluation/baselines/p1.json`, and writes
`data/eval/report.json` plus a Markdown companion. Every report records the
commit, branch, dirty file count, a working-tree fingerprint (including the
contents of untracked files), dataset versions and SHA-256 hashes, the Python and
OS versions, installed packages, feature flags, the fixed seed and the per-suite
outcomes. Same commit + same dataset hashes + same config + same seed must
reproduce identical metrics; `generated_at_utc` and durations are excluded from
that check.

The `parity` suite is the P1 refactor gate: 135 cases / 177 turns whose replies
must stay byte-identical to goldens captured from the pre-router implementation
(`evaluation/baselines/parity.json`). It is a regression proof, not a quality
target.

`semantic_quality` is the P2 quality suite: 73 authored conversations asserting
which subsystem answers (`meta["semantic"]`), which operations run, which outcome
statuses appear, and that refusals stay honest. `semantic_holdout` is the same
format over 40 different conversations, **frozen**: a development run reports it
as `held_out` and never executes it, so nothing can be tuned against it. Only a
final pass runs it and applies its gate:

```bat
python -m evaluation.runner --mode final --suite all --include-holdout
```

No test in `tests/` asserts wall-clock time or throughput.

---

## Troubleshooting

### `ModuleNotFoundError: No module named 'PySide6'`

The virtual environment is not active or dependencies were installed into a
different interpreter. Install with the same interpreter you run:

```bat
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

### `Could not find the Qt platform plugin "windows"`

Reinstall PySide6 (`python -m pip install --force-reinstall PySide6`) and make
sure no other Qt installation is on `PATH`. On headless CI, set
`QT_QPA_PLATFORM=offscreen`.

### The window opens but text looks wrong

Use 100–150% Windows display scaling and check **Settings → Appearance → Font
scale**. R-AGI enables high-DPI scaling at startup; very large scaling factors
are limited by the operating system.

### PDF imports as "no extractable text"

The PDF is probably a scan without an OCR layer. pypdf can only extract text
that exists in the file. Convert it with OCR first.

### Microphone button says the add-ons are missing

That is expected without the optional stack:

```bat
.venv\Scripts\python.exe -m pip install vosk sounddevice
```

Then select a Vosk model directory in Settings. Without a model, transcription
cannot start. The rest of the app is unaffected.

### Text-to-speech produces no sound

Check Windows speech voices (Settings → Time & Language → Speech). `pyttsx3`
reports the error in `data/logs/r-agi.log`; R-AGI shows a toast instead of
crashing. Some voices ignore the rate setting.

### `database is locked`

Close other R-AGI windows. The database uses WAL mode, but multiple processes
writing the same local file can still contend. If the file was damaged, close the
app, back up `data/r_agi.sqlite3`, delete it, and relaunch.

### A plot does not appear

Plots are written as PNG files under `data/plots/` and shown inline. A failure is
reported in chat, with details in the log. Matplotlib's GUI backend is not
required.

### The interface freezes

Long work runs on background threads; the only synchronous waits are short
SQLite calls. If the UI stalls, check the log for a runaway expression. Report it
with the log excerpt and the exact input.

### Everything else

Logs are at `data/logs/r-agi.log`. Include the last ~50 lines and the steps to
reproduce when reporting a problem.

---

## Limitations

- **Not an LLM and not AGI.** It knows only what its rules and knowledge base
  contain, and it cannot reason about arbitrary open-ended topics.
- No internet, no browsing, no external APIs, no image generation.
- Knowledge answers are curated from 200 topics in `engines/knowledge.py` and
  `engines/knowledge_more.py`; structured attributes live in `engines/facts.py`.
  Coverage is intentionally finite and expandable.
- Summaries and cross-document answers are extractive, not abstractive: R-AGI
  quotes your files and never rewrites them into new claims.
- Speech-to-text requires optional packages and a downloaded model; no cloud
  fallback exists.
- Mathematical input is limited to the supported syntax and deliberately rejects
  resource-exhausting expressions.
- The interface is desktop-first (minimum 1040×680); it is not a mobile layout.

---

## License

MIT. See [LICENSE](LICENSE).

R-AGI is provided as-is, without warranty. It is a rule-based assistant, not
artificial general intelligence.
