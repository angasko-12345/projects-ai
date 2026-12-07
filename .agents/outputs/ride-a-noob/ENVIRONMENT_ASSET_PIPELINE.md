# ENVIRONMENT_ASSET_PIPELINE.md — Ride a Noob

**Problem:** the game has **0 MeshParts** and 1,034 primitive `Part`s. Every prop is blocks. A visual overhaul requires a real asset pipeline — but it must stay inside the mobile budget and must not become "buy 400 Creator Store models."

---

## 1. Asset taxonomy (what we actually need)

| Class | Examples | Reuse | Route |
|---|---|---|---|
| **Terrain** | meadow hills, dunes, mesas, water | per-zone | native Terrain + heightmap |
| **Kit pieces** | walls, roofs, windows, arches, railings, stairs | very high | custom mesh kit |
| **Landmark** | windmill, lighthouse, cloud spire, storm tower, ringed planet | one per zone | custom mesh (hero asset) |
| **Vegetation** | trees ×3, bushes, palms, dead trees, crystals | very high | custom mesh + instancing |
| **Props** | rocks, hay bales, driftwood, crates, barrels | high | custom mesh kit |
| **Buildings** | barn, huts, market hall, station modules | medium | kit composition |
| **Gameplay objects** | rings, pads, nests, portals, eggs | very high | keep procedural or simple mesh |
| **VFX** | pollen, spray, rain, lightning, stars | per-zone | ParticleEmitters |
| **Sky/atmosphere** | skybox, fog, colour grade | 5 variants | `ZoneConfig.sky` + Sky assets |

**Rule:** gameplay objects keep their existing procedural recipes (`ZoneConfig.RECIPES`, `RING_SEGMENTS`) — they are gameplay-critical and already tuned. Only *environment* props move to meshes.

---

## 2. Five production routes (choose per asset class)

### Route 1 — Studio Assistant mesh generation (recommended primary)
**Capability:** `generate_mesh` and `generate_procedural_model` exist in the Studio Assistant toolset. A text prompt produces a textured mesh; `segmentation` splits it into named parts; `generate_material` creates material variants; `generate_texture` re-skins an existing mesh.

**Best for:** landmarks, hero props, vegetation variants, kit pieces where a prompt describes the form well.
**Cost:** generation time (seconds to minutes), upload as an asset.
**Risk:** AI mesh topology is uncontrolled — always inspect triangle count and UV quality; may need decimation for mobile.
**Verdict:** **Adopt.** It removes the Blender skill barrier and is the fastest path to real meshes. Treat generated output as a *starting point*, then decimate and LOD.

### Route 2 — Studio Assistant procedural modeling
**Capability:** `generate_procedural_model` builds parametric models from primitives with editable attributes (size, colour, proportions).

**Best for:** kit pieces that need to be tweakable (e.g., "hangar building with adjustable height"), repeated structures, gameplay-adjacent geometry.
**Cost:** cheap; stays in Studio; no upload.
**Risk:** still primitive-based underneath — better than raw Parts because it is a *composed* model with attributes, but not a true mesh.
**Verdict:** **Adopt for kit pieces and buildings.** Use it to replace the current "694 primitive Parts" with ~15 parametric building kits.

### Route 3 — Blender (selective)
**Best for:** the few assets that must be *exactly* right — the ringed planet, the cloud spire, hero vegetation with specific silhouettes. Anything needing precise topology or custom UVs.
**Cost:** high skill + time; import via FBX/glTF.
**Verdict:** **Study/selective.** Use only for 3–5 hero assets. Do not make it the default route.

### Route 4 — Creator Store assets
**Best for:** filling gaps fast (rocks, foliage packs, terrain textures).
**Cost:** money + licensing; style consistency risk.
**Risk:** style mismatch is the #1 killer of "cohesive world." A store rock next to a custom tree reads as two different games.
**Verdict:** **Avoid as the primary route.** Allow only for *background* elements that are heavily fogged/distant. Never for hero assets.

### Route 5 — Runtime terrain generation
**Capability:** `maddoxbouldin/roblox-runtime-terrain` — chunk streaming, Parallel Luau Actors, fractal noise, caves, vegetation.

**Best for:** the *ground* beneath the corridor, if we want real relief without pre-baking 6000 m of terrain by hand.
**Risk:** it generates terrain *around players* dynamically; this game has a fixed, deterministic corridor with zone bands. Adopting it wholesale would fight `ZoneConfig`'s deterministic layout.
**Verdict:** **Selectively reuse the ideas, not the code.** Borrow: chunk streaming, Parallel Luau for terrain computation, deterministic seed. Do not import the whole system. Prefer pre-baked heightmap terrain for the corridor (cheaper, deterministic, matches `ZoneConfig`).

