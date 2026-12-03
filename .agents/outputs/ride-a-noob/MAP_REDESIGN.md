# MAP_REDESIGN.md — Ride a Noob

**Premise:** the owner is right — the maps and visual presentation are the biggest weakness. This document plans a substantial reconstruction, bounded by the existing gameplay coordinate system unless a migration is explicitly approved.

---

## 0. Verified current layout (do not guess — these are measured)

**Coordinate system**
- Hub plaza at origin `(0,0,0)`. Spawn on the plaza.
- Flight starts at ramp top `z = RideConfig.RAMP_TOP_Z = 1150`, flies `+Z`. Distance (m) = `z - 1150`. `MAX_DISTANCE = 6000`.
- Runway centre line `x = 0`. Steering moves `±x`. Landing x clamped to `±400`.
- Flight lane keep-out: `|x| < LANE_HALF (80)` has no ground props. Props sit `80 < |x| < PROP_X_MAX (420)`.
- Distance markers: posts at `x = -165`, every 250 m.
- Landing pad keep-out: 420×420 rect at `z = 2666` (≈1516 m — inside the Clouds zone).
- Walk corridor: `x −450..450`, fill cells 300×400, thickness 6, `beyond = 150`.
- Map slab: flat grass `x −1100..1100`, `z −348..7300`.
- Nest clusters: one per zone, clearing diameter 110; path lane→nests→portal, width 12.

**Hub districts** (from `HangarConfig`)
- Plaza `(0,0,0)`, radius ~91.
- Base street west: gate `x=−140`, paving to `x=−498`, end plaza at `x=−524` r=26. 8 plots, 2 rows facing the street, `PLOT_ORIGIN(−190,0,50)`, spacing 84.
- Shop district east: `SHOP_POINT(92,0,0)`, gate `x=138`, shop square `cx=226, cz=0, sx=120, sz=88`, egg row `x=190, z=−54`, upgrade spot `x=312`.
- Launch north: walkways at `x=±52`, width 12, to `z=300`; viewing decks `x 46..76` and mirrored, `z 300..344`; arch `z=140`.
- Terrain skirt fills south (`−1700..1700 × −1100..−348`), west (`−1700..−1100 × −348..1600`), east (`1100..1700 × −348..1600`).
- Hub border: hills/treeline ring `minX −620, maxX 500, minZ −330, maxZ 440`, gap `|x| < 150` north (open for the runway).

**Zones** (`ZoneConfig.ZONES`)

| # | id | display | from→to (m) | props | objects |
|---|---|---|---|---|---|
| 1 | Meadow | SUNNY MEADOW | 0→1000 | tree 34, bush 22, flowers 18, rock 8 | rings 5, pads 3, obstacles 3 (bird) |
| 2 | Beach | BREEZY BEACH | 1000→2000 | palm 30, umbrella 16, sandcastle 10, rock 6 | rings 6, pads 3, obstacles 4 |
| 3 | Clouds | CLOUD KINGDOM | 2000→3500 | cloud 30, cloudpillar 8, rainbow 4 | rings 7, pads 3, obstacles 5 (balloon) |
| 4 | Storm | STORM SKY | 3500→5000 | stormcloud 26, lightning 10 | rings 6, pads 3, obstacles 4 (thundercloud) |
| 5 | Space | OUTER SPACE | 5000→6000 | asteroid 18, planet 3, star 30 | rings 5, pads 2, obstacles 4 (asteroid) |

**Hard caps:** `Z.MAX_PARTS = 900` (scenery + objects), `Z.WALK.maxParts = 220`. Current `Workspace` is already **1,036 BaseParts** with **0 meshes** — the budget is being spent entirely on primitives.

---

## 1. Weaknesses identified (evidence-based)

