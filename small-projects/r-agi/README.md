# R-AGI (Real AGI)

A local, rule-based desktop assistant. R-AGI classifies intent with patterns,
keywords and fuzzy matching, answers from a hand-curated knowledge base, solves
mathematics with SymPy, and remembers facts in SQLite. It runs entirely on your
machine.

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
| Chat | Intent classification (30 intents), regex + keyword + fuzzy matching, conversation context, follow-ups, 200 curated topics, 49 structured fact entities with comparisons and rankings, 24 jokes, 16 riddles |
| Personality | Sarcastic, witty, friendly; five intensity levels |
| Memory | `/remember`, `/recall`, `/forget`, `/clear`; SQLite persistence; sensitive-data guardrails |
| Mathematics | Arithmetic, fractions, powers, roots, logarithms, trigonometry, factorials, equation solving, simplification, derivatives, integrals, plots and step-by-step explanations |
| Documents | TXT, Markdown and PDF import, text extraction, keyword search, extractive summaries, page-wise preview, use-in-chat, cross-document Q&A with sentence and page citations |
| Voice | Offline text-to-speech with pyttsx3; optional fully offline speech recognition with Vosk + sounddevice |
| Diagnostics | CPU, RAM, disk, Python/OS details, uptime, message counts, capability checks |
| Interface | Modern sidebar, conversation history, search, chat bubbles, timestamps, copy, multiline composer, dark/light themes, font scaling, toasts, empty states |
| Privacy | No network calls, no telemetry, no accounts, no API keys. Everything lives under `data/` in this folder |
| Quality | Type hints, docstrings, logging, parameterized SQL, background workers, 254 automated tests |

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
.venv\Scripts\python.exe main.py
```

or, with an active environment:

```bat
python main.py
```

On first launch R-AGI creates `data/`, initializes the SQLite database, applies
the dark theme and opens a new conversation. No setup wizard and no network
access are involved.

---

## Running R-AGI

The window is organised around a collapsible sidebar:

- **New chat** (`Ctrl+N`) starts a conversation.
- **Command palette** (`Ctrl+K`) searches pages, commands, recent conversations
  and all 200 knowledge topics in one place. Pick a topic to ask about it
  immediately, or pick a command to stage it in the composer.
- **Search conversations** (`Ctrl+Shift+K`) filters history by title and message
  text. The palette also includes recent conversations.
- **Recents** lists conversations with relative timestamps. Right-click a row to
  rename or delete it, or use the trash button shown on hover.
- **Workspace pages** — Chat, Documents, Knowledge, Diagnostics, Settings. The
  Knowledge page browses all 200 topics with full-text search, tags, related
  topics, and a one-click **Ask about this** action.
- **Theme toggle** in the sidebar footer switches dark/light immediately.
- The sidebar footer also shows the application version.

Type in the composer and press **Enter** to send, **Shift+Enter** for a new line.
Replies stream in from a background worker, so the interface stays responsive.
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

### Knowledge library

R-AGI ships **200 hand-written knowledge entries** across space, Earth science,
biology, chemistry, geography, countries and capitals, history, civics,
computing, technology, mathematics and statistics, economics, arts and music,
religion, philosophy, psychology and everyday health. Every entry carries
aliases and tags. Lookup is pure code — exact keys, phrase containment, token
overlap and fuzzy scoring — with no retrieval model and no network access. It
also reports a confidence score and rejects weak partial matches instead of
answering the wrong topic. When two topics are genuinely close, R-AGI asks a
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
pack are merged into one searchable library. The **Knowledge** page provides
search, tags, related topics and a one-click ask action, and the command palette
includes every topic. If a topic is missing, R-AGI says so instead of inventing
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
memory and data sections. Theme changes, timestamp visibility, personality
level, font scale and the document-Q&A toggle apply immediately and persist in
SQLite; no restart is required.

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
├── main.py                  Entry point: high-DPI, theme, window, shutdown
├── config.py                Metadata, paths, defaults, logging, uptime
├── requirements.txt
├── README.md
├── DESIGN_SYSTEM.md
├── LICENSE
├── pytest.ini
│
├── core/                    Qt-free orchestration
│   ├── brain.py             Brain.respond(): classify → context → dispatch → persist
│   ├── intent.py            30 intents, regex/keyword/fuzzy classifier
│   ├── context.py           Per-conversation state (last intent, riddle, document)
│   ├── personality.py       Tone, openers, closers, sarcasm level
│   ├── memory.py            Explicit facts + sensitive-data refusal
│   └── response_engine.py   Chat formatting, dates, clocks, fallbacks
│
├── engines/                 Pure-Python domain engines
│   ├── mathematics.py       SymPy parsing, solving, calculus, plots, steps
│   ├── knowledge.py         200 curated topics with aliases and tags
│   ├── knowledge_more.py    Second curated knowledge pack (69 topics)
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
├── database/database.py     Schema, migrations, repositories (WAL, RLock)
├── assets/icons, assets/fonts
├── tests/                   pytest suite
└── data/                    Created at runtime
```

