# TASK_QUEUE.md — executable task list

Ordered, bounded tasks. Do them in order unless a dependency says otherwise. Each has an acceptance criterion; do not mark done without it.

**Legend:** ☐ not started · ◐ in progress · ☑ done · ✗ blocked (note why)

---

## P0 — Safe foundation (blocking)

### ☐ P0-1 — Freeze and isolate
Back up the binary place (local `.rbxl`, read-only, tag `pre-refactor`). Create a separate test universe; set `DATASTORE_NAME = "RideANoob_test"` there only. Publish production as-is.
**Accept:** backup opens; test key distinct; production key unchanged.
**Rollback:** n/a.

### ☐ P0-2 — Source control baseline
`rokit init`; `default.project.json` mapping code containers only (`ServerScriptService`, `ReplicatedStorage`, `StarterPlayerScripts`); declare `Remotes`/`Rides`/`Sounds` as empty folders; Git + LFS for `assets/`. Commit baseline; tag `post-rojo`.
**Accept:** `rojo build` succeeds; mapped containers match the binary place exactly; one script round-trips both ways with no rename.
**Rollback:** discard working copy; place untouched.

### ☐ P0-3 — Fix stale Memory doc
Rewrite `ServerStorage.ZeroScript.Memory`: replace "No DataStore persistence" with the real SaveService-backed architecture; cite script+line; date-stamp.
**Accept:** no claim contradicts code.
**Rollback:** revert commit.

### ☐ P0-4 — Remote argument validation
Enumerate every `Guard.event`/`Guard.func` call and every remote in `Remotes`. Confirm each handler sanitizes args *before* use. Add missing sanitizers; add `Guard.serverOnly` to server→client remotes lacking it.
**Accept:** written remote→handler→sanitizer table; zero handlers consuming raw client args; all client→server remotes wrapped.
**Rollback:** revert; handlers isolated per remote.

### ☐ P0-5 — Guard id-0 API calls
Skip `p.id <= 0` before `UserOwnsGamePassAsync` / purchase prompts (`HangarServer` ≈1836–1839; `HangarClient:1420/1422`).
**Accept:** zero "Invalid asset id" errors on join; API never called with 0.
**Rollback:** revert.

### ☐ P0-6 — Receipt edge cases
Keep the correct idempotent logic. Add explicit logging for unknown `ProductId`; verify grant→mark→return order survives a crash without double-grant.
**Accept:** duplicate receipt grants once; crash-between does not double-grant; unknown product logs.
**Rollback:** revert.

### ☐ P0-7 — Save shutdown verification
Confirm `BindToClose` saves all sessions and releases locks; `PlayerRemoving` releases lock + `Guard.forget` (`RideGameServer:1698`) + clears `rt[player]`. Patch only genuine gaps.
**Accept:** scripted shutdown saves all; rejoin loads saved state, no stale lock.
**Rollback:** revert.

### ☐ P0-8 — Economy authority audit
Trace every cash mutation to a server-side computation; confirm distance and rebirth cost are server-derived. Document each path in a table.
**Accept:** no client-supplied number reaches `s.cash`.
**Rollback:** revert.

---

## P1 — Art direction and map redesign

### ☐ P1-1 — Lock art direction
Approve Direction A (Storybook Low-Poly). Delete the duplicate `ColorCorrectionEffect`; keep one. Establish the accent-colour rule (gameplay objects only).
**Accept:** one lighting grade active; no conflicting effects; direction signed off.
**Rollback:** revert.

### ☐ P1-2 — Build the environment kit
40–60 kit meshes, 3 LODs each: structural kit (walls, roofs, windows, arches, railings, stairs, pillars), organic kit (trees ×3, bush, rock ×3, grass tuft, crystal), prop kit (crate, barrel, hay bale, lamp, sign, bench, planter). Shared atlas or vertex colour. Write `EnvKit` manifest.
**Accept:** every ID resolves; LOD + triangle count recorded; each mesh within `ENVIRONMENT_ASSET_PIPELINE.md` §5 budget.
**Rollback:** revert manifest; meshes remain uploaded.

### ☐ P1-3 — Corridor terrain pass
Replace the flat grass slab with pre-baked heightmap terrain per zone; update terrain skirt material.
**Accept:** real relief in all 5 zones; no flat slab; landing raycast still resolves; triangle budget met.
**Rollback:** revert; terrain snapshot in `assets/terrain/`.

### ☐ P1-4 — SHOWCASE BIOME: Sunny Meadow ⭐
Rebuild Meadow to full standard: rolling terrain, stream/wetland, windmill on east hill, stone bridge, farm structures from kit, instanced vegetation, nest clearing + path, pollen VFX, warm lighting.
**Accept:** all `VISUAL_QUALITY_STANDARD.md` §2 items pass; §1 gates pass on mid-range mobile; gameplay regression B1 passes.
**Rollback:** revert zone build; prior terrain snapshot.
**This is the reference for every other zone.**

