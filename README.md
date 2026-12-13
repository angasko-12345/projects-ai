# projects-ai

[![agentops](https://github.com/angasko-12345/projects-ai/actions/workflows/agentops.yml/badge.svg)](https://github.com/angasko-12345/projects-ai/actions/workflows/agentops.yml) [![ai-token-tracker](https://github.com/angasko-12345/projects-ai/actions/workflows/ai-token-tracker.yml/badge.svg)](https://github.com/angasko-12345/projects-ai/actions/workflows/ai-token-tracker.yml) [![universal-game-agent](https://github.com/angasko-12345/projects-ai/actions/workflows/universal-game-agent.yml/badge.svg)](https://github.com/angasko-12345/projects-ai/actions/workflows/universal-game-agent.yml) [![small-model-fleet](https://github.com/angasko-12345/projects-ai/actions/workflows/small-model-fleet.yml/badge.svg)](https://github.com/angasko-12345/projects-ai/actions/workflows/small-model-fleet.yml) [![mini-llm](https://github.com/angasko-12345/projects-ai/actions/workflows/mini-llm.yml/badge.svg)](https://github.com/angasko-12345/projects-ai/actions/workflows/mini-llm.yml) [![r-agi](https://github.com/angasko-12345/projects-ai/actions/workflows/r-agi.yml/badge.svg)](https://github.com/angasko-12345/projects-ai/actions/workflows/r-agi.yml) [![agent-bridge](https://github.com/angasko-12345/projects-ai/actions/workflows/agent-bridge.yml/badge.svg)](https://github.com/angasko-12345/projects-ai/actions/workflows/agent-bridge.yml)

Local-first AI tools and experiments by [@angasko-12345](https://github.com/angasko-12345).
Each folder is a self-contained project with its own README, dependencies and tests.

AgentOps, Universal Game Agent, mini-llm and AI Token Tracker are the four Python products measured in `.agents/evidence/verification.json`. Every other surviving product with a test suite has its own CI workflow.

The products run on your own machine: there is no hosted backend of ours and no telemetry. Some products need third-party accounts or APIs — Kaggle — and each project README says what it needs.

A complete, verified catalog of every project lives in [PROJECTS.md](PROJECTS.md) and
[`project-index.json`](project-index.json). Independent repositories and local-only
experiments are listed there too.

## Main projects

| Project | What it is | Status | Stack |
|---|---|---|---|
| [**AgentOps**](agentops/) | An orchestrator for the coding-agent CLIs you already have installed (Claude Code, Codex, Copilot, OpenCode, Kilo, Pi and more). It plans, implements, verifies and reviews in isolated Git worktrees, with a SQLite run history and a desktop GUI. | Active · CI | Python, SQLite, Qt |
| [**AI Token Tracker**](ai-token-tracker/) | A desktop dashboard of the tokens used by every AI coding tool on your PC (Claude Code, Codex, Cline, Kilo, Copilot, OpenCode and more). It reads local session files only. | Active | Python, SQLite, Qt |
| [**Universal Game Agent**](universal-game-agent/) | A pixel-only reinforcement-learning testbed: a recurrent PPO agent that learns games from rendered frames, with experiment ledgers and reward diagnostics. | Research · CI | Python, PyTorch |

> Demo media: GUI screenshots are not committed yet. Run each product locally (see its README) until `docs/screenshots/` placeholders are filled: `![AgentOps GUI](agentops/docs/screenshots/agentops-gui.png)` `![AI Token Tracker](ai-token-tracker/docs/screenshots/token-tracker.png)` `![R-AGI chat](small-projects/r-agi/docs/screenshots/r-agi-chat.png)` `![Agent Bridge GUI](small-projects/agent-bridge/docs/screenshots/agent-bridge.png)`

## Smaller projects

| Project | What it is |
|---|---|
| [mini-llm](small-projects/mini-llm/) | A small GPT-style language model written from scratch in PyTorch: tokenizer, training loop, sampling. |
| [Small Model Fleet](small-model-fleet/) | Benchmark harness and Kaggle experiment kernels for a fleet of small specialised language models. |
| [R-AGI](small-projects/r-agi/) | Local offline assistant with cited document Q&A: rule-based Python core, a local bridge server, and web/Qt clients. |
| [Agent Bridge](small-projects/agent-bridge/) | Local-first bridge that lets coding agents, browser chats and local models exchange messages through one loopback server and SQLite database: MCP tools, a dark chat GUI, a Brave/Chrome auto-relay companion, and an opt-in Remote MCP connection for Gemini Developer Mode. |
| [Archived utilities](archive/README.md) | Small utilities and archived toys, archived (not maintained). See [archive/README.md](archive/README.md). |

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

Product names: `agentops`, `ai-token-tracker` (`tracker`), `mini-llm`, `universal-game-agent` (`uga`), `r-agi` (`ragi`), `small-model-fleet` (`smf`), `agent-bridge`.

## Repository layout

```
agentops/               AgentOps orchestrator (Python package + GUI)
ai-token-tracker/       Token usage dashboard
universal-game-agent/   Pixel-based RL testbed
small-model-fleet/      Small-model benchmark harness and Kaggle kernels
small-projects/         mini-llm, r-agi, agent-bridge
archive/                Archived utilities and snapshots
tools/evidence/         Verification-evidence tooling used by CI
tools/obsidian-sync/    One-way agent-memory mirror to Obsidian
.agents/                Agent instructions, plans and verification records
tasks/                  Active-task slot (or pointer) + after-task procedure; live queue: .agents/pending_tasks.md
.agents/memory/archive/ Completed task records, preserved verbatim and searchable
AGENTS.md, pi_AGENTS.md Root instruction shims (canonical copies live in .agents/)
agentops/tests/         AgentOps unit tests and the Issue #4 acceptance scenarios
tasks.py                Dev entrypoint: test / lint / evidence per product
.github/workflows/      Eleven CI workflows: 7 product test workflows, the obsidian-sync tool workflow, the evidence checker, repo-wide ruff and format checks, and the secret scan
```

`rojo/ride-a-noob/` is a separate nested Git repository, gitignored in this
monorepo; see [Independent repositories](#independent-repositories).

## How work gets verified

Changes are developed with coding agents, then checked before they're trusted. Eleven CI workflows: 7 product test workflows, the obsidian-sync tool workflow, the evidence checker, repo-wide ruff and format checks, and the secret scan. Test suites for the surviving products run in CI — AgentOps, Universal Game Agent, mini-llm and AI Token Tracker on Python 3.11, plus R-AGI, Small Model Fleet and Agent Bridge in their own jobs — and `tools/evidence/` records which commands ran and whether they passed in `.agents/evidence/verification.json` for the four measured products. A change isn't done until its tests pass and the evidence is regenerated. Test counts are not quoted in this README — they live in the evidence file.

## Roadmap

Planned work is tracked in [Issues](https://github.com/angasko-12345/projects-ai/issues). Highlights:

- Repo assessment: the built-but-unwired gaps and next steps ([#2](https://github.com/angasko-12345/projects-ai/issues/2))
- AI Token Tracker: per-account limit warnings and session handoff notes ([#13](https://github.com/angasko-12345/projects-ai/issues/13))
- Universal Game Agent: PPO on a live browser game ([#15](https://github.com/angasko-12345/projects-ai/issues/15))

## Independent repositories

Some work lives outside this monorepo and keeps its own history:

| Repository | Visibility | Relationship |
|---|---|---|
| [qr-generator](https://github.com/angasko-12345/qr-generator) | Public | Standalone QR app repository. It has `docs/` and `marketing/` that the monorepo copy lacks, while the monorepo copy has newer `src/util/feedback*.ts` and `review*.ts`. The copies have diverged and were not merged. |
| QR Generator | Local only | Standalone local repository at `D:\admin\code\qr-generator`, extracted 2026-12-12 with history preserved; no GitHub remote created yet. |
| Privacy Audit Tool | Local only | Standalone local repository at `D:\admin\code\privacy-audit-tool`, extracted 2026-12-12 with history preserved; no GitHub remote created yet. |
| Content Experiments | Local only | Standalone local repository at `D:\admin\code\content-experiments` (tiktok-slop-factory, history-yt, youtube-niche-scan extracted 2026-12-13, history preserved, no GitHub remote created yet). |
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
