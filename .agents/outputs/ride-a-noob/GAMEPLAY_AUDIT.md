# GAMEPLAY_AUDIT.md — Ride a Noob (REVISED: presentation-first)

**Reframe:** the mechanics work and are server-authoritative. The gap is **presentation and feel** — the game does not *communicate* its own quality. This document audits how the experience reads to a player, not whether the systems function.

Core mechanics must remain intact. Presentation changes only.

---

## 1. Core loop as currently presented

**Flow:** spawn on flat plaza → choose ride → mount → steer to ramp → launch → fly through zones → hit rings/pads/avoid obstacles → land → explore biome → nests → portal → return → cash/upgrade/rebirth.

**Verified mechanics**
- Rides kinematic, server-moved `PivotTo` each Heartbeat; player welded to `DriveSeat`. Phases: ready → ground → ramp → air → landed.
- 5 zones by distance: Meadow 0–1000, Beach 1000–2000, Clouds 2000–3500, Storm 3500–5000, Space 5000–6000 m.
- Mid-flight: rings (boost, `push 10`, `lift 12`), pads (bounce, `bounceVy 50`), obstacles (slow, `slowVz 0.82`); `MAX_BOUNCES = 3`.
- Landing → walk to nests → portal → return home.
- `MAX_DISTANCE = 6000`; landing x clamped ±400.

**Assessment:** the loop is well-designed. The *presentation* is thin.

---

## 2. Presentation findings

### 2.1 Launch lacks drama [CW]
There is no evidence of camera FOV kick, screen shake, motion blur, or a launch-specific sound. The ride simply transitions to "air." A launch is the emotional peak of a simulator — it currently has no audio-visual punctuation.
**Fix:** camera FOV widen on launch, brief shake, launch sound (`FXConfig` has a `Launch` cue name in `Juice:656`), speed lines.

### 2.2 Flight has no speed sensation [CW]
Rides move kinematically with no camera coupling. At 300+ studs the player has little sense of velocity except passing objects.
**Fix:** camera lag/lead, subtle FOV scaling with speed, wind audio tied to velocity, particle streaks at high speed. Do not change the physics — change the *camera and feedback*.

### 2.3 Rings, pads, and obstacles are under-signalled [CW]
These are gameplay-critical (boost/slow) but are built from primitive recipes (`ZoneConfig.RING/PAD/OBSTACLE`). If they are not visually loud, players cannot plan a line.
**Fix:** reserved accent colour + Neon; ring segments bright; pads glowing; obstacles clearly hostile (dark/red silhouette). This is the "one accent = interact" rule.

### 2.4 Landing has no impact moment [CW]
Phases end at "landed" but there is no landing VFX, camera settle, dust burst, or landing sound. A simulator landing should feel like an arrival.
**Fix:** impact particles, brief camera dip, landing sound (`Land` cue in `Juice:656`), dust by biome (sand vs. grass vs. cloud).

### 2.5 Zone transitions are invisible [CW]
Zones change by atmosphere lerp only. There is no gate, no reveal, no "you have entered" moment beyond the `MapClient` popup text.
**Fix:** physical gate mesh at each boundary; atmosphere shift accelerated near the gate; next landmark revealed on crossing (`MAP_REDESIGN.md` §5).

### 2.6 Audio is partially silent [CD — confirmed]
`FXConfig:18` has 7 empty asset IDs: `Alarm`, `AlarmStinger`, `Heartbeat`, `Steal`, `Delivered`, `Failed`, `Unlock`. The `Juice` module (670 lines) references sound names including `CoinDing`, `Launch`, `Land`, `Wind`, `Click`, `DistanceTick`, `Fanfare`, `CashRoll`, `EggTick`, `Heartbeat` (`Juice:656`). Seven cues have no asset.
**Fix:** fill or remove; verify each referenced cue resolves.

### 2.7 Onboarding is UI text, not environmental [CW]
9-step bitmask (`ONB_N`, `onbHas`, `onbStep`) with text prompts. It tells the player what to do but the *world* does not guide them.
**Fix:** environmental wayfinding — lighting on the ramp, arrows in paving, a visible "LAUNCH" landmark. Keep the UI as backup.

### 2.8 Reward moments are functional but not celebratory [SP]
`RarityFX`, `RebirthFX`, `CoinFX`, `EggClient` exist (583/481/113/314 lines) and likely do produce effects — but no capture was taken to judge quality. **Suspected**, not confirmed weak. Measure first.
**Fix if weak:** a consistent celebration language — scale of effect proportional to reward rarity, one shared burst style.

### 2.9 No environmental storytelling [CW]
No props that imply narrative (abandoned camp, crash site, shrine). The world is scenery, not a place.
**Fix:** 1–2 story props per zone, tied to the biome's landmark (`MAP_REDESIGN.md`).

### 2.10 Camera has no personality [CW]
`DepthOfFieldEffect` exists but is static. No per-state camera behaviour (launch/air/land/hub).
**Fix:** state-driven camera: wide FOV in air, tight in hub, dip on landing. Cheap, high impact.

---

## 3. Retention and progression presentation

| Element | Present? | Presentation quality |
|---|---|---|
| First-session onboarding | yes (9 steps) | text-driven, not environmental |
| Reward cadence | yes (cash, offline income) | no visible "you earned" celebration |
| Daily/weekly quests | yes (`QuestConfig` 424 lines) | unknown visual treatment |
| Collection motivation | yes (rides, eggs) | `RarityFX` exists; quality unmeasured |
| Social (steal/carry) | yes | `TensionFX` exists; quality unmeasured |
| Long-term goals | yes (rebirths) | `RebirthFX` exists; quality unmeasured |

**Assessment:** the *systems* for retention exist. The *presentation* of rewards is the weak link — players may not feel progression even though it is happening.

---

## 4. Strengths to preserve

- Server-authoritative ride simulation (correct and tuned).
- Onboarding state machine with a bitmask (efficient, resumable).
- Deterministic zone/object layout (`Z.SEED = 5150`) — server, client, builder agree.
- `Juice` module already centralizes sound/FX naming — extend it, don't replace it.
- The 5-zone structure gives a natural "biome progression" to make visually satisfying.

---

## 5. Presentation priorities (ordered by impact)

1. **Launch/land punctuation** — camera FOV, shake, sound. Cheapest big win.
2. **Audio completion** — fill the 7 empty IDs.
3. **Gameplay object signalling** — Neon accent for rings/pads/nests/portals.
4. **Zone gates** — physical threshold + atmosphere shift + landmark reveal.
5. **Camera personality** — state-driven FOV and lag.
6. **Environmental storytelling** — 1–2 story props per zone.
7. **Reward celebration language** — proportional, consistent, measured first.
8. **Environmental wayfinding** — replace text-only onboarding guidance.
