# TECHNICAL_AUDIT.md — Ride a Noob (REVISED for visual overhaul)

**Classification legend**
- **[CD]** Confirmed defect — verified in code/Studio, wrong or broken.
- **[CW]** Confirmed weakness — verified, works but is a real limitation.
- **[MB]** Measured bottleneck — backed by a capture. **None taken this session.**
- **[SP]** Suspected problem — needs measurement/testing before it is a finding.
- **[OI]** Optional improvement.

**Honesty note:** no MicroProfiler/ScriptProfiler capture was taken. Nothing here is classified `[MB]`. Performance items are `[SP]`.

---

## 1. Corrections to inherited claims (verified)

| Claim | Reality |
|---|---|
| "SaveService reportedly implements versioned records, migrations, retries, session locks, backups" | **Confirmed and strong.** Injected store/clock/wait/budget seams. Do not replace. |
| "Memory module has outdated persistence docs" | **Confirmed.** `ZeroScript.Memory` says "No DataStore persistence" while the game clearly uses it. |
| "Some monetization IDs were zero" | **Understated — all are zero.** `H.GROUP_ID=0`, `DoubleCash=0`, `VIP=0`, `ServerLuck=0`, `LuckyCrate=0`, `CashSmall=0`, `InstantLock=0` (`HangarConfig:253,287–297`), and every `badgeId=0` (`QuestConfig:117–148`). |
| Guard/security posture | **Stronger than assumed.** Every remote Guard-wrapped; `Guard.forget` exists (`Guard:83`) and is called on leave (`RideGameServer:1698`); `ProcessReceipt` is idempotent and grants-after-success (`HangarServer:2227–2250`). |

---

## 2. Visual technical debt (the overhaul findings)

### 2.1 The world is 1,034 primitive parts and zero meshes [CD — confirmed by count]
`Workspace` = 1,036 `BasePart`, of which `MeshPart: 0`, `WedgePart: 0`, `UnionOperation: 0`. `Scenery` alone is 694 `Part`s. "Trees" are `Trunk`+`Leaves` blocks; "mountains" named `Mountain17_3` are single `Part`s.
**Impact:** the visual ceiling is set by primitives. No mesh means no silhouette quality. This is the single root cause of "looks like default Roblox."

### 2.2 Terrain is effectively absent [CD]
`Workspace.Terrain` has **1 child** (`Clouds`). The map is a "flat grass slab" (`HangarConfig:94`: `x −1100..1100, z −348..7300`). No relief, no horizon interest, no depth cue.
**Impact:** flight feels like moving through a flat tunnel. Terrain relief is the cheapest large-scale visual win available.

### 2.3 Part budget already exceeded [CW]
`ZoneConfig.MAX_PARTS = 900` is the mobile budget for scenery + objects; `Z.WALK.maxParts = 220` is separate. The place currently holds **1,036** `BasePart`. The budget is being spent on primitives and is already over.
**Impact:** there is no headroom to add detail. The overhaul must *reduce* primitive count while adding mesh quality — otherwise it will not fit mobile.

### 2.4 Duplicate ColorCorrectionEffect [CD — confirmed]
`Lighting` contains **two** `ColorCorrectionEffect` instances (`ColorGrade` and `ColorCorrection`). Two grades fight each other; the result is unpredictable and costs a full-screen pass.
**Fix:** keep one; drive per-zone grades from `ZoneConfig.sky` (already authored).

### 2.5 Biome visual identity is a colour swap [CW]
All five zones (`Meadow`, `Beach`, `Clouds`, `Storm`, `Space`) are built from the *same* primitive recipe system (`ZoneConfig.RECIPES`) with different palettes. The geometry is identical; only tint changes.
**Impact:** zones do not feel distinct. The owner's "maps are the weakness" is structurally true — the *content* is shared and primitive.

### 2.6 No LOD system [CW]
With 0 meshes there are no LOD chains. If meshes are added naively (no LODs), triangle count and draw calls will spike on mobile.
**Fix:** mandatory LOD chains in the new kit pipeline (`ENVIRONMENT_ASSET_PIPELINE.md` §5).

