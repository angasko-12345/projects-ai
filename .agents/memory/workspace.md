# Workspace Memory

> Index of workspaces, repositories, projects, and support directories under `D:\admin\code`. This file owns paths, types, relationships, and pointers only. It does not own repository state or product status.
>
> Last verified: 2026-12-13.

## Workspace root

`D:\admin\code` is the container. It is **not** a Git repository. The main Git repository is `D:\admin\code\projects`.

## Main monorepo

| Path | Type | Relationship | Authoritative memory |
|---|---|---|---|
| `D:\admin\code\projects` | Git monorepo | Main workspace and repository | `project.md` |

## Products

| Path | Type | Relationship | Authoritative memory |
|---|---|---|---|
| `projects\agentops` | Python/PySide6 desktop application | Independent product in the main monorepo | `architecture.md`; `roadmap.md` |
| `projects\universal-game-agent` | Python RL product | Independent product in the main monorepo | `project.md#product-index`; evidence |
| `projects\small-projects\mini-llm` | Python/PyTorch product | Independent product in the main monorepo | `project.md#product-index`; evidence |
| `projects\ai-token-tracker` | Python/SQLite product | Independent product in the main monorepo | `project.md#product-index`; evidence |
| `projects\small-projects\agent-bridge` | Python stdlib/SQLite bridge | Independent product in the main monorepo | `project.md#product-index`; `small-projects/agent-bridge/AGENTS.md` |
| `projects\small-model-fleet` | Python model-training research pipeline | Independent product in the main monorepo | `project.md#product-index` |
| `D:\admin\code\content-experiments\tiktok-slop-factory` | Python/FFmpeg video pipeline | Extracted standalone 2026-12-13 from the main monorepo (history preserved; no GitHub remote yet) | `project.md#product-index`; standalone repository |
| `D:\admin\code\content-experiments\history-yt` | Python YouTube pipeline | Extracted standalone 2026-12-13 from the main monorepo (history preserved; no GitHub remote yet) | `history-yt.md` (extracted product) |
| `projects\rojo\ride-a-noob` | Roblox/Rojo project; nested Git repository | Separate project nested under the main monorepo | `ride-a-noob.md` |

## Research, experiments, and inactive directories

| Path | Type | Relationship | Authoritative memory |
|---|---|---|---|
| `D:\admin\code\content-experiments\youtube-niche-scan` | Python standard-library research tool | Extracted standalone 2026-12-13 from the main monorepo (history preserved; no GitHub remote yet); read-only YouTube API use | `side-workspaces.md#youtube-niche-scan` (extracted product) |
| `projects\archive\tinyllm-snapshot\verytinyllm` | Small Python experiment | Archived snapshot in `archive/tinyllm-snapshot/` (2026-12-12) | `side-workspaces.md#verytinyllm` |

## Related repositories

| Path | Type | Relationship | Authoritative memory |
|---|---|---|---|
| `D:\admin\code\qr-generator-public` | Git repository | Public distribution repository for QR Generator | `project.md#qr-generator` |
| `D:\admin\code\qr-generator` | Git repository | Standalone QR Generator repository extracted from the monorepo 2026-12-12 (history preserved; no GitHub remote yet) | `project.md#qr-generator` |
| `D:\admin\code\privacy-audit-tool` | Git repository | Standalone Privacy Audit Tool extracted from the monorepo 2026-12-12 (history preserved; no GitHub remote yet) | `project.md#support-directories` |
| `D:\admin\code\content-experiments` | Git repository | Standalone Content Experiments repository extracted from the monorepo 2026-12-13 (tiktok-slop-factory, history-yt, youtube-niche-scan; history preserved; no GitHub remote yet) | `project.md#product-index` |
| `D:\admin\code\projects\rojo\ride-a-noob` | Git repository | Nested project repository; separate history from `projects` | `ride-a-noob.md` |

## Independent workspaces

| Path | Type | Relationship | Authoritative memory |
|---|---|---|---|
| `D:\admin\code\outreach` | Non-Git workspace | Independent manual outreach workspace | `side-workspaces.md#outreach` |

## Support directories

| Path | Type | Relationship | Authoritative memory |
|---|---|---|---|
| `projects\tools\evidence` | Python tooling | Generates and checks `.agents/evidence/verification.json` | `project.md#support-directories` |
| `projects\tools\obsidian-sync` | Mirror tooling | Obsidian mirror script/hook; outside this memory operation | `project.md#support-directories` |
| `projects\archive` | Static utilities | Archived HTML and quick scripts; not active products | `project.md#support-directories` |
| `projects\agent-intercom-fix` | Patch/runbook directory | Agent Intercom Windows fix materials | `project.md#support-directories` |
| `projects\rojo\Rokit` | Tooling directory | Rojo/Rokit toolchain home for the Roblox project | `ride-a-noob.md#toolchain` |

## External agent stores

The live agent homes are under `D:\admin\code\cli_files`; several are symlinked from the user profile. They are not workspace repositories. See `global.md#agent-memory-locations` for the store list, limits, and synchronization status.

## Navigation rules

- For repository state and repository-level risks, use `project.md#repository-state`.
- For the nested Roblox repository's Git state, use `ride-a-noob.md`.
- For product detail, use the project-specific memory listed above; this file does not duplicate it.
- For instructions and commands, read the relevant `AGENTS.md`. Memory does not replace instructions.