| Weakness | Evidence | Impact |
|---|---|---|
| **Flat world** | `Terrain` has 1 child (`Clouds`); slab described as "flat grass slab" in `HangarConfig:94` | No depth, no horizon interest, no reason to look around |
| **Primitive props** | `Scenery` = 694 primitive `Part`s; `Mountain17_3`/`Leaves`/`Trunk` are all `Part` | Everything looks like default Roblox blocks |
| **No meshes at all** | `MeshPart: 0`, `UnionOperation: 0` | Detail ceiling is ~3 blocks per tree |
| **Thin silhouettes** | Trees = Trunk + Leaves blocks; "mountains" are single blocks | No memorable skyline |
| **Colour-swap biomes** | Same primitive recipes recoloured per zone | Zones don't feel distinct, only tinted |
| **Empty plaza** | Screenshot: flat grey slab, 3 podiums, thin rails into void | First impression is "unfinished" |
| **Weak transitions** | Zones are distance bands on one flat corridor | No gate, no threshold, no reveal |
| **Unused vertical space** | `LAUNCH_WALK_X`, decks exist but sky is empty | Flight feels like a flat tunnel |
| **Duplicate lighting effect** | 2× `ColorCorrectionEffect` in Lighting | Conflicting grades, wasted cost |
| **No landmark** | Nothing visible from the lane as a destination | Players have no spatial anchor |

---

## 2. Reconstruction strategy

**Two-tier approach:**

**Tier 1 — Retrofit (no coordinate migration).** Rebuild *content within* the existing coordinates: replace primitive scenery with kit meshes, add terrain relief where the slab allows, rebuild the hub's visual shell, add landmarks inside the lane keep-out margins. Gameplay coordinates, ramp z, zone bands, nest positions all stay. **This is 90% of the visual gain and is safe.**

**Tier 2 — Intentional migration (requires approval).** Only if a biome needs fundamentally different geometry (e.g., Space cannot be a flat slab). Even then, keep the *gameplay* coordinate contract (`RAMP_TOP_Z`, zone `from`/`to`, nest positions) and change only the visual shell beneath/around it. A migration changes appearance, not the distance math.

**Rule:** the flight sim, zone detection, nest placement, and landing math must keep working unchanged. If a redesign breaks `ZoneConfig.zoneAt(distance)`, it is wrong.

---

## 3. Hub redesign (first impression — highest priority)

The hub is what every new player sees in the first 5 seconds. Currently a flat grey slab. Plan:

**Plaza (0,0,0)**
- Replace the flat slab with a **terraced plaza**: 2–3 stepped levels, warm stone material, inset patterns.
- Centre: a **kinetic centrepiece** — a rotating ring/turbine that doubles as the "launch" visual anchor. It must not block the runway sightline.
- Perimeter: colonnade or stylised arch ring, not a flat rim part. Gives vertical silhouette.
- Ground pattern: radial paving that visually points at the runway (wayfinding).

**Base street west (−140 → −498)**
- 8 hangar plots become **individual hangar buildings** from the kit (not flat pads). Each with a distinct roof colour from `PLOT_FLOOR_COLORS`.
- Street gets lamps, planters, and a canopy of string lights — vertical interest and warm contrast to the plaza.
- End plaza (`x=−524`) gets a **statue/trophy landmark** — the "prestige" anchor visible from the plaza.

**Shop district east (92 → 226+)**
- Shop square gets a **market hall** structure with stalls, awnings, and signage.
- Egg row (`x=190, z=−54`) gets a **display arcade**: each egg on a lit plinth under a canopy. Eggs should be the brightest objects in the district.
- Upgrade kiosk (`x=312`) gets a distinct tower/sign so it reads from the plaza.

**Launch north (runway, z→2600)**
- Runway gets **start gantry**, side barriers with sponsor-style boards (in-world branding), and distance markers that escalate in size.
- Viewing decks become **grandstands** with tiered seating and crowd silhouettes.
- Add a **far gate/arch** over the runway at ~z=600 as a "commitment point" — the visual threshold into the flight.

---

## 4. Biome plans