### ☐ P1-5 — Hub redesign
Terraced plaza + kinetic centrepiece + colonnade; base street hangar buildings + lamps + string lights + end-plaza statue; shop district market hall + lit egg plinths + upgrade tower; runway gantry + barriers + grandstands + far gate.
**Accept:** all §4 hub bars pass; no flat grey slab; runway signposted from spawn.
**Rollback:** revert.

### ☐ P1-6 — Biome 2: Breezy Beach
Coastline, water, dunes, lighthouse, shipwreck, boardwalk, palms. To Meadow standard.
**Accept:** §2 + §1 gates.
**Rollback:** revert zone build.

### ☐ P1-7 — Biome 3: Cloud Kingdom
No ground plane; floating islands, cloud spire, rainbow bridges. To Meadow standard.
**Accept:** §2 + §1 gates; no ground plane.
**Rollback:** revert zone build.

### ☐ P1-8 — Biome 4: Storm Sky
Mesas, rock arches, storm tower, rain + lightning. To Meadow standard.
**Accept:** §2 + §1 gates.
**Rollback:** revert zone build.

### ☐ P1-9 — Biome 5: Outer Space
No ground plane; asteroid platforms, ringed planet, space station, starfield. To Meadow standard.
**Accept:** §2 + §1 gates; no ground plane.
**Rollback:** revert zone build.

### ☐ P1-10 — Zone gates and transitions
Gate mesh at 1000/2000/3500/5000 m; accelerated atmosphere shift near gate; 50–100 m material blend; landmark reveal on crossing.
**Accept:** visible change within ~2 s; no hard seam; next landmark visible from gate.
**Rollback:** revert.

### ☐ P1-11 — Core gameplay presentation
Launch/land punctuation (FOV, shake, sound); speed sensation (camera lag/lead, wind audio, streaks); gameplay-object signalling (Neon accent); camera personality per state. No physics change.
**Accept:** launch and landing audible + visible; rings/pads read at flight speed; physics unchanged.
**Rollback:** revert.

---

## P2 — Performance, UI, audio, polish

### ☐ P2-1 — Profiling baseline ⭐ (gate)
MicroProfiler client+server (8 players), ScriptProfiler, memory, network, join time, draw calls, triangles, streaming settings. Save to `docs/profiling/`.
**Accept:** captures dated; baseline table written into `PERFORMANCE_AUDIT.md`. **No P2 optimisation before this.**

### ☐ P2-2 — Draw-call and triangle optimisation
Merge static kit geometry per building; tune LOD distances; consolidate materials.
**Accept:** ≤250 draw calls in flight; ≤300k triangles; ≥30 fps mobile; before/after capture.

### ☐ P2-3 — Streaming tuning
Check `Workspace.StreamingEnabled`; configure radii for the 6,000 m corridor.
**Accept:** join ≤12 s; memory stable; no pop-in in the lane.

### ☐ P2-4 — Audio completion
Fill or remove the 7 empty IDs in `FXConfig:18`; verify every cue in `Juice:656` resolves.
**Accept:** zero empty asset IDs; every referenced cue plays or is intentionally silent with no errors.

### ☐ P2-5 — UI refinement
One visual language in `UIKit`; zone-accent linkage; contrast ≥4.5:1; no panel >35% screen in flight.
**Accept:** §6 UI bars pass.

### ☐ P2-6 — VFX polish per zone
Restrained ambience; ≤12 emitters; no screen-filling effects.
**Accept:** §5 VFX bars pass.

### ☐ P2-7 — Reward celebration language
Measure `RarityFX`/`RebirthFX`/`EggClient` first; if weak, unify burst style proportional to rarity.
**Accept:** celebration scale matches reward tier; measured before/after.

### ☐ P2-8 — Environmental wayfinding
Replace text-only onboarding guidance with in-world cues (lit ramp, paving arrows, LAUNCH landmark). Keep UI as backup.
**Accept:** new player finds launch without reading a prompt.

---

## P3 — Content, commercial, live ops

### ☐ P3-1 — Monetization decision
All IDs are 0. Enable (real products/passes, verify receipts) or document "off."
**Accept:** either real IDs grant correctly once in test, or written decision records "off."

### ☐ P3-2 — Badge decision
All `badgeId` = 0. Enable or document "off."
**Accept:** same as P3-1.

### ☐ P3-3 — New content and features
Additional rides, biomes, events — only after P1 standard is met.
**Accept:** each addition meets the zone standard.

### ☐ P3-4 — Live operations
Seasonal events, limited-time content, community features.
**Accept:** defined per feature.

---

## Blocked / awaiting human decision

| Item | Blocked on |
|---|---|
| P1-2 kit production | Art direction approval (P1-1) |
| P1-6..P1-9 zones | P1-4 Meadow passing as benchmark |
| P3-1 monetization | Business decision |
| P3-2 badges | Business decision |
| Antislop timing | Repo `AGENTS.md` asks: during or after? |

---

## Status snapshot

- **P0:** 0/8 complete
- **P1:** 0/11 complete
- **P2:** 0/8 complete
- **P3:** 0/4 complete
- **Blocking gate:** P0-1 → P0-2 must pass before any visual work.
- **Quality benchmark:** P1-4 Meadow.
