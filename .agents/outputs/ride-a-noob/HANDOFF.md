# HANDOFF.md — Ride a Noob Visual Overhaul

**To:** Opus 5.5 (implementation model)
**From:** planning/research/audit model
**Status:** research complete. Nothing in the game has been modified. Every change is yours to make.

Read this file first. It tells you where to start, what is already known (so you do not re-audit), and what you must not touch.

---

## 1. The mandate

Transform **Ride a Noob** into a visually distinctive, polished Roblox simulator. Maps and visual presentation are the top priority. Gameplay and persistence systems are preserved — not rewritten.

**Verified starting reality:** the game works, is well-engineered defensively, and looks like default Roblox. It is **1,036 primitive `BasePart` with zero meshes over a flat grass slab.**

---

## 2. Studio connection

| Field | Value |
|---|---|
| Studio instance | `ec147da1-da96-47cb-b475-0b309f1b880c` |
| Place | `Place1` (experience "Ride an NPC!") |
| placeId | `136698735320803` |
| Mode | Edit |

Always call `list_roblox_studios` first and pass `studio_id` on every tool call. Re-verify state with `get_studio_state` before acting — a human may have edited since this handoff.

---

## 3. Read order for the 12 documents

1. **`HANDOFF.md`** — this file.
2. **`ART_DIRECTION.md`** — the chosen look (Storybook Low-Poly) and why.
3. **`MAP_REDESIGN.md`** — per-biome plans and the hub rebuild.
4. **`ENVIRONMENT_ASSET_PIPELINE.md`** — how to actually produce the assets.
5. **`VISUAL_QUALITY_STANDARD.md`** — the pass/fail bars.
6. **`IMPLEMENTATION_ROADMAP.md`** — P0→P3 task sequence.
7. **`ACCEPTANCE_TESTS.md`** — how each task is verified.
8. **`PROJECT_ARCHITECTURE.md`** — system map and the art layer.
9. **`TECHNICAL_AUDIT.md`** — confirmed defects and visual technical debt.
10. **`GAMEPLAY_AUDIT.md`** — presentation/feel gaps.
11. **`PERFORMANCE_AUDIT.md`** — what to measure and the visual budget.
12. **`REPOSITORY_RESEARCH.md`** + **`TOOLCHAIN_PLAN.md`** — tooling and repo decisions.

---

## 4. Verified facts (do not re-audit these)

### Scale
- **43 scripts, 26,710 lines.**
- `Workspace` = **1,036 `BasePart`**; `MeshPart: 0`; `WedgePart: 0`; `UnionOperation: 0`.
- `Scenery` 694 · `Clouds` 104 · `FlightArea` 110 · `Track` 69 · `Plaza` 40 · `MapFloor` 16.
- `Workspace.Terrain` has **1 child** (`Clouds`). Map is a flat grass slab `x −1100..1100, z −348..7300`.
- `Lighting`: Sky, SunRays, Atmosphere, Bloom, DepthOfField, **2× ColorCorrectionEffect** (`ColorGrade`, `ColorCorrection`).

### Systems that are genuinely strong — DO NOT REPLACE
- **`SaveService`** (369 lines): versioned records, migrations, retries, session locks, backups; injectable store/clock/wait/budget seams. Production-critical.
- **`Guard`** (178 lines): token-bucket rate limits (`Guard.LIMITS`), argument sanitizers (`str/num/int/bool/oneOf/clampNum`), `Guard.event`/`func`/`serverOnly`. `Guard.forget` exists (`Guard:83`) and is called on leave (`RideGameServer:1698`).
- **`ProcessReceipt`** (`HangarServer:2227–2250`): idempotent via `grantedReceipts` + DataStore `seen`; grants only after success; returns `PurchaseGranted` after. Textbook correct.
- **Ride simulation:** server-authoritative and kinematic. Anchored, `CanCollide=false`, server `PivotTo` each Heartbeat, player welded to `DriveSeat`. Phases ready → ground → ramp → air → landed.
- **Deterministic world build:** `ZoneConfig.SEED = 5150` → server, client, and `ZoneWorld` agree on layout. Preserve this.

### The five zones (`ZoneConfig`, 468 lines)
| # | id | display | from→to (m) | props |
|---|---|---|---|---|
| 1 | Meadow | SUNNY MEADOW | 0→1000 | tree 34, bush 22, flowers 18, rock 8 |
| 2 | Beach | BREEZY BEACH | 1000→2000 | palm 30, umbrella 16, sandcastle 10, rock 6 |
| 3 | Clouds | CLOUD KINGDOM | 2000→3500 | cloud 30, cloudpillar 8, rainbow 4 |
| 4 | Storm | STORM SKY | 3500→5000 | stormcloud 26, lightning 10 |
| 5 | Space | OUTER SPACE | 5000→6000 | asteroid 18, planet 3, star 30 |