Each biome must have: distinct terrain, one centrepiece, a landmark visible from the lane, a distinct prop kit subset, and a lighting/atmosphere shift driven from `ZoneConfig.sky`.

### 4.1 SUNNY MEADOW (0–1000 m) — **showcase biome**
- **Layout:** rolling meadow with a shallow valley the lane flies through; a hill to the east (+x) rises 30–40 studs for silhouette.
- **Terrain:** smooth heightmap, 2–4 stud undulation; a stream/wetland strip crossing under the lane at ~400 m.
- **Centrepiece:** a **giant windmill** on the east hill, blades slowly turning — visible from the ramp.
- **Landmarks:** windmill (primary), a stone bridge over the stream (secondary), scattered hay-bale clusters.
- **Buildings:** 2–3 small farm structures (barn, silo) from the kit, placed off-lane at |x| > 120.
- **Paths:** a dirt path from the landing clearing to the nest cluster (already in `Z.WALK`).
- **Background:** distant treeline ring + the hub's border hills behind.
- **Vegetation:** kit trees (3 variants), bushes, flower patches as *instanced meshes*, not blocks.
- **Effects:** pollen/dust motes, gentle wind sway (if cheap), birds crossing the lane.
- **Lighting:** warm high sun, soft haze, low saturation shift (already `tint {255,250,240}`).
- **Signature:** the windmill silhouette + the stream glint.

### 4.2 BREEZY BEACH (1000–2000 m)
- **Layout:** coastline running diagonally; the lane flies over water then sand. Water plane at the west edge (−x), beach dunes east.
- **Terrain:** dune ridges (3–6 studs), a shallow lagoon, a rock jetty.
- **Centrepiece:** a **lighthouse** on a rock outcrop — strong vertical landmark, classic silhouette.
- **Landmarks:** lighthouse, a shipwreck hull half-buried in sand, palm clusters.
- **Buildings:** beach huts and a boardwalk from the kit.
- **Paths:** boardwalk planks from landing to nests.
- **Background:** ocean to the horizon (a large water plane + fog), distant island silhouettes.
- **Vegetation:** kit palms (bent trunks), beach grass tufts, driftwood.
- **Effects:** water shimmer, sea spray near the jetty, gulls.
- **Lighting:** warm sun, stronger haze (already `haze 1.0`), higher saturation.
- **Signature:** lighthouse + water.

### 4.3 CLOUD KINGDOM (2000–3500 m)
- **Layout:** no ground — floating cloud platforms and islands. The lane threads between cloud banks. The landing pad (z=2666) becomes a **floating island** with a spiral path to nests.
- **Terrain:** none. Replace ground with cloud platforms (soft-edged meshes) and a few solid islands.
- **Centrepiece:** a **cloud spire/castle** rising above the cloud layer — the tallest landmark in the game.
- **Landmarks:** spire, rainbow bridges between islands, a giant floating ring.
- **Buildings:** cloud-puff towers, floating pavilions.
- **Paths:** bridges of cloud between platforms.
- **Background:** cloud sea below, pink-lilac sky, distant spire silhouettes.
- **Vegetation:** cloud "trees" (soft blobs), hanging vines.
- **Effects:** drifting cloud wisps, sparkles, soft god rays.
- **Lighting:** bright, low contrast, pink-tinted (already `tint {240,245,255}` — push toward the accent `{255,170,220}`).
- **Signature:** the spire + cloud sea.

### 4.4 STORM SKY (3500–5000 m)
- **Layout:** broken plateau/mesa landscape under a heavy sky; the lane flies through rock arches.
- **Terrain:** stepped mesas (10–25 studs), ravines, a lightning-scarred plateau.
- **Centrepiece:** a **storm tower / tesla spire** crackling with energy — high contrast against the dark sky.
- **Landmarks:** tower, natural rock arch over the lane, a crashed airship.
- **Buildings:** ruined outpost structures (kit, weathered).
- **Paths:** switchback path up to the nest plateau.
- **Background:** towering stormcloud walls, distant lightning silhouettes.
- **Vegetation:** dead trees, storm grass.
- **Effects:** rain streaks, periodic lightning flashes (global, cheap), wind-blown debris.
- **Lighting:** low key, desaturated, strong contrast (already `saturation −0.2`, `contrast 0.12`), flash pulses.
- **Signature:** the tower + lightning.