---

## 3. Decision matrix

| Need | Route | Why |
|---|---|---|
| Corridor ground relief | Native Terrain + pre-baked heightmap | deterministic, matches `ZoneConfig`, cheap |
| Kit pieces (walls/roofs/arches) | **Route 2** (procedural model) | tweakable, no upload, replaces 694 Parts |
| Vegetation | **Route 1** (mesh gen) + instancing | silhouette quality at low cost |
| Hero landmarks | **Route 1** or **Route 3** | must read at distance |
| Background scenery | Route 4 (store) + fog | hidden by distance |
| Gameplay objects | keep `ZoneConfig.RECIPES` | already tuned; do not break gameplay |
| Water | native Terrain water or mesh plane | cheap, reflective |
| Sky/atmosphere | `ZoneConfig.sky` + Sky assets | already authored |

---

## 4. The kit strategy (highest leverage)

**Do not build 5 unique biomes as 5 unique asset sets.** Build **one modular kit** and compose per-biome variants:

- **Structural kit:** 12–20 pieces — wall segments (2 lengths), corner, roof (flat/pitched/tapered), window, door, arch, railing, stair, platform, pillar.
- **Organic kit:** tree ×3 silhouettes (round, tall, dead), bush, rock ×3 sizes, grass tuft, crystal.
- **Prop kit:** crate, barrel, hay bale, lamp, sign, bench, planter.
- **Landmark kit:** 5 hero assets (one per biome).

Each kit piece: **1 mesh, 3 LODs, 1 shared material/atlas.** Total kit ≈ 40–60 meshes. Compose hundreds of visual objects from that kit via procedural placement (already how `Z.scenery` works — keep the deterministic placement, swap the recipe for a kit mesh reference).

**Why this matters:** the current `Scenery` folder is 694 primitive Parts. A kit of 50 meshes with instancing replaces those with far fewer draw calls and much better silhouettes.

---

## 5. Mesh and texture budget (mobile-first)

Derived from the existing caps (`Z.MAX_PARTS = 900`, `Z.WALK.maxParts = 220`) and Roblox mobile guidance:

| Budget item | Target | Hard ceiling |
|---|---|---|
| Draw calls (whole scene, flight view) | < 250 | 400 |
| Triangles on screen (mid-range mobile) | < 300k | 500k |
| Triangles per kit mesh (LOD0) | 300–1,500 | 3,000 |
| Triangles per hero landmark (LOD0) | 2,000–8,000 | 12,000 |
| Texture memory | < 40 MB | 64 MB |
| Texture resolution | 512² typical, 1024² hero | 2048² |
| Unique materials | < 25 | 40 |
| Particle emitters active | < 12 | 20 |

**Rules**
1. **LOD chains mandatory** for anything > 500 tris: LOD0 (near), LOD1 (~50%), LOD2 (~15%). Use `MeshPart` LOD properties or separate models swapped by distance.
2. **Atlas textures.** One 1024² atlas shared by all kit pieces beats 50 separate 512² textures on memory.
3. **Vertex colour over textures** for organic props (trees, rocks). Zero texture memory, crisp flat shading.
4. **No per-zone one-off meshes.** If a mesh only appears in one zone and is not a landmark, it belongs in the kit.
5. **Merge static geometry.** Combine adjacent kit pieces into one mesh per building where they never move. Cuts draw calls.
6. **Instance vegetation, don't duplicate.** Use the same mesh + `PivotTo`/clone; avoid unique textures per tree.

---

## 6. Pipeline stages

```
Concept → Route selection → Asset production → Decimation/LOD → Material/atlas → Upload → Kit library → Deterministic placement → Budget audit → Playtest
```

1. **Concept** — silhouette sketch or prompt. Design for reading at 300 studs.
2. **Route selection** — from the matrix above. Default to Route 1/2.
3. **Asset production** — generate in Studio Assistant or Blender.
4. **Decimation/LOD** — reduce to budget; build 3 LODs. Inspect triangle count in Studio.
5. **Material/atlas** — assign to the shared atlas or vertex colour. No unique PBR maps.
6. **Upload** — mesh upload via Open Cloud (`open_cloud_invoke`, asset type Mesh) or Studio Assistant upload. Record the asset ID.
7. **Kit library** — store all kit meshes in a versioned folder (`ReplicatedStorage.EnvKit`), with a manifest module listing IDs, LODs, triangle counts.
8. **Deterministic placement** — extend `Z.RECIPES` to reference kit meshes instead of primitive part recipes. Keep the seed and placement math; only change what gets placed.
9. **Budget audit** — count draw calls/tris in a capture; compare to §5.
10. **Playtest** — verify on mobile device simulator; verify gameplay unaffected.

