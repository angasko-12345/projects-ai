# IMPLEMENTATION_ROADMAP.md — Ride a Noob (REVISED: visual overhaul)

For Opus 5.5. The main objective is now **visual transformation**. Gameplay and persistence are preserved.

**Global rules**
- Test universe only; `DATASTORE_NAME = "RideANoob_test"`; never production data.
- No automated multi-edit on a config module without reading it first.
- Coordinate contract frozen until an approved migration: `RAMP_TOP_Z`, zone `from`/`to`, `LANE_HALF`, `PROP_X_MAX`, `MARKER_X`, `KEEP_OUT_RECTS`, nest positions, `WALK` bounds, landing pad rect.
- One task = one branch = one reviewed commit. Rollback = `git revert` + republish the tagged binary place.
- Do not change gameplay tuning as a side effect of a visual change.
- Every visual change is accepted only if it passes `VISUAL_QUALITY_STANDARD.md` §1 performance gates.

---

## P0 — Safe foundation (blocking; nothing visual starts before this)

### P0-1 — Freeze and isolate
Binary place backup outside repo; separate test universe; test DataStore key. **Acceptance:** backup opens; test key distinct; production key unchanged.

### P0-2 — Source control baseline
Rojo + Git over code containers; Git LFS configured for `assets/`. **Acceptance:** `rojo build` succeeds; mapped containers match the binary place; one script round-trips both ways; full core-loop playtest identical.

### P0-3 — Correct the stale Memory doc
`ServerStorage.ZeroScript.Memory` — replace "No DataStore persistence" with the real SaveService-backed architecture; cite script+line. **Acceptance:** no claim contradicts code.

### P0-4 — Remote argument validation
Enumerate every `Guard.event`/`Guard.func` call; confirm each handler sanitizes args before use (Guard rate-limits but does not type-check). Add missing sanitizers; `Guard.serverOnly` on server→client remotes. **Acceptance:** written remote→handler→sanitizer table; zero raw client args consumed.

### P0-5 — Guard id-0 API calls
Skip `p.id <= 0` before `UserOwnsGamePassAsync`/purchase prompts (`HangarServer` ≈1836–1839, `HangarClient:1420/1422`). **Acceptance:** zero "Invalid asset id" errors on join; API never called with 0.

### P0-6 — Receipt edge cases
Keep the correct idempotent logic; add explicit logging for unknown `ProductId`; verify grant→mark→return order survives a crash without double-grant. **Acceptance:** duplicate receipt grants once; crash-between does not double-grant.

### P0-7 — Save shutdown verification
Confirm `BindToClose` saves all sessions and releases locks; `PlayerRemoving` releases lock + `Guard.forget` (`RideGameServer:1698`) + clears `rt[player]`. **Acceptance:** scripted shutdown saves all; rejoin loads saved state, no stale lock.

### P0-8 — Economy authority audit
Trace every cash mutation to a server-side computation; confirm distance and rebirth cost are server-derived. **Acceptance:** no client-supplied number reaches `s.cash`.

---

## P1 — Art direction and map redesign (the main event)

### P1-1 — Lock the art direction
Approve **Direction A — Storybook Low-Poly** (`ART_DIRECTION.md`). Delete the duplicate `ColorCorrectionEffect`; keep one. Establish the accent-colour rule. **Acceptance:** one lighting grade active; art-direction doc signed off; no conflicting effects.

### P1-2 — Build the environment kit
Produce 40–60 kit meshes with 3 LODs each: structural kit (walls, roofs, windows, arches, railings, stairs, pillars), organic kit (trees ×3, bush, rock ×3, grass tuft, crystal), prop kit (crate, barrel, hay bale, lamp, sign, bench, planter). Shared atlas or vertex colour. **Acceptance:** kit manifest (`EnvKit`) lists every ID + LOD + triangle count; every mesh ≤ budget in `ENVIRONMENT_ASSET_PIPELINE.md` §5; all IDs resolve.
**Depends on:** P0-2. **This is the foundation for every zone.**

### P1-3 — Corridor terrain pass
Replace the flat grass slab with pre-baked heightmap terrain per zone; add the terrain skirt material update. **Acceptance:** terrain has real relief in all 5 zones; no flat slab visible; triangle count within budget; landing raycast still resolves.
**Depends on:** P1-2 (material/kit), P0-2.

### P1-4 — SHOWCASE BIOME: Sunny Meadow (quality benchmark)
Rebuild Meadow to full standard: rolling terrain, stream/wetland, windmill landmark on the east hill, stone bridge, farm structures from the kit, kit vegetation instanced, nest clearing + path, pollen VFX, warm lighting. **Acceptance:** every `VISUAL_QUALITY_STANDARD.md` §2 checklist item passes; §1 performance gates pass on mid-range mobile; gameplay regression passes. **This is the reference for all other zones.**

### P1-5 — Hub redesign
Reconstruct the plaza (terraced, kinetic centrepiece, colonnade), base street (hangar buildings from kit, lamps, string lights, end-plaza statue), shop district (market hall, lit egg plinths, upgrade tower), runway (start gantry, barriers, grandstands, far gate). **Acceptance:** `VISUAL_QUALITY_STANDARD.md` §4 hub bars all pass; no flat grey slab; runway signposted from spawn.
**Depends on:** P1-2.

