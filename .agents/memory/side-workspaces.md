# Side Workspaces Memory

> Product/workspace detail for independent or side initiatives. Paths and repository types are owned by `workspace.md`; shared main-monorepo state is owned by `project.md#repository-state`. This file owns operational detail and risks.
>
> Last verified: 2026-12-13.

## Scope

- `outreach` — independent manual Facebook outreach workspace.
- `youtube-niche-scan` — read-only YouTube API research tool; extracted standalone 2026-12-13 to `D:\admin\code\content-experiments` (history preserved; no GitHub remote yet).
- `verytinyllm` — archived tinyllm snapshot at `archive/tinyllm-snapshot/verytinyllm/` (2026-12-12).
- `shorts` and `kaggle-llm` were removed from the workspace; the historical sections below are retained for context only.

Locations and repository types: see `workspace.md`. For `youtube-niche-scan` (extracted product) and `verytinyllm`, main-monorepo Git state is in `project.md#repository-state`.

## shorts (historical, removed)

**This workspace no longer exists at `D:\admin\code\shorts`; the details below describe the removed directory and are not current state.**

### What it is

A vertical 1080x1920, 30 fps H.264/AAC history-Shorts engine with a shared map renderer plus one Python project per topic. Audit date: 2026-11-10. The README describes what is actually on disk, not an older workflow.

### Current state

- The engine is a Python 3.14.7 virtual environment. Use the files and `_audit/` snapshots; `workspace.md` owns the repository type/status.
- The approved duration target is **40–55 seconds inclusive**. `core.TARGET_S` is the single source of truth. The encoded MP4 is checked with `ffprobe`; a temporary output outside 40.000–55.000 s is rejected and the destination is left untouched.
- **D-Day baseline:** 54.8878 s planned / 54.9 s encoded — compliant and preserved unchanged.
- **Mincemeat:** 62.0177 s — non-compliant. Narration alone is 56.3977 s; padding and tail add 5.6200 s. It cannot reach 55 s without cutting at least ~1.4 s of narration, so this is an editorial change requiring story/fact review, not a timing tweak. It was not edited.
- The recovered D-Day project lives at `projects/dday/`; Mincemeat is at `engine/mincemeat.py`.
- There is **no per-video `SOURCES.md`**, so no fact-policy check was possible. Do not claim source compliance.

### Render and verification

- Full render: `engine/scripts/python.exe engine/render.py --project ../projects/dday/dday.py --data-dir data --audio-dir ../projects/dday/audio --out ../projects/dday/out/final.mp4`.
- Preview modes are distinct: `--no-narration` keeps music/SFX; `--silent` removes all audio but still writes a silent AAC track; `--no-tts` still uses existing narration.
- `--still` uses estimated timing and does not require audio or ffmpeg.
- Successful MP4s write a manifest with measured duration, SHA-256, byte size, project hash, codecs, frame rate, and render settings.
- Tests: `engine/scripts/python.exe -m unittest discover -s tests -v` from `D:\admin\code\shorts`.

### Risks and next targets

1. Do not pad, trim, or alter narration to hit the duration gate.
2. Mincemeat needs an editorial decision and new source review before a compliant render.
3. The workspace has no per-video source record; establish one before publishing factual history content.
4. Map cache is versioned and checks source digests; do not load legacy `.pkl` caches.
5. FFmpeg output is temp+replace with `ffprobe` validation; do not bypass it for speed.

## outreach

### What it is

A manual Facebook outreach toolkit using OpenStreetMap, an optional LiteLLM endpoint, and Pillow. Location and repository type: see `workspace.md`.

### Aggregate state

- `leads.csv` has **4,017 lines** (aggregate count only; no lead records are reproduced here).
- Daily workflow: `find_leads.py` (weekly is enough), `write_messages.py` (10 Taglish messages), `make_samples.py` (10 sample images), `today.py` (opens Facebook, copies a message, attaches an image, and the human sends).
- Manual sending only. No bots on Facebook. Cap: about **10–15 new pages per day**.
- `write_messages.py --template-only` works without an LLM. `today.py --stats` reports reply rate.
- Repository type/status: see `workspace.md`.

### Privacy and safety

- **Do not copy individual leads, names, page names, messages, phone numbers, addresses, or personal information into memory.**
- Do not automate Facebook sending or bypass the manual cap.
- Treat `leads.csv` as personal data; do not print rows, attach it to memory, or include it in reports.
- The operator’s sender name and offer price are configuration values, not memory facts. Keep them out of this file.

## youtube-niche-scan

> **Extracted standalone 2026-12-13** to `D:\admin\code\content-experiments`
> (history preserved; no GitHub remote created yet). The detail below is
> historical monorepo-era context; current work happens in that standalone
> repository.

### What it is

A read-only, API-key-only YouTube Data API v3 tool for ranking English-language niche candidates by RPM tier × small-channel win rate. It uses only `search.list`, `videos.list`, `channels.list`, and `playlistItems.list`; no OAuth, uploads, scraping, or write calls. Location: `workspace.md`; main-monorepo Git state: `project.md#repository-state`.

### Current outputs

`outputs/` contains:

- `results.csv` — per keyword/format aggregates.
- `report.md` — ranking and niche aggregates.
- `recommendation.md` — niche recommendation and sensitivity analysis.
- `sensitivity.csv` — rank stability across the grid.

The last analysis scanned 30 keywords / 60 keyword-format rows. **28 of 60 rows are LOW CONFIDENCE (n < 20), and no row is statistically distinguishable from the next.** The highest base scores are clinic-management software (long-form) and trucking-fleet-management software (long-form), but the recommendation is a **research artifact, not a revenue forecast or a production decision**.

### Limits

- `search.list(order=relevance)` is not a random sample.
- The API does not expose Shorts; `<=180 s` is used as a proxy.
- Audience country is unavailable; RPM is niche-level only.
- RPM values are vendor claims, not verified.
- Cached subscriber/view counts are non-authorized statistics; respect the cache purge policy.
- Tests are fully mocked; they do not validate live API results.

### Next targets

1. Treat `recommendation.md` as decision support, not an instruction.
2. Re-run only with an explicitly configured `YOUTUBE_API_KEY`; never store the key.
3. Increase sample size before treating any keyword as distinguishable.
4. Re-check the output dates and cache age before reusing the analysis.

## verytinyllm

- Archived 2026-12-12 to `archive/tinyllm-snapshot/verytinyllm/` (with `tinyllm.py` alongside it in `archive/tinyllm-snapshot/`); see that directory's `SNAPSHOT.md`.
- A small character-level GPT-style model built from scratch with PyTorch (`tiny_llm.py`).
- Trains on `input.txt` if present, otherwise a built-in sample; CPU-friendly, 300 iterations by default.
- Experimental learning/utility code, not a production product. No dedicated test suite or packaging.
- Main-monorepo Git state: `project.md#repository-state`. Do not treat the directory as a stable API.

## kaggle-llm (historical, removed)

- Removed: this directory no longer exists. It was an empty directory, not a project, experiment, or product.
- Do not recreate it as part of memory maintenance.

## Boundaries

- No individual outreach leads or PII.
- No source, test, configuration, or documentation changes from this memory file.
- Do not present a research recommendation or an unverified render as a production fact.
- Do not modify `shorts` narration or `outreach` lead data to make a memory claim true.