`Z.MAX_PARTS = 900` (mobile budget), `Z.WALK.maxParts = 220`. **The place already exceeds this at 1,036 — the overhaul must reduce primitives while adding mesh quality.**

### Confirmed defects
| Defect | Location | Class |
|---|---|---|
| 1,034 primitives, 0 meshes | whole `Workspace` | [CD] |
| Terrain effectively absent | `Workspace.Terrain` | [CD] |
| Duplicate ColorCorrectionEffect | `Lighting` | [CD] |
| 7 empty audio asset IDs (`Alarm`, `AlarmStinger`, `Heartbeat`, `Steal`, `Delivered`, `Failed`, `Unlock`) | `FXConfig:18` | [CD] |
| Hub is a flat slab | screenshot | [CD] |
| Part budget exceeded (1,036 > 900) | `Workspace` vs `ZoneConfig` | [CW] |
| Biomes are colour swaps | `ZoneConfig.RECIPES` | [CW] |
| No LOD system | — | [CW] |
| All monetization IDs = 0 | `HangarConfig:253,287–297` | [CW — designed inert] |
| All badgeIds = 0 | `QuestConfig:117–148` | [CW — designed inert] |
| Stale "No DataStore persistence" doc | `ZeroScript.Memory` | [CW] |

### Known unknowns (verify before claiming)
- **No profiling captures taken.** Every performance number is a *gate*, not a measurement.
- `Workspace.StreamingEnabled` — **unverified**. Check it.
- `UserOwnsGamePassAsync(player.UserId, p.id)` reached with `p.id = 0`? — **unverified**, likely throws. Check `HangarServer` ≈1836–1839.
- Remote argument type-validation coverage — **unverified**. Guard rate-limits but does not type-check.
- `BindToClose` save/lock release — **unverified**.
- Reward FX quality (`RarityFX`, `RebirthFX`, `EggClient`) — **unverified**, no capture.

---

## 5. Your first action (in order)

1. **Back up the binary place.** Save a local `.rbxl` copy outside the repo, read-only. Tag it `pre-refactor`. Do this before anything else.
2. **Create a separate test universe.** In it only, set `DATASTORE_NAME = "RideANoob_test"`. Production stays `RideANoob_v1`.
3. **Set up source control** per `TOOLCHAIN_PLAN.md` §2: `rokit init`, `default.project.json` (code containers only), Git + LFS for `assets/`, verify a clean round-trip.
4. **Run the core-loop regression** (`ACCEPTANCE_TESTS.md` B1) to confirm the baseline behaves before you change anything.
5. Then begin `TASK_QUEUE.md`.

Do not start visual work before steps 1–4 pass.

---

## 6. Hard constraints (repeat, because they matter)

- Do not replace SaveService, Guard, or ProcessReceipt.
- Do not change the `state.ext` schema without an additive, backward-compatible migration.
- Do not change the kinematic ride model to physics.
- Do not change gameplay tuning as a side effect of a visual change — separate commits.
- Do not change the coordinate contract without approved migration: `RAMP_TOP_Z`, zone `from`/`to`, `LANE_HALF`, `PROP_X_MAX`, `MARKER_X`, `KEEP_OUT_RECTS`, nest positions, `WALK` bounds, landing pad rect.
- Do not run automated multi-edits on config modules without reading first (prior `RideConfig` corruption is documented in `ZeroScript.Memory`).
- Do not touch production player data, production DataStore keys, or production receipts during testing.
- Do not run StyLua repo-wide in one commit; do not enable `--!strict` globally on day one.
- Do not invent placeholder monetization or badge IDs.

---

## 7. Decisions that require a human (escalate, do not guess)

1. **Art direction approval** — Storybook Low-Poly is recommended; confirm before building the kit.
2. **Monetization** — all IDs are 0. Enable (real products/passes + verify receipts) or document "off"?
3. **Badges** — all `badgeId` = 0. Enable or document "off"?
4. **Map migration** — retrofit within existing coordinates is the default. A true geometry migration needs explicit approval.
5. **Antislop timing** — the repo's `AGENTS.md` asks when antislop applies for visual/UI/copy work: during implementation or after? *Unanswered.*

---

## 8. Rollback

1. Every task is a reviewed commit off the `pre-refactor` tag.
2. Rollback = `git revert <sha>`; republish the tagged binary place if needed.
3. Asset rollback = revert the `EnvKit` manifest to prior IDs (old meshes stay uploaded).
4. Never hand-edit the live place to undo a change.
5. Save-schema changes must be additive and backward-compatible; if a task cannot roll back without a migration, redesign it.

---

## 9. The one-sentence summary

> Replace 1,034 primitive blocks with a ~50-mesh kit and real terrain, starting with one showcase biome (Sunny Meadow), and prove every zone against a 30 fps mobile gate — without touching the save system, the Guard layer, or the flight simulation.
