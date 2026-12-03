# ART_DIRECTION.md — Ride a Noob

**Objective:** a substantial jump in perceived production quality. Not "better colours" — a different *class* of environment.

---

## 0. Measured starting point (why this document exists)

Verified in Studio:

| Fact | Value |
|---|---|
| Total `BasePart` in `Workspace` | **1,036** |
| `MeshPart` | **0** |
| `WedgePart` | **0** |
| `UnionOperation` | **0** |
| `Scenery` folder | 694 primitive `Part`s |
| `Clouds` folder | 104 |
| `FlightArea` | 110 |
| `Track` | 69 |
| `Plaza` | 40 |
| `MapFloor` | 16 |
| `Terrain` children | **1** (`Clouds`) — no terrain relief |
| Lighting effects | Sky, SunRays, Atmosphere, Bloom, DepthOfField, **2× ColorCorrection** |

The visual ceiling is set by the pipeline, not the palette: **the world is 1,034 primitive blocks and zero meshes over a flat grass slab.** Every "tree" is a `Trunk` block plus `Leaves` blocks; "mountains" are named `Mountain17_3` but are still primitive `Part`s. The biome system (`ZoneConfig`) defines five beautiful palettes and prop recipes — and then renders them as blocks.

**Consequence:** no amount of lighting tuning fixes this. The work is to introduce a real asset layer *within* the existing mobile budget (`Z.MAX_PARTS = 900`, `Z.WALK.maxParts = 220`).

---

## 1. Three art directions

### Direction A — "Storybook Low-Poly" (recommended)

**Visual identity**
A cohesive, hand-crafted storybook world: chunky but *modelled* silhouettes, flat-shaded surfaces with strong rim light, generous negative space, and one bold landmark per zone. Reads as "designed," not "default Roblox." The vibe is a premium mobile sim — think a picture-book diorama you can fly through.

**Colour palette**
Derive directly from `ZoneConfig` (already authored — keep it, it is good):
- Meadow `{92,178,76}` ground / `{255,214,80}` accent / `{255,240,160}` glow
- Beach `{236,214,150}` / `{40,170,220}` / `{255,120,90}`
- Clouds `{246,248,255}` / `{255,170,220}` / `{255,255,255}`
- Storm `{70,74,96}` / `{120,110,160}` / `{255,236,90}`
- Space `{120,110,140}` / `{140,90,255}` / `{120,220,255}`
Rule: each zone owns one **accent hue** used only for gameplay-relevant objects (rings, pads, nests) so players learn "glow = interact."

**Materials**
Flat-shaded / low-roughness. `SmoothPlastic` and `Neon` for gameplay objects; `Grass`, `Sand`, `Slate`, `Basalt` only on ground fill (already in `Z.WALK.look`). Custom meshes use simple vertex-colour or 1–2 baked textures. Avoid photoreal PBR — it fights low-poly silhouettes and costs texture memory.

**Environment style**
Modelled props replace primitive recipes: stylised trees with 3–4 chunky canopy meshes, sculpted rocks, curved beach dunes. Terrain gets *gentle* relief (2–8 studs) via smooth heightmap, not cliffs. Each zone is a distinct "set" rather than a colour swap on the same blocks.

**Architecture**
Low-poly with exaggerated proportions: thick walls, oversized doors, tapered roofs. Hub buildings read at a glance from 200 studs. One landmark per zone (a windmill, a lighthouse, a cloud spire, a storm tower, a ringed planet fragment).

**Terrain treatment**
Smooth, low-amplitude heightmap. Meadow: rolling 2–4 stud undulation. Beach: dune ridges + a water edge. Clouds: no ground — floating platforms. Storm: broken plateaus. Space: asteroid platforms with no ground plane.

**NPC presentation**
Rides keep the existing kinematic model (do not touch physics), but silhouettes get more character: readable heads, distinct colour blocking, 1 accent detail per ride so they are identifiable at distance. No high-poly sculpts — mobile budget.

**Lighting direction**
Key light + strong rim. Reduce ambient flatness (`OutdoorAmbient` currently washes everything). Use one `ColorCorrection` (delete the duplicate), `Atmosphere` with zone-lerped density (already in `ZoneConfig.sky`), Bloom low threshold for glow objects only. Shadows on, but soft.

