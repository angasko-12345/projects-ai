# REPOSITORY_RESEARCH.md — Ride a Noob (REVISED)

Scope: development infrastructure + **environment art pipeline**. Each entry: purpose, relevant techniques, maintenance, fit against *this* codebase, decision.

> Two repos were fetched and read this session (`Gzeu/roblox-procedural-worlds`, `maddoxbouldin/roblox-runtime-terrain`); `Roblox/creator-docs` metadata was fetched. The rest are assessed from established knowledge — verify current state before adopting.

---

## Part A — Development infrastructure

### A1. `Roblox/roblox-studio-agent-plugin`
**Purpose:** lets an AI agent drive Studio via MCP. **This project is already using it** (the session runs through the MCP).
**Fit:** already adopted. No action. **Verdict: ADOPTED.**

### A2. `rojo-rbx/rojo`
**Purpose:** filesystem ⇄ Studio sync; turns scripts into text. **Critical** for this project: 26,710 lines currently live only in a binary place.
**Fit:** maps code containers cleanly; selective sync is mandatory because `Workspace` has duplicate instance names and terrain. **Verdict: ADOPT (core enabler).**

### A3. `rojo-rbx/rokit`
**Purpose:** toolchain version manager. **Verdict: ADOPT** — pins Rojo/StyLua/Selene/LSP across machines and CI.

### A4. `JohnnyMorganz/luau-lsp`
**Purpose:** Luau type checking + IntelliSense. **Verdict: ADOPT** — catches nil/typo bugs in config tables (this project has large config modules).

### A5. `JohnnyMorganz/StyLua`
**Purpose:** formatter. **Verdict: ADOPT — diff-scoped only.** Never repo-wide in one commit.

### A6. `Kampfkarren/selene`
**Purpose:** linter. **Verdict: ADOPT in warn mode first**, record a baseline error count.

### A7. `UpliftGames/testez`
**Purpose:** in-place unit tests. **Fit:** the code already has test seams — `Guard` is "pure Lua … so it also runs in the headless tests" (`Guard:10`), `Guard.clock` is replaceable (`:40`), `SaveService.new` injects store/clock, `HangarConfig` has pure helpers, `HangarServer` exposes `_G.__HangarTest` (`:2367`). **Verdict: ADOPT** — it is consistent with the author's design, not a foreign addition.

### A8. `Sleitnick/RbxUtil`
**Purpose:** utility library. **Verdict: STUDY — selective only.** Do not import wholesale; the project is dependency-free.

### A9. `evaera/roblox-lua-promise`
**Purpose:** async/promise abstraction. **Verdict: AVOID in the save path.** SaveService already handles retries deterministically; promises add failure modes. Optional elsewhere only.

### A10. `MadStudioRoblox/ProfileStore`
**Purpose:** production-grade profile persistence. **Verdict: AVOID.** SaveService is already versioned/migrated/locked/backed-up. Replacing it risks production data for no gain.

### A11. `UpliftGames/wally`
**Purpose:** package manager. **Verdict: AVOID.** The project is dependency-free; Wally would be net-negative.

---

## Part B — Environment art pipeline (NEW for the visual overhaul)

### B1. `Gzeu/roblox-procedural-worlds` — **STUDY / SELECTIVE REUSE**
**What it is (fetched):** Python offline world generator. JSON config → `.rbxlx`. Features: river carving (hydraulic erosion), dungeon rooms, underground layers (bedrock/stone/dirt/surface), semi-random towers and ruins, `BiomeBlending.lua` gradient-noise transitions, `ChunkHandler.lua v4` async chunk loading via `task.defer`, `MobAI.lua v5`, `--watch` rebuild, `--format rojo` export.
**Relevant to this project:**
- **The offline pre-bake model.** Generate terrain heightmap and base geometry outside Studio, import as models. This is the correct way to build 6,000 m of corridor ground without hand-editing terrain.
- **Biome blending** — gradient-noise soft transitions between zones; directly applicable to the 50–100 m blend bands in `MAP_REDESIGN.md` §5.
- **`--format rojo` export** — shows how generated geometry can enter a Rojo workflow.
**Not relevant:** dungeons, underground layers, mobs — this game has none.
**Migration risk:** medium. It writes standalone `.rbxlx`, so you import models rather than merging into the existing place. Manageable.
**Verdict: reuse the heightmap pre-bake idea and the blending approach. Do not import its runtime.**

### B2. `maddoxbouldin/roblox-runtime-terrain` — **STUDY, CONCEPTS ONLY**
**What it is (fetched):** runtime terrain generation. Chunk-based loading/unloading around players, Parallel Luau Actor workers, fractal-noise heightmaps, smoothed surfaces, caves, springs, deterministic vegetation, optional ore/chests. Creates folders/events/workers at runtime; no Workspace setup needed. CC0 licence.
**Relevant to this project:**
- **Chunk streaming** — if the corridor terrain becomes heavy, streaming by distance is the right optimization. This repo is a working reference.
- **Parallel Luau for terrain computation** — a real technique to keep server frame time down.
- **Deterministic generation from a shared server seed** — this *validates* the existing `ZoneConfig` approach (`Z.SEED = 5150` → same layout on server/client/builder). The repo does the same thing at larger scale.
**Not relevant:** caves, ore, chests, "generate around players" — this game has a *fixed, deterministic corridor*, so wholesale adoption would fight `ZoneConfig`.
**Migration risk:** high if imported wholesale (competing terrain ownership); low if only concepts are borrowed.
**Verdict: borrow streaming + Parallel Luau patterns. Keep `ZoneConfig` as the single source of truth.**

### B3. `Roblox/creator-docs` — **ADOPT AS REFERENCE**
**What it is (fetched metadata):** official open-source Creator documentation, 891 stars, actively pushed Nov 2026, not archived, ~34 MB.
**Use:** authoritative source for `Terrain` APIs, `StreamingEnabled`, `MeshPart` LOD, lighting/post-processing, and performance budgets. Prefer it over forum answers.
**Verdict: reference only. No code dependency.**

---

## Part C — What to adopt for the visual overhaul

| Need | Adopt |
|---|---|
| Terrain relief for the corridor | native `Terrain` + pre-baked heightmap (B1 idea) |
| Kit meshes | Studio Assistant `generate_mesh` / `generate_procedural_model` (already available in the toolset) |
| Hero landmarks | Studio Assistant mesh generation; Blender only if topology must be exact |
| Chunk streaming for heavy terrain | B2 concepts, not code |
| Authoritative API reference | B3 |
| Asset upload | Open Cloud (`open_cloud_invoke`) |
| Asset versioning | Git LFS for `.rbxm` + manifest module for IDs |

**Do not adopt:** neither procedural repo as a dependency. Neither solves the actual bottleneck (primitive props + flat ground + no meshes). The kit strategy (`ENVIRONMENT_ASSET_PIPELINE.md` §4) is the higher-leverage move.