---

## 7. Asset versioning (the source-control change)

The previous plan excluded all Workspace geometry from Git. That was correct for *transient/generated* geometry, but wrong for *curated* map assets. Revised architecture:

**Version-controlled in Git (text):**
- Kit manifest modules (`EnvKit.luau`) listing mesh asset IDs, LODs, triangle counts, material assignments.
- Placement recipes (`ZoneConfig.RECIPES` extensions) — deterministic layout data.
- Terrain heightmap data (exported as JSON/grid, not binary terrain).
- Lighting/atmosphere configs.

**Version-controlled as binary model files (Git LFS):**
- Curated `.rbxm`/`.rbxmx` kit models and hero landmarks.
- Source `.blend` files (if Blender is used) — or at least the exported `.fbx`/`.glb`.

**Never version-controlled:**
- Runtime-generated instances (plots, nests, zone fill slabs, billboards, terrain skirt).
- Player-owned content.
- The binary place itself (kept as the rollback artifact outside Git).

**Rule:** a mesh's *asset ID* is the version anchor. The manifest records ID + triangle count + LOD mapping. Re-uploading a mesh creates a new ID; the manifest diff is the review artifact. This gives real asset versioning without attempting a full Workspace round-trip.

---

## 8. Repository assessment (the three named repos)

### `Gzeu/roblox-procedural-worlds`
**What it is:** a Python offline world generator. JSON config → `.rbxlx`. Rivers (hydraulic erosion), dungeons, underground layers (bedrock/stone/dirt/surface), semi-random towers and ruins, biome blending, async chunk loading (`task.defer`), Rojo export.
**Verdict: STUDY / SELECTIVE REUSE.**
- **Worth learning:** the *offline pre-bake* model — generate terrain/heightmap and base geometry outside Studio, then import. This is exactly right for building 6,000 m of corridor ground without hand-editing terrain. The `--format rojo` export shows how to bring generated geometry into a Rojo workflow.
- **Do not adopt wholesale:** it targets free-roam worlds (dungeons, underground layers, mobs) that this game does not need. Importing its runtime chunk handler would duplicate `ZoneWorld`.
- **Migration risk:** it writes `.rbxlx`, not into an existing place; you would import models, not merge. Medium risk, manageable.
- **Use:** steal the *heightmap pre-bake* idea and the biome-blending approach. Ignore dungeons/mobs.

### `maddoxbouldin/roblox-runtime-terrain`
**What it is:** runtime terrain generation with chunk streaming, Parallel Luau Actor workers, fractal noise heightmaps, caves, springs, deterministic vegetation, ore/chest generation.
**Verdict: STUDY — borrow concepts only.**
- **Worth learning:** chunk streaming + Parallel Luau for terrain. If the corridor's terrain becomes heavy, streaming by distance is the correct optimization. Deterministic vegetation from a shared server seed is exactly the pattern `ZoneConfig` already uses (same seed → same layout on server/client/ZoneWorld) — this repo validates that approach.
- **Do not adopt:** caves, ore, chests are irrelevant. And its "generate around players" model conflicts with this game's fixed corridor. Importing it would fight `ZoneConfig`.
- **Migration risk:** high if imported wholesale (competing terrain ownership). Low if only concepts are borrowed.
- **Use:** borrow streaming + Parallel Luau patterns for heavy terrain; keep `ZoneConfig` as the single source of truth.

### `Roblox/creator-docs`
**What it is:** the official open-source Creator documentation (891 stars, actively pushed Nov 2026). Authoritative for engine APIs.
**Verdict: ADOPT as reference (not as code).**
- Use it for authoritative answers on `Terrain` APIs, `StreamingEnabled`, `MeshPart` LOD, lighting/post-processing, and performance budgets. It is the correct source of truth over blog posts or forum answers.
- No migration risk — it is documentation.

**Do not adopt:** neither procedural repo as a dependency. Neither solves this game's actual problem (primitive props + flat ground + no meshes). They solve *terrain generation*, which is only one of the four gaps. The kit strategy (§4) is the higher-leverage move.
