# PROJECT_ARCHITECTURE.md — Ride a Noob (REVISED for visual overhaul)

**Source of truth:** Roblox Studio MCP, instance `ec147da1-da96-47cb-b475-0b309f1b880c`, place "Ride an NPC!" (`Place1`), placeId 136698735320803.
**Scale:** 43 scripts, 26,710 lines. **World:** 1,036 `BasePart`, **0 `MeshPart`**, flat terrain.

**Primary objective now:** visual overhaul — map design, biomes, terrain, architecture, models, materials, lighting, VFX, animation, environmental storytelling, UI presentation. Gameplay and persistence systems are preserved, not rewritten.

---

## 1. Service map (verified)

### ServerScriptService (16 scripts)
| Script | Lines | Role |
|---|---|---|
| `RideGameServer` | 2,139 | Authoritative gameplay: run simulation on Heartbeat, rewards, mount/steer/launch/land, state |
| `HangarServer` | 2,380 | Hangar plots, market, stealing, offline income, onboarding, receipts, monetization |
| `NestServer` | 1,111 | Wild-ride nests, guardians, carry/deposit |
| `WorldArt` | 1,563 | World decor, hub structures, district dressing |
| `QuestServer` | 892 | Daily/weekly quests |
| `RebirthServer` | 412 | Rebirths |
| `LeaderboardServer` | 365 | Leaderboards |
| `ZoneWorld` | 349 | Builds corridor scenery/objects from `ZoneConfig` |
| `EggWorld` | 335 | Egg display/placement |
| `LightingSetup` | 165 | Lighting/atmosphere configuration |
| `WeatherServer` | 137 | Weather schedule/mutation |
| `FallCatch` | 78 | Fall recovery |
| `PlazaLift` | 57 | Plaza structure |
| `SaveService` | 369 | Versioned persistence (module) |
| `RideAPI` | 149 | Server service registry (module) |
| `Guard` | 178 | Remote rate-limit/validation (module) |

### ReplicatedStorage (15 modules)
`RideConfig` (428), `HangarConfig` (681), `UIKit` (1,025), `RideBuilder` (910), `Juice` (670), `ZoneConfig` (468), `QuestConfig` (424), `RideRoster` (384), `NestConfig` (289), `RebirthRewards` (221), `Guard`? no — `FXConfig` (64), `ZoneEggs` (152), plus config modules.

### StarterPlayerScripts (15 local scripts)
`RideClient` (2,963 — largest), `HangarClient` (1,826), `OnboardingClient` (1,102), `QuestClient` (954), `RebirthFX` (583), `MapClient` (527), `RarityFX` (481), `NestClient` (379), `EggClient` (314), `WeatherClient` (399), `CoinFX` (113), `SprintClient` (122), `RebirthButton` (231), `TensionFX` (256).

### World containers
`Workspace.Plaza` (40 parts), `Track` (69), `FlightArea` (110), `Scenery` (694), `Clouds` (104), `MapFloor` (16), `Terrain` (1 child: `Clouds`), `SpawnLocation`, `Ground`.

---

## 2. Runtime architecture (preserved)

- **Ride simulation is server-authoritative and kinematic.** Rides are anchored, `CanCollide = false`; the server moves the model with `PivotTo` each Heartbeat; the player welds to the `DriveSeat`. Phases: ready → ground → ramp → air → landed.
- **Distance/rewards are server-computed.** Client sends intent (`Steer`, `StartRun`); server computes position, distance, cash.
- **State persistence contract:** `SaveService` owns versioned records; `RideGameServer` writes `state.ext`; `HangarServer` reads `state.ext.hangar` / `state.ext.prog`. Do not break this.
- **`RideAPI`** is the server service registry; `HangarServer`, `RebirthServer`, `QuestServer`, `WeatherServer`, `NestServer` register providers and events through it.
- **Remotes** are created at boot by `ensureRemote`; every remote is Guard-wrapped.

---

## 3. Art/visual architecture (NEW — the overhaul layer)

The visual layer is **data-driven**: `ZoneConfig` defines 5 zones (palettes, sky, prop recipes, objects) and `ZoneWorld` builds them deterministically from `Z.SEED = 5150` so server, client, and builder agree. That design is correct and should be preserved — only the *content* changes.

### New layers to add
```
ReplicatedStorage
├── EnvKit            (NEW) manifest module: mesh asset IDs, LODs, tri counts, materials
├── ZoneConfig        (existing) extend RECIPES to reference EnvKit meshes
└── ...existing modules

ServerScriptService
├── ZoneWorld         (existing) keep deterministic placement; swap primitive recipes for kit meshes
├── WorldArt          (existing) rebuild hub structures from kit
└── LightingSetup     (existing) one coherent grade; zone-lerped atmosphere
```

### Asset flow
```
Kit production (Studio Assistant / Blender) → upload (Open Cloud) → EnvKit manifest → ZoneConfig RECIPES → ZoneWorld deterministic build → budget audit → playtest
```

### Source control (REVISED)
Previous plan excluded all Workspace geometry. **Corrected:** exclude only *transient/generated* geometry. Version:
- **Text in Git:** kit manifests, placement recipes, terrain heightmap data, lighting configs, all code.
- **Binary in Git LFS:** curated `.rbxm` kit models, hero landmarks, `.blend`/`.fbx` sources.
- **Never in Git:** runtime-generated plots/nests/fill slabs/skirt, player content, the binary place (kept as rollback artifact).

---

## 4. Dependencies and coupling

| Module | Depends on | Risk |
|---|---|---|
| `HangarServer` | `RideAPI`, `RideConfig`, `HangarConfig`, `Guard`, `SaveService` (via `RideGameServer`) | High — wide coupling; change carefully |
| `RideGameServer` | `RideConfig`, `SaveService`, `Guard`, `RideAPI` | High — core loop |
| `ZoneWorld` | `ZoneConfig`, `NestConfig`, `RideConfig` | Medium — deterministic layout |
| `WorldArt` | `HangarConfig`, `ZoneConfig` | Medium — hub decor |
| `LightingSetup` | `ZoneConfig.sky`, `HangarConfig` | Low |
| Clients | `UIKit`, configs, remotes | Medium |

**Coupling note:** `HangarServer` requires "the patched RideGameServer" to save `state.ext` (stated in its header). This is the tightest contract in the project — preserve it.

---

## 5. Visual systems inventory (what exists vs. what is needed)

| System | Current state | Overhaul need |
|---|---|---|
| Terrain | 1 child (`Clouds`), flat slab | real heightmap relief per zone |
| Props | 694 primitive `Part`s in `Scenery` | kit meshes + instancing |
| Meshes | **0** | ≥ 40 kit meshes with LODs |
| Architecture | flat pads + primitive blocks | modular building kit |
| Landmarks | none | 1 hero per zone + hub |
| Lighting | Sky, SunRays, Atmosphere, Bloom, DoF, **2× ColorCorrection** | one grade; zone-lerped atmosphere |
| VFX | particle emitters per zone (weather) | restrained ambience per zone |
| UI | code-built `UIKit`, consistent-ish | one language; zone-accent linkage |
| Audio | `FXConfig` has 7 empty asset IDs | fill or remove |

---

## 6. What must not change

`RAMP_TOP_Z`, zone `from`/`to`, `LANE_HALF`, `PROP_X_MAX`, `MARKER_X`, `KEEP_OUT_RECTS`, nest positions, `WALK` corridor bounds, landing pad rect, `state.ext` schema, SaveService, Guard, ProcessReceipt, the kinematic ride model. The visual overhaul changes *appearance and content*, not these contracts.