### Request flow

1. `ChatPage` validates the input and appends the user bubble.
2. `TaskRunner` runs `Brain.respond()` on a `QThreadPool` worker.
3. `Brain` stores the user message, classifies intent, consults conversation
   context, dispatches to an engine, and persists the reply.
4. The worker's result is queued back to the GUI thread.
5. `ChatPage` renders the reply, refreshes the header, and emits
   `conversation_updated` so the sidebar and window title stay in sync.

`Brain` imports no Qt, which keeps it unit-testable and thread-safe. The SQLite
connection is shared behind a re-entrant lock; every query is parameterized.

---

## Design system

The interface is driven by `design/tokens.py` and generated QSS in
`design/stylesheet.py`. Components never hard-code hex colours, padding, radii or
font sizes. Both themes switch live through `ThemeManager`, including custom
SVG icons generated for the new palette.

See [DESIGN_SYSTEM.md](DESIGN_SYSTEM.md) for tokens, component inventory,
theming lifecycle, accessibility rules and extension guidance.

---

## Testing

Run the suite from the project root:

```bat
.venv\Scripts\python.exe -m pytest -q
```

Current suite (254 tests):

| File | Covers |
| --- | --- |
| `tests/test_math.py` | Arithmetic, fractions, roots, logs, trig, solving, calculus, plotting, rejection of unsafe expressions |
| `tests/test_intent.py` | Greetings, math/document/diagnostics routing, fuzzy matching, fallbacks, memory commands |
| `tests/test_memory.py` | Save/recall/forget/clear, filtering, persistence across reopen, sensitive-data refusal, truncation |
| `tests/test_brain.py` | End-to-end replies, bare topic words, contextual “any more?” follow-ups, expanded knowledge routes, ambiguous-topic clarification and resolution, joke rotation, small talk, riddle state, document summaries, all slash commands, history/clear semantics |
| `tests/test_documents.py` | TXT/MD/PDF loading, encoding fallback, search snippets, extractive summaries, non-execution |
| `tests/test_knowledge.py` | Topic routing across space, Earth science, biology, chemistry, geography, history, computing, statistics, arts and finance; 200-topic breadth, unique keys and unknown-topic handling |
| `tests/test_knowledge_eval.py` | 88-question top-1 accuracy evaluation plus 6 unknown questions, confidence and ambiguity behavior |
| `tests/test_facts.py` | Country/planet/mountain/ocean/river attributes, comparison direction, compare tables, rankings and their honesty guards, unit conversions and their refusals, entity cards, unknown entities and brain integration |
| `tests/test_docqa.py` | Passage splitting with page and line numbers, tf-idf ranking, phrase and active-document boosts, every document-question phrasing, cited brain answers, and the settings toggle |
| `tests/test_conversation.py` | Joke/riddle inventory and unique IDs, every riddle solution, expanded small-talk rules, whole-word matching, capability text |
| `tests/test_richtext.py` | Bold/code rendering, safe italics, no corruption of multiplication in math answers |
| `tests/conftest.py` | Temporary databases and isolated plot directories |

Useful invocations:

```bat
python -m pytest -q tests/test_math.py
python -m pytest -q -k "memory or riddle"
```

The GUI was additionally smoke-tested offscreen: launch, page switching,
theme switching, sending a message through the worker pipeline, document import
and summary, settings signals, diagnostics, and graceful voice fallback.

If a failure message contains mathematical Unicode on a legacy Windows console,
set `PYTHONIOENCODING=utf-8` for the test process.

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