### 4.5 OUTER SPACE (5000–6000 m)
- **Layout:** no ground plane — asteroid platforms and a ringed planet on the horizon. The lane flies through an asteroid field.
- **Terrain:** none; sculpted asteroid meshes with flat tops for landing.
- **Centrepiece:** a **ringed planet** dominating the sky — the ultimate destination landmark.
- **Landmarks:** ringed planet, a derelict space station, crystal spires on an asteroid.
- **Buildings:** station modules, landing beacons.
- **Paths:** lit catwalks between asteroids.
- **Background:** starfield skybox, nebula tint, distant planets.
- **Vegetation:** crystal formations instead of plants.
- **Effects:** star parallax, thruster trails on rides, floating debris.
- **Lighting:** dark, high contrast, cyan/violet glow (already `tint {205,200,255}`, `brightness −0.1`).
- **Signature:** the ringed planet.

---

## 5. Progression between biomes

The current design is five distance bands on one flat corridor. Make the transition *felt*:

1. **Gates at each boundary** (1000, 2000, 3500, 5000 m): a large arch/ring structure the player flies through. Crossing it is the visual "you have entered" moment. Cheap: one mesh per gate, instanced.
2. **Atmosphere lerp is already implemented** (`ZoneConfig.sky` lerped client-side). Keep it — but make the shift *fast* near the gate and *settle* after, so crossing is noticeable.
3. **Terrain continuity:** each zone's ground material and colour changes at the gate (already in `Z.WALK.look`), but add a 50–100 m blend band so it doesn't hard-cut.
4. **Landmark reveal:** each zone's centrepiece should come into view *as* you cross the gate — place landmarks just past each boundary so they "appear."
5. **Sky continuity:** the sky should tell the story (warm meadow → bright beach → pink clouds → dark storm → violet space). This is already authored; it just needs the geometry to match.

---

## 6. What to reconstruct vs. retrofit

| Area | Decision | Why |
|---|---|---|
| Hub plaza | **Reconstruct** | First impression; currently flat slab |
| Base street / hangars | **Retrofit + rebuild shells** | Keep plot coordinates; replace flat pads with buildings |
| Shop district | **Retrofit + rebuild shells** | Keep egg/upgrade coordinates; add structures |
| Runway | **Retrofit** | Coordinates are gameplay-critical; add gantry/barriers/decks only |
| Meadow | **Reconstruct (showcase)** | First biome; sets the quality bar |
| Beach | **Reconstruct** | Needs water + dunes; flat slab is wrong |
| Clouds | **Reconstruct** | Must lose the ground plane entirely |
| Storm | **Reconstruct** | Needs mesas + arches |
| Space | **Reconstruct** | Must lose the ground plane entirely |
| Terrain skirt | **Retrofit** | Already fills edges; replace material/texture only |

**Coordinate contract that must not change:** `RAMP_TOP_Z`, zone `from`/`to`, `LANE_HALF`, `PROP_X_MAX`, `MARKER_X`, `KEEP_OUT_RECTS`, nest positions, `WALK` corridor bounds, landing pad rect. Everything else is fair game.

---

## 7. Showcase biome (build this first)

**Build SUNNY MEADOW completely, to final quality, before touching anything else.**

It must demonstrate: kit meshes replacing primitives, real terrain relief, the windmill landmark, the stone bridge, a distinct lighting/atmosphere look, nest clearing and path, and gameplay compatibility (landing, nest interaction, return portal) — all within the part budget and playable on mobile.

Only when Meadow meets `VISUAL_QUALITY_STANDARD.md` do the other zones begin. Meadow is the reference; the rest are production work against that bar.