### P1-6 → P1-9 — Biomes 2–5
Apply the Meadow standard to Beach (lighthouse, water, dunes), Clouds (spire, floating islands, no ground plane), Storm (mesas, arches, storm tower), Space (ringed planet, asteroids, no ground plane). Each: `VISUAL_QUALITY_STANDARD.md` §2 + §1 gates.
**Depends on:** P1-4 (proven standard), P1-2 (kit), P1-3 (terrain approach).

### P1-10 — Zone gates and transitions
Physical gate mesh at 1000/2000/3500/5000 m; accelerated atmosphere shift near the gate; 50–100 m material blend; landmark reveal on crossing. **Acceptance:** crossing produces a visible change within ~2 s; no hard seams; next landmark visible from the gate.
**Depends on:** P1-4..P1-9.

### P1-11 — Core gameplay presentation
Launch/land punctuation (FOV, shake, sound), speed sensation (camera lag/lead, wind audio, streaks), gameplay-object signalling (Neon accent for rings/pads/nests/portals), camera personality per state. **Acceptance:** launch and landing are audible and visible; rings/pads read at flight speed; no physics change.
**Depends on:** P0-2. Can run in parallel with P1-4.

---

## P2 — Performance, UI, audio, polish

### P2-1 — Profiling baseline (gate)
Capture MicroProfiler client+server (8 players), ScriptProfiler, memory, network, join time, draw calls, triangles, streaming settings. **Acceptance:** captures saved and dated; baseline table written. **No P2 optimization starts before this.**

### P2-2 — Draw-call and triangle optimization
Based on P2-1: merge static kit geometry per building, tune LOD distances, consolidate materials. **Acceptance:** draw calls ≤ 250 in flight; triangles ≤ 300k; FPS ≥ 30 mobile; before/after capture.

### P2-3 — Streaming tuning
Check `Workspace.StreamingEnabled`; configure radii for the 6,000 m corridor. **Acceptance:** join ≤ 12 s; memory stable during flight; no visible pop-in in the lane.

### P2-4 — Audio completion
Fill or remove the 7 empty IDs in `FXConfig:18` (`Alarm`, `AlarmStinger`, `Heartbeat`, `Steal`, `Delivered`, `Failed`, `Unlock`); verify every cue referenced in `Juice:656` resolves. **Acceptance:** zero empty asset IDs; every referenced cue plays or is intentionally silent with no errors.

### P2-5 — UI refinement
One visual language in `UIKit`; zone-accent linkage; contrast ≥ 4.5:1; no panel > 35% screen in flight. **Acceptance:** `VISUAL_QUALITY_STANDARD.md` §6 bars pass.

### P2-6 — VFX polish per zone
Restrained ambience per zone; cap emitters ≤ 12; no screen-filling effects. **Acceptance:** §5 VFX bars pass.

### P2-7 — Reward celebration language
Measure `RarityFX`/`RebirthFX`/`EggClient` quality first; if weak, unify burst style proportional to rarity. **Acceptance:** celebration scale matches reward tier; measured before/after.

### P2-8 — Environmental wayfinding
Replace text-only onboarding guidance with in-world cues (lit ramp, paving arrows, LAUNCH landmark). Keep UI as backup. **Acceptance:** a new player finds the launch without reading a prompt.

---

## P3 — Content, features, commercial, live ops

### P3-1 — Monetization activation decision
All IDs are 0. Decide: create real products/passes + verify receipt path, or document "off." **Acceptance:** either real IDs grant correctly once in test, or written decision records "off."

### P3-2 — Badge activation decision
All `badgeId = 0`. Decide: create real badges or document "off." **Acceptance:** same as P3-1.

### P3-3 — New content and features
Additional rides, biomes, events — only after P1 visual standard is met. **Acceptance:** each addition meets the zone standard.

### P3-4 — Live operations
Seasonal events, limited-time content, community features. **Acceptance:** defined per feature.

---

## Dependency graph

```
P0-1 ── P0-2 ──┬─ P0-3
              ├─ P0-4
              ├─ P0-5 ── P0-6
              ├─ P0-7
              ├─ P0-8
              ├─ P1-2 ──┬─ P1-3 ── P1-4 ──┬─ P1-6..P1-9 ── P1-10
              │         └─ P1-5            │
              └─ P1-11 ────────────────────┘
                        P2-1 ──┬─ P2-2
                               └─ P2-3
                        P2-4..P2-8 (parallel after P1)
                        P3-x (gated on P1/P2)
```

---

## Rollback policy
1. Every task lands as a reviewed commit off the baseline tag.
2. Rollback = `git revert <sha>` + republish the tagged binary place if needed.
3. Asset rollback = revert the `EnvKit` manifest to prior IDs; old meshes remain uploaded.
4. Never roll back by hand-editing the live place.
5. Save-schema changes require additive, backward-compatible migrations. If a task cannot roll back without a data migration, redesign it.
