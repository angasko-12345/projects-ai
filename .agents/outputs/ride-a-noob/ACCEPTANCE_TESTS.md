# ACCEPTANCE_TESTS.md — Ride a Noob (REVISED: visual overhaul)

Three test layers now: **unit** (pure logic), **playtest** (gameplay regression), **visual** (the overhaul bar). Run all in the **test universe** only (`DATASTORE_NAME = "RideANoob_test"`).

A task is verified only by a passed test or a passed capture. Agent-reported success is not verification.

---

## A. Unit suites (TestEZ — seams already exist)

Pure modules and their seams: `Guard` ("pure Lua … runs in headless tests", `Guard:10`; `Guard.clock` replaceable, `:40`), `SaveService.new` (injected store/clock/wait/budget), `HangarConfig` helpers (`:513–678`), `HangarServer._G.__HangarTest` (`:2367`).

### A1. Guard sanitizers
`str` rejects non-string/empty/too-long; `num` rejects NaN/±inf/out-of-range; `int` accepts numeric strings, rejects non-integers; `bool` strict; `oneOf` listed-only; `clampNum` fallback on junk. **Pass:** all 12 cases; no error on junk.

### A2. Guard token bucket
Burst consumed → exhausted → refill → cap; unknown key falls back to default; `forget` clears buckets+violations; violation counter increments. **Pass:** all.

### A3. Guard wrappers
Non-player dropped; handler error caught; `func` returns rejected on error; multi-value return preserved; `serverOnly` counts violation. **Pass:** all.

### A4. HangarConfig helpers
`unitIncome` multiplier/unknown=0; `slotCount` ≤ 12; `lockSeconds` formula; `weightsWithLuck` only lucky tiers; `odds` sums ~100; `rollRarity` valid; `rollMutation` rarest-first; `weatherPick` never ineligible; `eventWindow` 7-day boundary; `zoneDistance` inside=0; `circleHitsZone` overlap. **Pass:** deterministic under fixed seed.

### A5. RideConfig economy
`cashMultiplier(0)` base; monotonic in rebirths; rebirth cost = `floor(BASE*MUL^rebirths+0.5)`. **Pass:** all.

### A6. SaveService with fake store
Fresh load defaults; round-trip identical; migration vN→vN+1 preserves unknown fields; GetAsync/SetAsync failure retried; session lock held/released; no double-init; production-schema record loads unchanged. **Pass:** all; zero real DataStore calls.

### A7. Receipt idempotency
First grants once; duplicate same-server returns `PurchaseGranted` no regrant; DataStore `seen` returns granted no regrant; unknown product logs (documented); grant failure returns `NotProcessedYet`; crash-between does not double-grant. **Pass:** all.

---

## B. Gameplay regression playtests (must pass after every task)

### B1. Core loop unchanged
Join → mount → steer → launch → land → earn → shop → upgrade → rebirth → steal → leave → rejoin. **Pass:** identical behaviour to pre-overhaul; cash/hangar persist; no console errors.
**This is the gate for every P1 visual task.** If a visual change breaks B1, it is rejected regardless of how good it looks.

### B2. Remote hardening
Fire malformed payloads at every remote from the command bar. **Pass:** rejected without uncaught error; no state change; violation counted; no raw client cash/distance accepted.

### B3. Economy authority
Attempt to set cash/distance/rebirth cost from the client. **Pass:** all rejected.

### B4. Save shutdown
Earn, stop server, rejoin. **Pass:** persisted; no stale lock; `Guard.forget` cleared.

### B5. Zone/landing contract
Land in each zone; confirm `ZoneConfig.zoneAt(distance)` resolves correctly; nest clearing reachable on foot; return portal reachable; landing raycast hits ground. **Pass:** all 5 zones.

---

## C. Visual acceptance tests (NEW — the overhaul bar)

Full criteria in `VISUAL_QUALITY_STANDARD.md`. Summary tests:

### C1. Silhouette test
Render each zone with flat black materials (no colour/texture). **Pass:** the zone's centrepiece reads as a distinct silhouette from the flight lane at 300 studs.

### C2. Zone identifiability
Show 5 unlabeled screenshots from the flight lane. **Pass:** a reviewer identifies all 5 zones without labels.

### C3. Gameplay-object signalling
In flight view. **Pass:** rings, pads, nests, and portals are the brightest elements; each uses the reserved accent colour; all read at speed.

### C4. Ground quality
Ground view in each zone. **Pass:** no flat untextured slab visible; terrain has relief (except Clouds/Space which have no ground plane by design).

### C5. Lighting consistency
Per zone. **Pass:** atmosphere matches `ZoneConfig.ZONES[z].sky`; exactly one `ColorCorrectionEffect` active; shadows soft; no washed-out glow.

### C6. Hub first impression
Spawn view. **Pass:** `VISUAL_QUALITY_STANDARD.md` §4 all bars; ≥2 vertical structures; runway signposted; no flat grey slab; "where do I launch?" answerable without UI.

### C7. Performance gate (per zone)
Mid-range mobile device simulator, flight view. **Pass:** ≥30 fps sustained; draw calls ≤250; triangles ≤300k; texture memory ≤40 MB; particle emitters ≤12.

### C8. Kit discipline
Asset audit. **Pass:** props come from the shared kit; no one-off meshes except zone landmarks; vegetation instanced; LOD chains present on meshes >500 tris.

### C9. Budget audit
Instance count. **Pass:** `Scenery` primitive `Part`s ≤150 (down from 694); `MeshPart` ≥40 (up from 0); total `BasePart` under the 900 cap.

### C10. Transition test
Fly across each zone gate. **Pass:** atmosphere change visible within ~2 s; no hard material seam; next landmark visible from the gate.

### C11. Audio completeness
Trigger all cues. **Pass:** zero empty asset IDs in `FXConfig`; every referenced cue resolves; no errors.

### C12. Mobile playability
Full run on device simulator. **Pass:** no frame drops below 30 in flight; controls responsive; no visual pop-in in the lane.

---

## D. Definition of "verified"

1. Unit tests pass (where pure logic exists).
2. Gameplay regression B1 passes — **non-negotiable for every visual task.**
3. Visual tests C1–C12 pass for the changed zone/area.
4. Performance gates C7 pass on mid-range mobile.
5. `selene src` shows no new errors vs. baseline.
6. `stylua --check` passes on changed files.
7. Rollback path written in the commit message.
8. No production data touched.
9. Before/after capture attached for any performance or visual claim.

A zone that looks great but fails B1 or C7 is rejected. A green build is not acceptance.
