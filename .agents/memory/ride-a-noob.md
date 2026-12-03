# Ride a Noob Memory

> Project memory for the Roblox simulator. This file owns the separate repository's Git state, Studio context, architecture, constraints, and planning queue. Paths/types are indexed in `workspace.md`; main-monorepo state is in `project.md#repository-state`.
>
> Last verified: 2026-11-13.

## Scope and location

- Project: **Ride a Noob** — a Roblox simulator experience, “Ride an NPC!”.
- Location: `workspace.md` → `projects\rojo\ride-a-noob`.
- Repository: nested Git repository, separate history from the main `projects` monorepo.
- Planning/research set: `.agents/outputs/ride-a-noob/` (12 documents). Start with `HANDOFF.md`, then `ART_DIRECTION.md`, `MAP_REDESIGN.md`, `ENVIRONMENT_ASSET_PIPELINE.md`, `VISUAL_QUALITY_STANDARD.md`, `IMPLEMENTATION_ROADMAP.md`, `ACCEPTANCE_TESTS.md`, `PROJECT_ARCHITECTURE.md`, `TECHNICAL_AUDIT.md`, `GAMEPLAY_AUDIT.md`, `PERFORMANCE_AUDIT.md`, and `REPOSITORY_RESEARCH.md`/`TOOLCHAIN_PLAN.md`.

## Separate repository state

This section is the sole owner of the Ride a Noob repository state.

- Branch: `main`.
- HEAD: `31207bd`.
- Worktree: clean at the 2026-11-13 check.
- History: 2 commits.
- Contents: foundation only — `default.project.json`, `build/*.rbxlx`, and placeholder `src/`, `tests/`, `tools/`, and `assets/` containers. The playable Studio place is **not** stored in this repository.
- The repo being clean does not mean the Studio place is unchanged. Studio is a separate artifact and has not been re-opened during this migration.

## Studio context

> **Documented 2026-11-06 from the planning handoff; not re-opened or re-verified during this migration.** Re-check the live Studio state before acting.

- Experience: “Ride an NPC!”; place `Place1`; edit mode.
- Scale: **43 scripts / 26,710 lines**.
- Workspace: **1,036 primitive `BasePart`**, **0 `MeshPart`**, 0 `WedgePart`, 0 `UnionOperation`.
- Distribution by container: `Scenery` 694, `Clouds` 104, `FlightArea` 110, `Track` 69, `Plaza` 40, `MapFloor` 16.
- Terrain: one child (`Clouds`); the map is a flat grass slab spanning approximately `x −1100..1100`, `z −348..7300`.
- Lighting: Sky, SunRays, Atmosphere, Bloom, DepthOfField, and **two `ColorCorrectionEffect` objects** (`ColorGrade`, `ColorCorrection`).
- Five zones (from `ZoneConfig`, 468 lines): Meadow (0–1000 m), Beach (1000–2000 m), Cloud Kingdom (2000–3500 m), Storm Sky (3500–5000 m), Outer Space (5000–6000 m).
- Part budget: `Z.MAX_PARTS = 900`, `Z.WALK.maxParts = 220`. The place already exceeds the budget at 1,036 primitives; the overhaul must reduce primitives while adding mesh quality.
- Known defects: zero meshes across the 1,036 `BasePart` total, effectively absent terrain, duplicate color correction, seven empty audio asset IDs (`Alarm`, `AlarmStinger`, `Heartbeat`, `Steal`, `Delivered`, `Failed`, `Unlock`), flat-slab hub, color-swap biomes, no LOD system, all monetization IDs and badge IDs zero by design, and a stale “No DataStore persistence” memory doc.

### Systems that must not be replaced

- **`SaveService`:** versioned records, migrations, retries, session locks, backups, injectable seams.
- **`Guard`:** token-bucket rate limits, argument sanitizers, `Guard.event`/`func`/`serverOnly`; `Guard.forget` is called on leave.
- **`ProcessReceipt`:** idempotent via granted receipts plus DataStore `seen`; grants only after success.
- **Ride simulation:** server-authoritative, kinematic, anchored, non-colliding, `PivotTo` each Heartbeat; do not convert to physics.
- **Deterministic world build:** `ZoneConfig.SEED = 5150`; server, client, and `ZoneWorld` must agree.

## Hard constraints