### 2.7 Empty audio asset IDs [CD — confirmed]
`FXConfig:18` defines `Alarm = ""`, `AlarmStinger = ""`, `Heartbeat = ""`, `Steal = ""`, `Delivered = ""`, `Failed = ""`, `Unlock = ""`. `Juice:656` references these names. The cues exist but have no asset — audio is silently absent.
**Fix:** supply real `rbxassetid://` values or remove the dead entries and guard call sites.

### 2.8 Hub first impression is a flat slab [CD — confirmed by screenshot]
Screenshot shows a flat grey plaza slab with three podiums and thin teal rails into empty space. No vertical structure, no landmark, no depth.
**Impact:** the first 5 seconds read as "unfinished." This is the highest-leverage single fix.

---

## 3. Retained technical findings (still valid, now secondary)

### 3.1 Monetization fully inert [CW — designed, not broken]
All seven products and both passes have `id = 0`. `HangarConfig:4` states "anything with ID 0 is hidden and disabled," and `HangarServer:2230` only matches `p.id > 0`. So this is a **deliberate inert state**, not a bug — but revenue is impossible today.
**Latent risk [SP]:** `UserOwnsGamePassAsync(player.UserId, p.id)` (≈`HangarServer:1836–1839`) may be reached with `p.id = 0`; asset id 0 is invalid and throws. Needs verification. If confirmed, guard with `p.id > 0`.
**Business decision required:** enable (real IDs + verify receipts) or document "off."

### 3.2 Badges fully inert [CW — designed]
All `badgeId = 0` (`QuestConfig:117–148`); `QuestConfig:114` explicitly says "0 means no badge." Deliberate. Product decision required.

### 3.3 Receipt path [CW — latent only]
`ProcessReceipt` (`HangarServer:2227–2250`) is correct: idempotent via `grantedReceipts` + DataStore `seen`, grants only after success, returns `PurchaseGranted` after. **One latent issue:** an *unknown* `ProductId` returns `NotProcessedYet` forever. Only matters once monetization goes live. Add explicit logging + a documented decision.

### 3.4 Remote argument validation [SP — needs verification]
Guard rate-limits and pcalls, but does **not** type-check arguments. Every handler must sanitize (`Guard.str/num/int/bool/oneOf`) before use. `Guard.event` for `Steer` is at `RideGameServer:1326`; verify each handler. Not confirmed as a defect — requires reading each handler.

### 3.5 Save shutdown/lock release [SP — needs verification]
`Guard.forget` is called at `RideGameServer:1698`; confirm `BindToClose` saves all sessions and releases locks. Not confirmed broken — verify only.

---

## 4. Classification summary

| ID | Finding | Class |
|---|---|---|
| 2.1 | 1,034 primitives, 0 meshes | [CD] |
| 2.2 | Terrain effectively absent (1 child) | [CD] |
| 2.4 | Duplicate ColorCorrectionEffect | [CD] |
| 2.7 | 7 empty audio asset IDs | [CD] |
| 2.8 | Hub is a flat slab | [CD] |
| 2.3 | Part budget exceeded (1,036 > 900) | [CW] |
| 2.5 | Biome identity is a colour swap | [CW] |
| 2.6 | No LOD system | [CW] |
| 3.1 | Monetization inert (designed) | [CW] |
| 3.2 | Badges inert (designed) | [CW] |
| 3.3 | Receipt unknown-product loop | [CW latent] |
| 3.4 | Remote arg validation coverage | [SP] |
| 3.5 | Save shutdown verification | [SP] |

**No measured bottlenecks.** Take captures before claiming any performance defect.

---

## 5. Security posture (retained, verified strong)

- Every remote is Guard-wrapped: `Guard.event`/`Guard.func`/`Guard.serverOnly` (`Guard:142/152/170`).
- Per-player token buckets with tuned limits (`Guard.LIMITS`); cleanup on leave (`Guard.forget`).
- Argument sanitizers that never error on junk (`Guard.str/num/int/bool/oneOf/clampNum`).
- Server-authoritative economy; receipt idempotency correct.
- **Gap to close:** argument *type* validation at each handler (Guard does not do this).

This is a genuinely well-defended server. The overhaul must not weaken it. Any new remote added for visual features (e.g., zone-change events) must be Guard-wrapped and argument-validated.
