# PERFORMANCE_AUDIT.md — Ride a Noob (REVISED: visual performance focus)

> **Measurement status: NONE TAKEN.** No MicroProfiler capture, no ScriptProfiler trace, no join-time sample, no memory snapshot. Every item below is `[SP]` (suspected) unless marked otherwise. The correct first action is to **take the captures**, not to optimize.

**Verified structural facts:**
- `Workspace` = 1,036 `BasePart`; `MeshPart: 0`; `WedgePart: 0`; `UnionOperation: 0`.
- `Scenery` = 694 primitive `Part`s; `Clouds` = 104; `FlightArea` = 110; `Track` = 69; `Plaza` = 40; `MapFloor` = 16.
- `ZoneConfig.MAX_PARTS = 900` (mobile budget for scenery + objects); `Z.WALK.maxParts = 220`.
- `Terrain` has 1 child.
- Server Heartbeat: `RideGameServer:984`, `FallCatch:43`.
- Client Heartbeat: `TensionFX:228`, `RarityFX:462`, `EggClient:254`, `RebirthFX:564`, `NestClient:347`.

**Key insight for the overhaul:** the current build is *already over its own part budget* (1,036 > 900). Visual ambition must therefore **reduce primitive count while adding mesh quality** — not add on top. This is a budget-shifting exercise, not a budget-expanding one.

---

## 1. The visual performance model that matters

For a visually ambitious mobile sim, the binding constraints are:

| Constraint | Why it binds | Current state |
|---|---|---|
| **Draw calls** | each unique material/mesh combo = a draw call | 1,034 Parts, few materials → moderate draw calls, but rising with detail |
| **Triangles on screen** | GPU vertex/fragment load | primitives are cheap; meshes can spike this |
| **Texture memory** | mobile VRAM limit | currently near-zero (no textures); will rise with meshes |
| **Lighting cost** | shadows + post-processing per pixel | Sky/Atmosphere/Bloom/DoF + **2× ColorCorrection** |
| **Part count / physics** | anchored static parts are cheap; moving parts are not | 1,036 static-ish parts |
| **Streaming** | whether distant geometry is loaded | **unverified — check `Workspace.StreamingEnabled`** |

**The overhaul's job:** spend the part budget better. Replace 694 primitive `Scenery` parts with ~40–60 kit meshes (instanced) that produce *fewer* draw calls and *better* silhouettes. Add terrain relief (cheap, static). Then add lighting/VFX within the remaining headroom.

---

## 2. Suspected bottlenecks (all `[SP]` — measure before acting)

### 2.1 Draw calls from primitive props [SP]
694 `Part`s in `Scenery`, each potentially its own draw call depending on material. Replacing with merged kit meshes should *reduce* draw calls. **Evidence needed:** `Stats` / MicroProfiler draw-call count in flight view. **Expected improvement:** significant drop. **Tradeoff:** up-front kit production. **Regression risk:** silhouette quality if kit is poor. **Verify:** draw calls ≤ 250 in flight view.

### 2.2 Duplicate ColorCorrection full-screen pass [CD — confirmed]
Two `ColorCorrectionEffect` instances each cost a full-screen pass. Removing one is a guaranteed win with no visual loss (they conflict anyway). **Verify:** one effect active; FPS unchanged or better.

### 2.3 Terrain absent means flat-shaded slabs [SP]
A flat slab under scenery reads cheap and offers no depth cue. Adding heightmap terrain *increases* triangle count but improves perceived quality and enables occlusion. **Evidence needed:** triangle/draw-call delta after terrain. **Tradeoff:** more triangles. **Verify:** FPS still ≥ 30 mobile.

### 2.4 Heartbeat connection cost [SP]
2 server + 5 client Heartbeat connections. Each could be doing per-frame work. **Evidence needed:** ScriptProfiler per-connection cost. **Expected improvement:** unknown until measured. **Verify:** no connection exceeds its budget; idle FX costs ~0.

