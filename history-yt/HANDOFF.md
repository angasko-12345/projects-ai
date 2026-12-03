# Handoff — feat/histyt-refinement

Date: session end. Everything below is the state as of the last tool call.
Nothing was committed this session; all work is uncommitted on
`feat/histyt-refinement`.

---

## Where things stand

| Item | Status |
| --- | --- |
| Tests | 90 passed at last full run (after all fixes except the final lint edits below) |
| Ruff auto-fix pass | Ran; 26 + 22 safe fixes applied across the tree |
| Ruff remaining | ~15 findings, mostly in `tests/` (see "In flight") |
| Git | NOTHING COMMITTED this session |

Baseline: branch was at `e454851` (visuals plan slices 1–2 merged). All work
this session is uncommitted on top of it.

---

## Completed this session

1. **Slice 3 — ArchiveProvider interface + Met/AIC providers**
   - New file `histyt/archive_providers.py`:
     - `ArchiveProvider` ABC (`search()`, `download()`, `.name`)
     - `CommonsProvider` (extracted from old `commons.py`, same behavior)
     - `MetProvider` (Met Museum Collection API, no key, CC0, filters
       `isPublicDomain`)
     - `AICProvider` (Art Institute of Chicago, no key, CC0, IIIF URLs,
       filters `is_public_domain`)
     - `configured_providers(cfg)` — `visuals.archive_providers` list,
       defaults to `[CommonsProvider]`
     - `fetch_scene_images()` — iterates providers per scene; keeps dedup,
       history window, hash-distance logic
     - Helpers: `_download_url`, `normalize_license`, `rank_candidates`,
       `_history_signatures`, `_asset_for_scene`
   - `histyt/commons.py` rewritten as a thin wrapper delegating to
     `archive_providers` (backward-compatible CLI: `fetch_images`,
     `search_images`, etc.). No `requests` import / `COMMONS_API` here anymore.
   - `tests/test_commons.py` updated to patch
     `histyt.archive_providers.requests.get` and
     `CommonsProvider.search` / `.download`.

2. **Slice 4 — camera → zoompan in assemble**
   - `histyt/assemble.py`:
     - `_scene_assets()` returns `(mapping, camera_map)` (scene_id → camera)
     - `_segment_with_image()` takes new `camera` kwarg
     - zoompan filters: `slow_push` (1→1.08), `pan_left`/`pan_right`
       (viewport slide in x), `tilt_up` (slide in y), `static` (no zoompan)
     - `assemble_stage()` unpacks both maps, passes camera per segment

3. **Slice 7 (QA side) — asset checks in `histyt/qa.py`**
   - New checks: `scene_assets` (every scene has a non-missing asset),
     `asset_resolution` (≥ `visuals.min_width` × `min_height`, default
     1600×900, from width/height in `assets.json`), `asset_credit`
     (non-PD assets must have `credit_line`/`attribution`),
     `placeholder_cards` (release fails on `visual_type == "card"` unless
     `visuals.allow_placeholder_cards`), `phash_duplicates`
     (Hamming < 12 across `assets.json` phashes).
   - `scene_assets` deliberately accepts any scene that has an asset file on
     disk; only rejects explicit `asset_status == "missing"` or scenes with
     no asset and status != `"selected"` (card-generated scenes don't set
     `asset_status`, and that is OK).

4. **Lint cleanup (partial)** — see "In flight".

---

## In flight / unfinished

### Lint cleanup — not finished
After `ruff check --fix` and `--fix --unsafe-fixes`, ~15 findings remain.
Some were left deliberately; the last batch touched files but was NOT
re-tested afterward:

- `histyt/assemble.py` — added `check=False` to `subprocess.run` (~line 218);
  flattened nested `if` in final.mp4 sanity check (~line 386). **Untested.**
- `histyt/doctor.py` — added `check=False` (~line 18). **Untested.**
- `histyt/qa.py` — added `check=False` (~line 66). **Untested.**
- `histyt/cli.py` — `except (PipelineError, Exception)` left as-is with an
  explanatory comment (intentional catch-all for CLI).
- `histyt/upload.py` — `except Exception` → `except (requests.RequestException, OSError)`.
- `histyt/variation.py` — `except Exception` → `except (OSError, ValueError)`.
- Remaining in `tests/` (style only, touch nothing functional):
  - `tests/test_commons.py:106` SIM117 nested `with`
  - `tests/test_grounding.py:82` SIM115 `open(...)` without context manager
  - `tests/test_refinements.py:79,90` SIM117 nested `with`
  - `tests/test_tts_elevenlabs.py:56` SIM117 nested `with`
  - `tests/test_upload.py:18-19` SIM115 `open(...)` without context manager
  - `tests/test_commons.py:106` SIM117 nested `with`

**Next step: rerun `python -m pytest tests -q` (expect 90 pass) and
`python -m ruff check .`, then review remaining noise vs. adding a
`[tool.ruff.lint] ignore` list instead of chasing style.**

> Note: `pyproject.toml` has NO lint rule selection, so ruff runs the full
> default set. Several findings (ISC004 on `visual_spec.py` string
> concatenations, SIM905 stopword `.split()`) were auto-fixed by the unsafe
> pass. Review `git diff` for those before committing — they're mechanical
> but touch many lines.

### Open design items (from summary, still open)
1. **AIC dimension parsing** — `AICProvider.search()` returns width=0,
   height=0 (IIIF image IDs, no W/H in search response). `rank_candidates`
   size gate rejects them unless `visuals.min_width`/`min_height` are 0.
   Options: parse the `dimensions` string (e.g. `"50.8 × 40.6 cm"` is
   useless for pixels) or add a `passthrough`/`no_size_gate` flag on
   providers that don't know size until download.
2. **Met width/height brittle** — `MetProvider.search()` pulls
   `measurements[0].elementMeasurements.Height`, often 0. Same size-gate
   problem. Consider width=0 semantics shared with AIC.
3. **`config/channel.yaml`** — `visuals.archive_providers` key is unset,
   so defaults to Commons only. Either document the new key or set
   `["wikimedia-commons", "met", "artic"]` explicitly.
4. **AIC dimensions** — `fetch_scene_images` per-provider iteration works;
   test coverage for `MetProvider`/`AICProvider` themselves is NOT yet
   written (there are no dedicated tests for the new providers; only the
   Commons path is tested). Add `tests/test_archive_providers.py`.

### QA slice — possible follow-ups
- The `placeholder_cards` release gate depends on scenes having
  `visual_type == "card"` in the manifest. If `generate_scene_cards` writes
  a different key, adjust.
- `assets.json` is the source of truth for width/height/credit; if an asset
  has no matching entry (path mismatch), checks silently skip that scene.
  Could add a warn when a scene's asset is missing from `assets.json`.

---

## Verification commands

```bash
python -m pytest tests -q          # expect 90 passed
python -m ruff check --config pyproject.toml histyt tests
python -m histyt doctor            # env sanity (needs config)
```

---

## Session inventory (files touched)

- `histyt/archive_providers.py` (new)
- `histyt/commons.py` (rewritten as delegating wrapper)
- `histyt/assemble.py` (camera → zoompan; final lint edits)
- `histyt/qa.py` (asset checks + `check=False` lint edit)
- `histyt/cli.py`, `histyt/doctor.py`, `histyt/upload.py`, `histyt/variation.py`
  (lint fixes)
- `tests/test_commons.py` (mock path updates, `_candidate` now includes
  `"provider": "wikimedia-commons"`)
- Various other files touched by `ruff --fix` (check `git status`)