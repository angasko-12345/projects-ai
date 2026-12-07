# TOOLCHAIN_PLAN.md — Ride a Noob (REVISED for visual overhaul)

Two toolchains now: **development** (code safety) and **environment art** (visual production). Both must be minimal and reproducible.

---

## 1. Non-negotiables before any change

1. **Back up the binary place** outside the repo, read-only, as the rollback artifact. Tag it `pre-refactor`.
2. **Create a separate test universe**; set `DATASTORE_NAME = "RideANoob_test"` there only. Production keeps `RideANoob_v1`.
3. **Never read/write production player data** during testing.
4. **Do not run automated multi-edits on config modules without reading first** — the Memory doc records a prior `RideConfig` corruption.
5. **Preserve the coordinate contract** (`RAMP_TOP_Z`, zone bands, nest positions) until a migration is approved.

---

## 2. Development toolchain (code)

| Tool | Role |
|---|---|
| **Git** | version control (currently absent — top process risk) |
| **Rojo** | filesystem ⇄ Studio sync, code containers only |
| **Rokit** | pins tool versions |
| **luau-lsp** | type checking |
| **Selene** | lint |
| **StyLua** | format (diff-scoped) |
| **TestEZ** | unit tests (seams already exist) |
| **Studio MCP** | live playtest/inspect |

### Directory layout
```
ride-a-noob/
├── default.project.json      (code containers only)
├── rokit.toml / selene.toml / stylua.toml
├── src/server/  src/shared/  src/client/
├── tests/                    (TestEZ specs)
├── assets/                   (NEW: kit models, LFS)
│   ├── kit/                  (.rbxm kit pieces)
│   ├── landmarks/            (.rbxm hero assets)
│   └── terrain/              (heightmap JSON)
├── docs/                     (this audit set, profiling captures)
└── tools/                    (sims, profiling helpers)
```

### Rojo mapping (code only)
Map `ServerScriptService`, `ReplicatedStorage`, `StarterPlayerScripts`. Declare `Remotes`/`Rides`/`Sounds` as empty folders so Rojo does not delete runtime children. **Do not map `Workspace`.**

---

## 3. Environment art toolchain (NEW)

| Tool | Role | When |
|---|---|---|
| **Studio Assistant `generate_mesh`** | text → textured mesh; segmentation; `generate_material`/`generate_texture` | primary kit/vegetation/landmark production |
| **Studio Assistant `generate_procedural_model`** | parametric primitive models with editable attributes | kit pieces, buildings, tweakable structures |
| **Studio Assistant `generate_scene`** | text/reference → scene of models | rapid blockout/prototype |
| **Open Cloud `open_cloud_invoke`** | upload meshes/assets, manage universes | asset pipeline |
| **Blender** | precise topology, hero assets | 3–5 hero assets only |
| **Creator Store** | background/gap fill | distant, fogged elements only |
| **Native Terrain + heightmap** | corridor ground relief | per zone |

### Art pipeline stages
```
Concept → route selection → production (Assistant/Blender) → decimate + LOD →
material/atlas → upload (Open Cloud) → kit manifest (EnvKit) → deterministic placement → budget audit → playtest
```

### Asset versioning
- **Git (text):** `EnvKit.luau` manifest (asset IDs, LODs, triangle counts, materials), placement recipes, heightmap JSON, lighting configs.
- **Git LFS (binary):** `.rbxm` kit models, `.blend`/`.fbx` sources.
- **Never:** runtime-generated instances, player content, the binary place.

---

## 4. CI checks (minimum)

- `selene src` (fail on error; warn allowed)
- `stylua --check` on changed files
- `rojo build -o build.rbxlx` (proves mapping)
- TestEZ suite (headless where possible; else manual in test place)
- **Asset manifest validation** — every mesh ID in `EnvKit` resolves; triangle/LOD counts present.

---

## 5. Verification without production risk

- **Test universe** with `RideANoob_test`.
- **Mock saves** for unit tests (`SaveService.new` injected store).
- **Receipt testing** in a test universe with test products.
- **Profiling** in the test universe only.
- **Visual review** via `screen_capture` in Studio; compare to `VISUAL_QUALITY_STANDARD.md`.

---

## 6. What the toolchain must NOT do

- Must not change gameplay behaviour on adoption. If a playtest differs after Rojo, fix the mapping.
- Must not sync geometry/terrain/generated instances into Git.
- Must not run StyLua repo-wide in one commit.
- Must not enable `--!strict` globally on day one.
- Must not replace SaveService/RideAPI/Guard as part of "tooling."
- Must not import procedural-world repos as runtime dependencies.

---

## 7. Toolchain acceptance

| Check | Pass condition |
|---|---|
| Rojo sync completeness | mapped containers match the binary place exactly; zero unexpected additions/removals |
| Round-trip | one script each direction; nothing renamed |
| Build | `rojo build` opens and runs a clean playtest |
| Lint baseline | `selene src` baseline recorded and stable |
| Test runner | TestEZ runs; pass/fail count recorded |
| Asset manifest | all mesh IDs resolve; LOD/tri data present |
| Production isolation | test universe uses `RideANoob_test`; production key unchanged |