### 2.5 Startup `GetDescendants` polish passes [SP — likely NOT a per-frame issue]
`RideGameServer:1927/1933/2055/2059`, `HangarServer:476/498/533/824/1460`, `WorldArt:1515`, `PlazaLift:44` run at build time. **They are not per-frame bottlenecks.** Only optimize if measured startup exceeds ~2 s. Do not micro-optimize speculatively.

### 2.6 Texture memory after mesh introduction [SP — future risk]
Currently zero textures. Adding kit meshes with per-mesh textures could blow mobile VRAM. **Mitigation:** shared atlas + vertex colour (`ENVIRONMENT_ASSET_PIPELINE.md` §5). **Verify:** texture memory ≤ 40 MB.

### 2.7 Streaming configuration [SP — unverified]
Whether `StreamingEnabled` is on and how the 6,000 m corridor streams is unknown. A long corridor with dense props needs streaming or mobile will choke. **Evidence needed:** check `Workspace.StreamingEnabled`, `StreamingMinRadius`, `StreamingTargetRadius`; measure join time and memory. **Verify:** join ≤ 12 s; memory stable during flight.

### 2.8 LOD absence [SP — future risk]
0 meshes means no LODs. Naively added meshes will render full detail at distance. **Mitigation:** mandatory LOD chains. **Verify:** far props use LOD2; triangle count in flight ≤ 300k.

### 2.9 Particle/atmosphere cost [SP]
Weather system (`WeatherServer`, 137 lines) plus per-zone ambience. Particles are cheap per-emitter but stack. **Verify:** ≤ 12 emitters active; no screen-filling effects.

---

## 3. Measurement plan (do this first — gate for all optimization)

In the **test universe**, capture:
1. MicroProfiler client + server during a full run with 8 players.
2. ScriptProfiler per-script, focusing on the 2 server + 5 client Heartbeat connections.
3. Memory snapshot at spawn, mid-flight, and after landing.
4. Network receive/send at idle and in flight.
5. Join time to playable.
6. `Stats` draw calls and triangle count in flight view.
7. `Workspace.StreamingEnabled` and streaming radii.
8. Instance count by container (already known for parts; get mesh/texture counts).

Save captures to `docs/profiling/` and write a baseline table into this document. **No optimization proposal is accepted without a before/after capture.**

---

## 4. Optimization candidates (only after measurement)

| Candidate | Suspected gain | Cost | Risk |
|---|---|---|---|
| Remove duplicate ColorCorrection | certain small | trivial | none |
| Replace 694 primitive props with kit meshes | large draw-call drop | high production | silhouette regression |
| Add terrain relief | quality + occlusion | medium | triangle rise |
| LOD chains on kit meshes | large triangle drop at distance | medium | pop-in |
| Shared texture atlas | texture memory control | medium | UV work |
| Streaming tuning | join/memory | low | pop-in |
| Heartbeat consolidation | CPU | low | behaviour change |
| Batch startup polish passes | startup time | low | only if measured slow |

---

## 5. Performance acceptance bars (visual overhaul)

| Bar | Threshold | Method |
|---|---|---|
| Client FPS mid-range mobile, flight | ≥ 30 sustained | device simulator |
| Server frame time, 8 players | ≤ 16 ms avg | ScriptProfiler |
| Draw calls in flight view | ≤ 250 | MicroProfiler |
| On-screen triangles | ≤ 300k | MicroProfiler |
| Texture memory | ≤ 40 MB | memory snapshot |
| Join time to playable | ≤ 12 s | timed join |
| Particle emitters active | ≤ 12 | instance count |
| Primitive `Part` in `Scenery` | ≤ 150 | instance count |

**Rule:** visual quality may not be bought with frame rate. A zone that looks great but drops below 30 fps on mobile is rejected.

---

## 6. Explicitly not optimized (no evidence)

- `GetDescendants` startup loops — build-time, not per-frame.
- Instance counts alone — count is not cost; measure draw calls.
- Anything without a capture — speculation is not a finding.