- Do not replace `SaveService`, `Guard`, or `ProcessReceipt`.
- Do not change the `state.ext` schema without an additive, backward-compatible migration.
- Do not change the kinematic ride model to physics.
- Do not change gameplay tuning as a side effect of a visual change.
- Do not change the coordinate contract without an approved migration: `RAMP_TOP_Z`, zone `from`/`to`, `LANE_HALF`, `PROP_X_MAX`, `MARKER_X`, `KEEP_OUT_RECTS`, nest positions, `WALK` bounds, and the landing-pad rect.
- Do not run automated multi-edits on config modules without reading them first.
- Do not touch production player data, production DataStore keys, or production receipts during testing.
- Do not run StyLua repo-wide in one commit; do not enable `--!strict` globally on day one.
- Do not invent placeholder monetization or badge IDs.
- Do not start visual work before the P0 safe-foundation steps pass.

## Planning queue

Legend: ☐ not started · ◐ in progress · ☑ done · ✗ blocked.

- **P0 — Safe foundation (blocking):** 0/8 complete. P0-1 (freeze/backup, test universe, production untouched) → P0-2 (Rojo source-control baseline) are the immediate blockers. Remaining P0: stale memory doc, remote argument validation, Guard id-0 calls, receipt edge cases, save shutdown, economy authority.
- **P1 — Art direction and map redesign:** 0/11. Starts with art-direction lock, environment kit, terrain, Sunny Meadow showcase, hub, five biomes, zone gates, and gameplay presentation.
- **P2 — Performance, UI, audio, polish:** 0/8. Profiling baseline is a gate; no optimization before it.
- **P3 — Content and launch polish:** 0/4.

### First actions

1. Back up the binary place to a local `.rbxl` outside the repo, read-only, tagged `pre-refactor`.
2. Create a separate test universe and set `DATASTORE_NAME = "RideANoob_test"` there only; production stays `RideANoob_v1`.
3. Establish the Rojo source-control baseline per `TOOLCHAIN_PLAN.md`; verify a clean round-trip.
4. Run the core-loop regression (`ACCEPTANCE_TESTS.md` B1) before changing visuals.
5. Then start `TASK_QUEUE.md` at P0-1/P0-2.

## Toolchain

- Rojo/Rokit tooling lives under `projects\rojo\Rokit`; the repo has `default.project.json` and `build/*.rbxlx`.
- The Rojo toolchain directory is outside the nested project repository; do not stage or clean it as part of memory work.
- Do not read or copy any credential-bearing tool configuration. Treat tool auth files as secrets.

## Risks and unknowns

- No profiling captures exist. Performance numbers in the planning set are gates, not measurements.
- `Workspace.StreamingEnabled` is unverified.
- `UserOwnsGamePassAsync(player.UserId, p.id)` with `p.id = 0` is unverified and likely throws.
- Remote argument type-validation coverage is unverified; Guard rate-limits but does not type-check.
- `BindToClose` save/lock release is unverified.
- Reward FX quality is unverified; no capture.
- Studio facts above may have changed since 2026-11-06.

### Human decisions required

1. Art-direction approval (Storybook Low-Poly recommended).
2. Monetization: enable real products/passes and verify receipts, or document “off.”
3. Badges: enable real IDs or document “off.”
4. Map migration: retrofit within existing coordinates, or approve a true geometry migration.
5. Antislop timing: during implementation or after.

## Next inspection targets

1. Read `HANDOFF.md` and `TASK_QUEUE.md` in full; confirm P0 counts against the checkboxes.
2. Re-check the nested repository state with `git -C rojo/ride-a-noob status` before relying on the clean/`31207bd` snapshot.
3. Use `list_roblox_studios` and `get_studio_state` before any Studio action; do not trust the 2026-11-06 snapshot as live.
4. Verify the binary place backup and the test-universe DataStore name before any code or map work.
5. Read `PROJECT_ARCHITECTURE.md`, `TECHNICAL_AUDIT.md`, and `ACCEPTANCE_TESTS.md` before changing systems.

## Source pointers

- `.agents/outputs/ride-a-noob/HANDOFF.md` — mandate, Studio facts, read order, hard constraints, rollback.
- `.agents/outputs/ride-a-noob/TASK_QUEUE.md` — P0–P3 executable queue and acceptance criteria.
- `.agents/outputs/ride-a-noob/PROJECT_ARCHITECTURE.md` — system map and art layer.
- `.agents/outputs/ride-a-noob/TECHNICAL_AUDIT.md` — confirmed defects and debt.
- `.agents/outputs/ride-a-noob/PERFORMANCE_AUDIT.md` — performance gates and unknowns.
- `projects/rojo/ride-a-noob/default.project.json` — Rojo project mapping.
