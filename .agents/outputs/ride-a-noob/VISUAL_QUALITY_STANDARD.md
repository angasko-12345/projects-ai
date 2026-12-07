# VISUAL_QUALITY_STANDARD.md — Ride a Noob

**Purpose:** turn "looks better" into pass/fail bars the implementing model can verify. A visual change is accepted only when it meets the measurable criteria below *and* the gameplay regression tests still pass.

**Baseline (measured):** 1,036 `BasePart`, 0 `MeshPart`, flat terrain (1 child), 2× `ColorCorrection`, `Z.MAX_PARTS = 900`.

---

## 1. Hard performance gates (mobile-first)

These are **fail conditions**, not goals. Exceeding any one rejects the change.

| Metric | Gate | Measured how |
|---|---|---|
| Client FPS (mid-range mobile, flight view) | ≥ 30 fps sustained | MicroProfiler / device simulator |
| Server frame time (8 players) | ≤ 16 ms average | ScriptProfiler |
| Draw calls (whole scene in flight) | ≤ 250 | MicroProfiler / `Stats` |
| On-screen triangles | ≤ 300k | MicroProfiler |
| Texture memory | ≤ 40 MB | Memory snapshot |
| Join time to playable | ≤ 12 s | Timed join |
| Network receive (per client) | ≤ 50 KB/s idle | Network stats |
| Particle emitters active | ≤ 12 | Instance count |

**Note:** the *current* build is already at 1,036 parts against a 900 cap. The redesign must *reduce* primitive count while adding mesh quality — not add on top. Treat the part budget as a hard ceiling to get under, not a target to fill.

---

## 2. Per-zone acceptance checklist

A biome is "done" only when every row passes. Check each in a screenshot from the flight lane at ~300 studs and from the ground at player height.

### 2.1 Silhouette and composition
- [ ] The zone's centrepiece is identifiable as a black silhouette (no colour, no texture).
- [ ] The skyline is not flat — at least 3 distinct height tiers are visible.
- [ ] The lane has a clear visual "throat" (the player knows where to fly).
- [ ] No object in the lane keep-out (`|x| < 80`) obstructs flight.
- [ ] At least one landmark is visible from the previous zone's gate.

### 2.2 Material and colour
- [ ] No flat untextured slab is visible as ground.
- [ ] Palette matches `ZoneConfig.ZONES[zone].palette` (ground/accent/glow) within a sensible tolerance.
- [ ] Exactly one accent hue is reserved for gameplay-relevant objects (rings/pads/nests/portals).
- [ ] Materials are consistent within the zone (no photoreal prop next to flat-shaded prop).
- [ ] No more than 8 distinct materials visible in one zone.

### 2.3 Lighting and atmosphere
- [ ] Zone atmosphere matches `ZoneConfig.ZONES[zone].sky` (density/haze/colour/decay).
- [ ] Shadows are present but soft; no harsh black regions.
- [ ] Fog is used to hide the far edge; no visible "end of world" seam.
- [ ] Lighting does not wash out the accent glow (gameplay objects must still read).
- [ ] Only **one** `ColorCorrectionEffect` is active at a time.

### 2.4 Detail and reuse
- [ ] Props come from the shared kit; no one-off meshes except the zone landmark.
- [ ] Vegetation is instanced (same mesh reused), not uniquely textured per instance.
- [ ] Each prop has an LOD chain if > 500 triangles.
- [ ] No prop is a raw primitive `Part` unless it is gameplay-critical.

### 2.5 Gameplay compatibility
- [ ] Landing raycast still hits ground (`groundNames` in `RideConfig` resolve).
- [ ] Nest cluster clearing is reachable on foot from the landing point.
- [ ] Return portal is visible and reachable.
- [ ] Zone detection (`ZoneConfig.zoneAt(distance)`) is unchanged.
- [ ] No new collidable geometry inside the flight lane.

### 2.6 Transitions
- [ ] Crossing the zone gate produces a visible atmosphere change within ~2 s.
- [ ] The ground material changes at the gate without a hard seam (50–100 m blend).
- [ ] The next zone's landmark is revealed as the gate is crossed.

---

## 3. Whole-map acceptance bars

Measured across the full 6,000 m corridor in one flight:

| Bar | Threshold |
|---|---|
| Zones visually distinguishable without labels | 5 of 5 |
| Landmarks visible from the lane | ≥ 1 per zone |
| Primitive `Part` count in `Scenery` | ≤ 150 (down from 694) |
| `MeshPart` count | ≥ 40 (up from 0) |
| Flat-slab ground visible | none |
| Duplicate lighting effects | 0 |
| Draw calls in flight view | ≤ 250 |
| FPS on mid-range mobile | ≥ 30 |

---

## 4. Hub acceptance bars (first impression)

The hub is judged in the first 5 seconds. Bars:

- [ ] Spawn view contains at least 2 vertical structures (not just flat pads).
- [ ] The runway is visually signposted from spawn (wayfinding).
- [ ] Each hangar plot is a distinct building silhouette, not a flat pad.
- [ ] The shop district has a roofed structure (market hall) and lit egg plinths.
- [ ] The end plaza has a landmark visible from the plaza.
- [ ] No flat grey slab reads as "unfinished."
- [ ] Player can identify "where do I launch?" without UI.

---

## 5. VFX standards

| Effect | Budget | Rule |
|---|---|---|
| Zone ambience (pollen/spray/rain/stars) | ≤ 2 emitters per zone | must not obscure the lane |
| Impact/landing effects | ≤ 1 burst per event | short, < 1 s |
| Gameplay glow | Neon material preferred over particles | cheaper and reads better |
| Screen-wide effects | avoid | motion sickness + cost |
| Lightning (Storm) | global flash, not per-bolt emitters | cheap |
| Thruster/ride trails | 1 trail per active ride | must not stack with zone ambience |

**Rule:** if an effect does not help the player understand *where to go* or *what just happened*, cut it.

---

## 6. UI presentation standards

The game builds all UI in code (`StarterGui` is empty; `UIKit` is 1,025 lines). Bars:

- [ ] One visual language across all panels (same corner radius, same font scale, same accent colour).
- [ ] Gameplay accent colour matches the zone accent so UI and world feel connected.
- [ ] Contrast ratio ≥ 4.5:1 for body text on panels.
- [ ] No panel covers more than 35% of the screen during flight.
- [ ] District/biome popups (already in `MapClient`) are legible in ≤ 2.4 s.
- [ ] Onboarding prompts do not block the runway sightline.

---

## 7. Review protocol

1. **Screenshot review** — 3 shots per zone: flight lane at 300 studs, ground at player height, gate crossing. Reviewed against §2.
2. **Silhouette test** — render the zone with flat black materials; the centrepiece must still read.
3. **Mobile gate** — run the device simulator at mid-range; FPS must hold ≥ 30 in flight view.
4. **Budget audit** — count draw calls, triangles, texture memory, particles; compare to §1.
5. **Gameplay regression** — run the core-loop playtest (land, nest, portal, return) in the zone.

A zone that passes §2 but fails §1 is **not accepted** — visual quality cannot be bought with frame rate.

---

## 8. Definition of "visually done"

The overhaul is done when, for all five zones and the hub:
1. Every §1 gate passes on mid-range mobile.
2. Every §2 checklist item passes for every zone.
3. Every §3 whole-map bar passes.
4. Every §4 hub bar passes.
5. The silhouette test passes for every zone landmark.
6. Gameplay regression passes with zero behavioural change to the flight sim, zone detection, nest placement, or landing math.

Partial zone completion is not acceptance. One zone at full standard is worth more than five half-finished ones.