**VFX direction**
Restrained and purposeful: dust motes in Meadow, heat shimmer on Beach, cloud wisps in Clouds, rain streaks + lightning flashes in Storm, star parallax in Space. Particles capped per zone; no screen-filling effects.

**Advantages**
- Fits mobile budget: meshes replace *many* primitives 1:1 or better (one tree mesh = 2 blocks, so triangle count rises but draw calls drop).
- Preserves the authored `ZoneConfig` palettes and prop counts — the design intent survives.
- Distinctive without being expensive; low-poly is the cheapest way to look *intentional*.
- Consistent across all five zones, so the biome progression reads as one world.

**Drawbacks**
- Needs a real mesh pipeline (Blender or Studio mesh generation) — the biggest new capability.
- Low-poly done badly looks cheap; execution quality matters more than in realism.
- Custom meshes need LODs for mobile.

**Performance implications**
Draw calls drop sharply (fewer, merged meshes vs. hundreds of blocks). Triangle count rises but stays controllable with LOD. Texture memory stays low with flat colours / small atlases. This is the *performance-friendly* ambitious direction.

---

### Direction B — "Cinematic Realism"

**Visual identity**
Photoreal-adjacent: PBR materials, dense terrain, volumetric fog, filmic colour grade. Looks like a AAA screenshot at first glance.

**Colour palette**
Desaturated, naturalistic. Zone palettes shift to physically plausible values (real sand, real storm grey, real nebula). Accent glow becomes subtle emissive rather than neon.

**Materials**
Full PBR: roughness/metalness maps, normal maps, high-res textures. `MaterialService` variants.

**Environment style**
Dense foliage, rock strata, detailed architecture with trim and wear. Heavy prop count.

**Architecture**
Realistic proportions, architectural detail (mouldings, windows, roofs).

**Terrain treatment**
High-frequency heightmap, cliffs, caves, erosion. Slopes with rock/snow blends.

**NPC presentation**
Detailed ride models with texture maps, believable materials.

**Lighting direction**
Physically based: strong directional sun, bounce light, volumetrics, filmic tone mapping. DepthOfField used deliberately.

**VFX direction**
Volumetric fog, god rays, rain with splashes, dust with light scattering.

**Advantages**
Highest perceived fidelity; strong first impression; screenshots sell well.

**Drawbacks**
- **Directly fights the mobile target.** Texture memory and draw calls explode.
- Custom meshes need careful LOD or the game dies on low-end phones.
- Expensive to produce: every asset needs PBR maps.
- Risks looking generic — "realistic" is the default aesthetic of every AAA clone.
- The authored `ZoneConfig` palettes would be discarded, losing existing design work.

**Performance implications**
High. Texture memory and draw calls are the binding constraints. Only viable if the target shifts to desktop/console-first. **Not recommended for a mobile sim.**

---

### Direction C — "Retro Arcade Toybox"

**Visual identity**
Lean *into* the blocky aesthetic deliberately: a toybox/board-game world where primitives are the style, elevated by bold flat lighting, strong colour blocking, and playful scale. "Roblox, but art-directed."

**Colour palette**
High-saturation, limited per zone (3 colours + 1 glow). Meadow: mint/cream/yellow. Beach: coral/turquoise/sand. Clouds: white/pink/lilac. Storm: indigo/charcoal/electric yellow. Space: violet/black/cyan.

**Materials**
`SmoothPlastic` dominant; `Neon` for gameplay; almost no textures. Deliberate hard edges.

**Environment style**
Diorama-like islands and platforms. Props are oversized toy-like objects. Strong geometric composition.

**Architecture**
Blocky, bold, readable. Silhouettes are simple but confident.

**Terrain treatment**
Minimal or none — platforms and plates rather than terrain. Deliberate.

**NPC presentation**
Chunky toy-like rides with strong colour blocking.

**Lighting direction**
Bright, flat, high-key. Minimal shadows. Strong colour grade per zone.

**VFX direction**
Confetti, sparkles, simple particles. Playful.

**Advantages**
- **Cheapest to produce and cheapest to run.** Fits the existing part budget almost unchanged.
- Extremely cohesive and readable; strong identity.
- Low risk on mobile.

