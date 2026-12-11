# projects-ai

Local-first AI tools and experiments by [@angasko-12345](https://github.com/angasko-12345).
Each folder is a self-contained project with its own README, dependencies and tests.

AgentOps, Universal Game Agent, mini-llm and AI Token Tracker are the four Python products measured in `.agents/evidence/verification.json`. Every product with a test suite has a CI workflow; TikTok Slop Factory is deliberately left out of the evidence file (its real FFmpeg renders make re-measuring expensive), and QR Generator is a Node app outside that file.

The products run on your own machine: there is no hosted backend of ours and no telemetry. Some products need third-party accounts or APIs — Google Play Billing, YouTube upload and the YouTube Data API, Kaggle, Gemini — and each project README says what it needs.

A complete, verified catalog of every project lives in [PROJECTS.md](PROJECTS.md) and
[`project-index.json`](project-index.json). Independent repositories and local-only
experiments are listed there too.

## Main projects

| Project | What it is | Status | Stack |
|---|---|---|---|
| [**AgentOps**](agentops/) | An orchestrator for the coding-agent CLIs you already have installed (Claude Code, Codex, Copilot, OpenCode, Kilo, Pi and more). It plans, implements, verifies and reviews in isolated Git worktrees, with a SQLite run history and a desktop GUI. | Active · CI | Python, SQLite, Qt |
| [**QR Generator**](qr-generator/) | An Android QR code maker for text, URLs, email, phone and Wi-Fi. Live preview, PNG export and share, history, dark mode, and an optional Pro tier through Google Play. Runs fully on-device, with no ads and no tracking. | Pre-release, heading to Play closed testing | Expo, React Native, TypeScript |
| [**AI Token Tracker**](ai-token-tracker/) | A desktop dashboard of the tokens used by every AI coding tool on your PC (Claude Code, Codex, Cline, Kilo, Copilot, OpenCode and more). It reads local session files only. | Usable | Python, SQLite, Qt |
| [**Universal Game Agent**](universal-game-agent/) | A pixel-only reinforcement-learning testbed: a recurrent PPO agent that learns games from rendered frames, with experiment ledgers and reward diagnostics. | Research · CI | Python, PyTorch |

## Smaller projects

| Project | What it is |
|---|---|
| [mini-llm](small-projects/mini-llm/) | A small GPT-style language model written from scratch in PyTorch: tokenizer, training loop, sampling. |
| [Privacy Audit Tool](small-projects/privacy_audit_tool/) | A read-only Windows tool that finds your forgotten online accounts from mail exports, browser history and usernames. It deletes nothing and runs offline by default; its optional username checks contact external sites. |
| [TikTok Slop Factory](tiktok-slop-factory/) | An experiment that turns short fictional scripts into vertical videos with one command. |
| [histyt](history-yt/) | The history YouTube pipeline: topic → research → script → approval gates → voice, visuals, QA and private upload. |
| [YouTube niche-scan](youtube-niche-scan/) | Read-only YouTube Data API v3 tool that ranks niches by RPM tier and small-channel win rate. |
| [Small Model Fleet](small-model-fleet/) | Benchmark harness and Kaggle experiment kernels for a fleet of small specialised language models. |
| [R-AGI](small-projects/r-agi/) | Local offline assistant with cited document Q&A: rule-based Python core, a local bridge server, and web/Qt clients. |
| [Agent Bridge](small-projects/agent-bridge/) | Local-first bridge that lets coding agents, browser chats and local models exchange messages through one loopback server and SQLite database: MCP tools, a dark chat GUI, a Brave/Chrome auto-relay companion, and an opt-in Remote MCP connection for Gemini Developer Mode. |
| [verytinyllm](small-projects/verytinyllm/), [tinyllm.py](small-projects/tinyllm.py) | Minimal from-scratch character-level PyTorch language models. |
| [quickscripts](archive/quickscripts/), [Cube Timer](archive/Cube%20Timer.html) | Small utilities, archived (not maintained). |

## Quick start

Each project installs separately. Two examples:

```bash
git clone https://github.com/angasko-12345/projects-ai.git
cd projects-ai

# AgentOps (Python 3.11+)
cd agentops
pip install -e .
python -m agentops agents      # detect installed agent CLIs
python -m agentops gui

# QR Generator (Node.js LTS)
cd ../qr-generator
npm install
npx expo start
```

See each project's README for full setup, configuration and tests.

## Dev commands

`tasks.py` at the repo root is one stdlib-only entrypoint that runs the same commands CI and the product docs run. It works the same in PowerShell and bash, and installs nothing (install each product's dependencies first).

```powershell
python tasks.py list                    # products and the exact commands behind them
python tasks.py test agentops           # unit suite + tests/acceptance_test.py
python tasks.py test all                # every Python product's suite
python tasks.py lint                    # ruff check . with the repo-wide config
python tasks.py format-check mini-llm   # ruff format --check on one product
python tasks.py evidence ai-token-tracker   # regenerate + check verification evidence
```

Product names: `agentops`, `ai-token-tracker` (`tracker`), `mini-llm`, `universal-game-agent` (`uga`), `privacy-audit`, `tiktok-slop-factory`, `history-yt` (`histyt`), `youtube-niche-scan` (`niche`), `r-agi` (`ragi`), `small-model-fleet` (`smf`), `agent-bridge`.

## Repository layout

```
agentops/               AgentOps orchestrator (Python package + GUI)
qr-generator/           Android QR app (Expo)
ai-token-tracker/       Token usage dashboard
universal-game-agent/   Pixel-based RL testbed
history-yt/             History YouTube video pipeline
youtube-niche-scan/     YouTube niche research tool
tiktok-slop-factory/    Video generation experiment
small-model-fleet/      Small-model benchmark harness and Kaggle kernels
small-projects/         mini-llm, privacy audit tool, r-agi, agent-bridge, verytinyllm, tinyllm.py
archive/                Unmaintained standalone files (Cube Timer, quickscripts)
tools/evidence/         Verification-evidence tooling used by CI
tools/obsidian-sync/    One-way agent-memory mirror to Obsidian
.agents/                Agent instructions, plans and verification records
tasks/                  Active-task slot (or pointer) + after-task procedure; live queue: .agents/pending_tasks.md
.agents/memory/archive/ Completed task records, preserved verbatim and searchable
AGENTS.md, pi_AGENTS.md Root instruction shims (canonical copies live in .agents/)
agentops/tests/         AgentOps unit tests and the Issue #4 acceptance scenarios
tasks.py                Dev entrypoint: test / lint / evidence per product
.github/workflows/      Sixteen CI workflows: 12 product test workflows, the obsidian-sync tool workflow, the evidence checker, repo-wide ruff and format checks, and the secret scan
```

`rojo/ride-a-noob/` is a separate nested Git repository, gitignored in this
monorepo; see [Independent repositories](#independent-repositories).

## How work gets verified

Changes are developed with coding agents, then checked before they're trusted. Test suites for every product run in CI — AgentOps, Universal Game Agent, mini-llm and AI Token Tracker on Python 3.11, plus TikTok Slop Factory, QR Generator, the Privacy Audit Tool, history-yt, YouTube niche-scan, R-AGI, Small Model Fleet and Agent Bridge in their own jobs — and `tools/evidence/` records which commands ran and whether they passed in `.agents/evidence/verification.json` for the four measured products. A change isn't done until its tests pass and the evidence is regenerated. Test counts are not quoted in this README — they live in the evidence file.

## Roadmap

Planned work is tracked in [Issues](https://github.com/angasko-12345/projects-ai/issues). Highlights:

- Repo assessment: the built-but-unwired gaps and next steps ([#2](https://github.com/angasko-12345/projects-ai/issues/2))
- AI Token Tracker: per-account limit warnings and session handoff notes ([#13](https://github.com/angasko-12345/projects-ai/issues/13))
- QR Generator: local-business lead finder for Bacoor/Cavite ([#14](https://github.com/angasko-12345/projects-ai/issues/14))
- Universal Game Agent: PPO on a live browser game ([#15](https://github.com/angasko-12345/projects-ai/issues/15))
- Privacy Audit Tool: a recurring-charge scan from bank statements ([#16](https://github.com/angasko-12345/projects-ai/issues/16))

## Independent repositories

Some work lives outside this monorepo and keeps its own history:

| Repository | Visibility | Relationship |
|---|---|---|
| [qr-generator](https://github.com/angasko-12345/qr-generator) | Public | Standalone QR app repository. It has `docs/` and `marketing/` that the monorepo copy lacks, while the monorepo copy has newer `src/util/feedback*.ts` and `review*.ts`. The copies have diverged and were not merged. |
| [ride-a-noob](https://github.com/angasko-12345/ride-a-noob) | Private | Separate Rojo/Roblox repository nested at `rojo/ride-a-noob/`; its history is not part of this monorepo. |
| [outreach](https://github.com/angasko-12345/outreach) | Private | Manual Facebook outreach toolkit at `D:\admin\code\outreach`. `leads.csv` and `samples/` are git-ignored and never pushed. |
| [OpenFrontHOI4](https://github.com/angasko-12345/OpenFrontHOI4) | Public | No local checkout was found under `D:\admin\code` during the 2026-11-18 audit. |
| [qr-poster-service](https://github.com/angasko-12345/qr-poster-service) | Private | No local checkout was found under `D:\admin\code` during the 2026-11-18 audit. |
| [Worlds-Divided](https://github.com/angasko-12345/Worlds-Divided) | Private | No local checkout was found under `D:\admin\code` during the 2026-11-18 audit. |

`D:\admin\code\kagglegpt` is still local-only: one inference script plus a 1.79 GB
resume bundle that is not uploaded. See [PROJECTS.md](PROJECTS.md) for details.

## Contributing

Bug reports and ideas are welcome. Open an issue and name the project in the title, for example `[agentops] ...`. For code, keep each PR to one project and include tests.

## License

[GPL-3.0](LICENSE)
