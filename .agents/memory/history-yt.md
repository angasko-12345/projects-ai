# history-yt Memory

> Product memory for `projects\history-yt`. Shared repository state is owned by `project.md#repository-state`; this file owns implementation detail, verification, product risks, and next inspection targets.
>
> Last verified: 2026-11-13.

## Scope and location

- Product: `history-yt`, deployment/presentation name **Crouton Alpha**.
- Location and repository type: see `workspace.md` → `projects\history-yt`.
- Shared repository state: see `project.md#repository-state`. Do not duplicate it here.
- Instructions: `history-yt/histyt/AGENTS.md` is the authoritative product instruction file. `history-yt/AGENTS.md` does not exist.
- Source-of-truth docs: `README.md` (pipeline/state/config), `HANDOFF.md` (current session state), `CHANGELOG.md`, `histyt/AGENTS.md`.

## Product-specific working-tree state

This product is the main source of the current uncommitted work. At the 2026-11-13 migration start:

- **22 tracked history-yt files are modified**: 14 under `histyt/` and 8 under `tests/`.
- **Two untracked files**: `history-yt/HANDOFF.md` and `history-yt/histyt/archive_providers.py`.
- The product-specific changes are uncommitted on top of the shared repository state. The repository total is larger and is owned by `project.md#repository-state`.
- No history-yt source, tests, documentation, configuration, or pending-task file was modified by the memory migration.

Do not assume this file list is permanent. Re-read `git status -- history-yt` before acting.

## Pipeline and gates

```
topic → research → script → GATE 1 (approve-script)
      → voice → scenes → visuals → assemble → thumbnail → variation
      → QA → GATE 2 (approve-render) → private upload
```

- **GATE 1:** `approve-script` pins the script hash. Any later `script.md` change blocks voice and downstream stages.
- **GATE 2:** `approve-render` requires `qa_report.json`; a `reject` verdict blocks it with the failing check IDs.
- Upload is private by contract: `privacyStatus` is the literal `"private"`.
- Exit codes: `0` success, `2` gate/QA reject, `1` error.
- Fake LLM/TTS providers are the default and the only providers tests use. Real providers are opt-in through `config/real.yaml`.

## Current implementation

### CLI and state

- Entry point: `python -m histyt`.
- State: `runs/topics.jsonl` plus per-video directories containing `state.json`, `script.md`, sources, assets, scene manifest, QA report, audio, images, segments, final video, thumbnail, variation report, upload record, and shorts artifacts.
- Config: `config/channel.yaml`; `config/real.yaml` is production-opt-in and needs external keys that must never be stored in memory or run files.
- D: confinement: caches/temp under `D:\tmp`; `config.ensure_d_confined` is the shared policy helper.

### Active refinement work

- **ArchiveProvider slice:** `histyt/archive_providers.py` adds `ArchiveProvider`, `CommonsProvider`, `MetProvider` (Met Museum Collection API, no key, CC0 filter), `AICProvider` (Art Institute of Chicago, no key, CC0/IIIF), `configured_providers()`, and `fetch_scene_images()`. `histyt/commons.py` is now a thin backward-compatible wrapper.
- **Assemble slice:** camera values flow into `_scene_assets()` and `_segment_with_image()`; `slow_push`, `pan_left`, `pan_right`, `tilt_up`, and `static` map to zoompan/static segment rendering.
- **QA slice:** asset checks were added for scene assets, resolution, credit, placeholder cards, and perceptual-hash duplicates. `scene_assets` accepts card-generated scenes that have a file but no `asset_status`.
- **Lint cleanup:** partial; the last handoff claimed some final edits were untested. The verification below supersedes that claim.

## Verification

Measured on 2026-11-13 against the then-current working tree. These are working-tree results, not a clean-checkout or cross-platform guarantee.

| Check | Command | Result |
|---|---|---|
| Tests | `.venv/Scripts/python.exe -m pytest tests -q` | **90 passed in 45.95 s**, exit **0**; Python 3.14.7 |
| Canonical lint | `.venv/Scripts/python.exe -m ruff check --config ../pyproject.toml histyt tests` | **All checks passed**, exit **0**; ruff 0.17.2 |
| Product-default lint | `.venv/Scripts/python.exe -m ruff check --config pyproject.toml histyt tests` | **8 style-only findings**, exit **1** |

The canonical lint command is the repo-config one from `histyt/AGENTS.md`. The product's own `pyproject.toml` selects no lint rules, so the default run reports extra style findings: `BLE001` at `histyt/cli.py:261`; `SIM117` at `tests/test_commons.py:106`, `tests/test_refinements.py:79,90`, `tests/test_tts_elevenlabs.py:56`; `SIM115` at `tests/test_grounding.py:82`, `tests/test_upload.py:18,19`. Do not treat the default run as the release gate.

The old `HANDOFF.md` claims “~15 findings” and “final lint edits not re-tested.” Both are stale: the canonical lint passes, and the test suite passes after the edits.

## Product risks and open items

1. **AIC image dimensions:** `AICProvider.search()` may return width/height `0` because the search response does not expose pixel dimensions. The size gate can reject usable images unless dimensions are resolved from IIIF or a no-size-gate path is added.
2. **Met dimensions are brittle:** `measurements[0].elementMeasurements` often lacks usable height/width; the same size-gate semantics apply.
3. **Provider configuration:** `config/channel.yaml` does not set `visuals.archive_providers`, so the default is Commons only. Document the key or set `["wikimedia-commons", "met", "artic"]` explicitly before relying on the new providers.
4. **Provider tests:** there are no dedicated `MetProvider`/`AICProvider` tests; only the Commons path is exercised. Add `tests/test_archive_providers.py` before treating the slice as complete.
5. **QA follow-ups:** the placeholder-card gate depends on `visual_type == "card"`; missing asset entries in `assets.json` can silently skip a scene. Add an explicit warning or check if this remains true.
6. **Working-tree risk:** the branch is dirty and substantially behind `main`; do not merge/rebase/reset as part of product work without authorization.
7. **Default lint noise:** the product-default Ruff run is not clean; use the repo config for gates.

## Next inspection targets

1. Read `HANDOFF.md` for the last session's in-flight details, then re-run `git status -- history-yt` and confirm the file list above.
2. Open `histyt/archive_providers.py` and verify provider selection, license normalization, size gating, and dedup/history behavior.
3. Inspect `config/channel.yaml` for `visuals.archive_providers`; decide whether to document or set the key.
4. Add focused provider tests before changing provider behavior.
5. Re-run the test and canonical lint commands after any edit; do not record counts from an older run.
6. Check `qa.py` asset checks against `assets.json` and scene manifest keys before changing the QA slice.

## Source pointers

- `projects/history-yt/README.md` — pipeline, state layout, config, script grounding, visuals, QA.
- `projects/history-yt/HANDOFF.md` — current session handoff; verify its claims against the tree.
- `projects/history-yt/histyt/AGENTS.md` — authoritative commands, gates, provider rules, D: confinement.
- `projects/history-yt/CHANGELOG.md` — dated change record.
- `projects/history-yt/config/channel.yaml` — channel configuration.