**Drawbacks**
- **Lowest perceived "production quality" ceiling.** It looks intentional but not premium.
- Does not satisfy "substantial improvement in perceived production quality" on its own — it optimises within the existing primitive constraint rather than breaking it.
- Risks reading as "still the same game with better colours" — exactly what the owner rejected.

**Performance implications**
Lowest. But it does not deliver the visual leap the owner asked for.

---

## 2. Recommendation: **Direction A — Storybook Low-Poly**

**Why A over B and C**
- B is the wrong target: a mobile sim cannot afford photoreal PBR, and "realistic" is the least distinctive choice.
- C is the right *technique* but the wrong *ambition*: it keeps the primitive ceiling and only restyles it. The owner explicitly rejected "merely changing colours."
- A is the only direction that **breaks the primitive ceiling while staying inside the mobile budget** — meshes replace blocks, draw calls fall, and the world reads as designed. It also preserves the authored `ZoneConfig` palettes and prop counts, so existing design work survives.

**The core thesis**
> The visual leap comes from replacing 1,034 primitive blocks with a curated, reusable mesh kit — not from more parts or more lighting.

**Non-negotiables for A**
1. Every zone gets a **signature landmark** visible from the flight lane.
2. Gameplay-relevant objects (rings, pads, nests, portals) keep a **single reserved accent colour** so they read at speed.
3. Ground uses real terrain relief or sculpted mesh plates — no flat slabs under scenery.
4. All props come from a **shared kit** with LODs; no one-off meshes per zone.
5. Lighting is one coherent scheme with zone-lerped atmosphere, not six unrelated looks.

---

## 3. References and what to learn from each

> These are knowledge-based references to well-known titles and public art-direction techniques, not freshly fetched pages. Verify current state in Studio before copying specifics.

**Roblox simulators with strong environment identity**
- **Adopt Me!** — learn *cohesive kit design*: every prop shares proportion and colour language. Learn the "one accent = interact" readability rule. Do not copy its subject matter.
- **Pet Simulator 99 / 1** — learn *zone pacing*: each area has a clear centrepiece and a distinct colour temperature. Learn how the reward object is always the brightest thing.
- **Blox Fruits** — learn *landmark silhouettes* and island composition at speed. Learn verticality (cliffs, layered islands) without high part counts.
- **Islands / Skyblock** — learn *floating-platform* composition and skybox work; directly relevant to the Clouds and Space zones.
- **Brookhaven** — learn *hub readability* (clear districts, signposted paths) rather than its realism. Useful for the plaza/hangar/shop layout.

**Techniques worth studying (not copying wholesale)**
- **Kit-bashing + modular architecture** — build 12–20 modular pieces (wall, roof, window, arch, railing) and compose buildings from them. Massive visual variety at low asset count. This is the single highest-leverage technique for this project.
- **Trim sheets / atlas texturing** — one texture sheet shared across many meshes. Keeps texture memory low, which matters on mobile.
- **Vertex-colour flat shading** — cheap, crisp, stylised; avoids texture cost entirely for organic props.
- **Silhouette-first prop design** — design props to read as black shapes; if the silhouette is unclear, the prop fails at flight speed.
- **Terrain heightmap with smoothing** — gentle relief via `Terrain:FillRegion` / smooth voxel edits rather than cliffs. Cheaper than it looks and removes the "flat slab" problem.
- **Zone-lerped atmosphere** — already implemented in `ZoneConfig.sky`; keep it and drive it from one source of truth.
- **LOD chains** — 3 LODs per kit mesh (near/mid/far). Mandatory for mobile.

**Explicitly avoid**
- Photoreal PBR texture packs (Direction B cost).
- Per-zone one-off meshes (kills reuse and draw calls).
- Screen-filling particle effects.
- Copying another game's exact palette or identity.

---

## 4. Art-direction acceptance bar

The direction is achieved when, in a screenshot taken from the flight lane at 300 studs:
1. Each of the five zones is identifiable **without a label**.
2. Each zone has one clear centrepiece the eye lands on first.
3. Gameplay objects are the brightest elements in frame.
4. No flat, untextured slab is visible as ground in any zone.
5. The five zones read as one world, not five unrelated maps.

Full measurable thresholds are in `VISUAL_QUALITY_STANDARD.md`.
