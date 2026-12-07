# Engineering audit — 2026-12-06

Measured in this session on branch `feat/histyt-refinement` (HEAD `ba98c4f`),
with `origin/main` (`94ffbc8`) audited separately from a `git archive` in
`D:\tmp\main-audit`. Dirty tree backed up to `D:\tmp\audit-20261206` before any
work; no pre-existing uncommitted file was modified. Test counts below are this
session's runs, not citations from memory files. `.agents/evidence/verification.json`
(measured 2026-10-27, Linux) is stale on this branch: `tools/evidence/check.py`
reports 5 problems (branch `AGENTS.md` edits after the measured commits, plus
uncommitted mini-llm/ai-token-tracker changes). It was not regenerated: evidence
must not be re-measured over another session's dirty tree.

## Portfolio map

Products are independent: a scan found no cross-product Python imports. The only
justified integration is at tooling level (root runner, CI, evidence), not code.

| Product | Stack | Measured this session | Maturity |
|---|---|---|---|
| `agentops/` | Python, SQLite, PySide6 GUI | 1083 OK, 10 skipped (220s) | Active; largest product (~49k LOC) |
| `universal-game-agent/` | Python, PyTorch, Gymnasium | 511 OK, 1 skipped | Research (RL Pong, toy + Windows external path) |
| `ai-token-tracker/` | Python, SQLite, PySide6 | 128 OK | Active |
| `qr-generator/` | Expo 57, React Native, TypeScript | Jest 188 OK; typecheck/lint red locally (see findings) | Pre-release; diverged public copy exists |
| `history-yt/` (histyt) | Python, FFmpeg, Pillow | pytest 90 OK | Active |
| `youtube-niche-scan/` | Python stdlib | pytest 44 OK | Active research tool |
| `tiktok-slop-factory/` | Python, FFmpeg | pytest 251 OK (377s, real renders) | Experimental |
| `small-projects/mini-llm/` | PyTorch from scratch | 332 OK, 4 skipped — after fix below; died silently before it | Active learning/research |
| `small-projects/privacy_audit_tool/` | Python stdlib, Windows | 13 OK | Active utility |
| `small-projects/r-agi/` | Python + React web + Qt clients | branch: 828 passed, 3 failed (docs-truth, caused by other session's uncommitted `core/archive.py` not yet in generated `SYMBOL_INDEX`); main archive: 252 passed, 2 setup errors (fixture, below) | Active on this branch (2.0); main has the earlier 1.0 |
| `small-model-fleet/` | Python, PyTorch, Kaggle kernels | `pytest tests -q` crashes at collection on both trees; script tests pass when run directly (verified on main: harness+report) | Research; branch and main versions have diverged |
| `small-projects/tinyllm.py`, `verytinyllm/` | PyTorch single-file | no tests | Experiments |
| `rojo/ride-a-noob/` | Lua/Luau, Rojo/Rokit | nested repo clean and synced with its origin; foundation only | Early skeleton in a separate repo |
| `tools/evidence/`, `tools/obsidian-sync/` | Python/PowerShell | evidence tests: 44 passed, 2 failed (tripwires asserting committed evidence is current — red by design in any dirty tree) | Active internal tooling |

## Ranked problems

1. **Divergent duplicate evolution (P0).** This branch is 40 ahead / 188 behind
   `origin/main` and is misnamed: `feat/histyt-refinement` actually carries
   r-agi 2.0 (259 files vs main's r-agi 1.0 at 75 files), the memory resync, and
   an expanded small-model-fleet (main has a trimmed 39-file version). Main has
   188 commits this branch lacks (agentops/UGA/mini-llm work, `PROJECTS.md` +
   `project-index.json`, ruff fixes). Merging will collide in r-agi and
   small-model-fleet. Decide which line is canonical per product before merging.
2. **No CI for four products (P0).** Both trees have the same 9 workflows; there
   is none for history-yt, r-agi, small-model-fleet, or youtube-niche-scan.
   That is how findings 3 and 4 shipped uncaught.
3. **r-agi fixture lost to .gitignore (P0, fixed here).** `data/` unanchored in
   `small-projects/r-agi/.gitignore` matched `tests/data/`, so
   `tests/data/knowledge_eval.json` was never committed and
   `test_knowledge_eval` errored at setup on every fresh clone (reproduced on
   the main archive: 252 passed, 2 errors). Fixed by negating `tests/data/` and
   tracking the fixture; `test_knowledge_eval.py` now passes (4 tests).
4. **small-model-fleet documented test command is false (P1, runner registered;
   conversion deferred).** Both trees' test files are script-style harnesses
   that call `sys.exit` at import, so `pytest tests -q` (claimed in main's
   PROJECTS.md catalog) dies at collection with INTERNALERROR and runs nothing.
   The scripts themselves pass when run directly. This branch has a canonical
   subprocess runner (`tools/run_local_tests.py`); main does not. `tasks.py`
   now registers that runner for this branch. Porting the runner (or converting
   scripts to real pytest tests) on main remains open.
5. **mini-llm silent suite death on Windows (P1, fixed here at the pipeline
   seam; root fix for owner).** `src/evaluate.py` prints generated samples that
   can contain U+FFFD; on a cp1252-locale host that raises UnicodeEncodeError,
   `kaggle/run_recipe.py` turns it into SystemExit, and raised inside
   `setUpClass` it kills unittest with exit 1 and no summary (reproduced
   deterministically). Fixed by forcing `PYTHONIOENCODING=utf-8` for recipe
   subprocesses in `run_logged`; full suite now completes (332 OK, 4 skipped).
   Direct CLI use of `evaluate.py --samples` on cp1252 hosts still needs the
   same hardening inside `evaluate.py` — that file has another session's
   uncommitted changes, so it was left to its owner.
6. **Discoverability drift (P1, tasks.py fixed here).** Root `tasks.py`
   registered only 6 products. It now also registers history-yt,
   youtube-niche-scan, r-agi, and small-model-fleet (verified: `tasks.py list`,
   and `tasks.py test youtube-niche-scan` green). Still stale elsewhere:
   root `README.md` omits histyt/niche/r-agi/small-model-fleet;
   `.agents/AGENTS.md` omits r-agi/small-model-fleet/niche and wrongly says
   ride-a-noob has no local instruction file (it has `AGENTS.md`);
   `mini-llm/AGENTS.md` says "six Python products" and lists five;
   main's `PROJECTS.md`/`project-index.json` omit r-agi entirely.
   `tasks.py` is identical on main, so that commit cherry-picks cleanly.
7. **QR local environment stale (P2, not a code bug).** `npm run typecheck` and
   `npm run lint` fail locally on `expo-store-review` — declared in
   `package.json` (~57.0.3) and present in `package-lock.json` on both trees,
   but missing from local `node_modules`. `npm ci` should restore it; CI
   (which runs `npm ci`) is unaffected. Jest passes (188).
8. **Branch-only ruff debt (P2).** `ruff check .` here: 401 errors (mostly
   small-model-fleet 312, history-youtube-research artifacts 69). Verified:
   origin/main is ruff-clean in a fresh archive. Most of this debt should die
   or be excluded with the divergent lines, not be fixed in place.
9. **Tracked bloat and scratch accumulation (P2).** Tracked: 20MB
   `small-model-fleet/docs/SMF_PHASE12_INSPECTION_SAMPLE.json`, 5MB UI-pack zip
   under `.agents/outputs/ride-a-noob/` (this branch), research screenshots,
   r-agi `web/dist/` build output. Ignored but never cleaned:
   `.agents/tmp-tests/` holds ~140 stale scratch checkouts (51MB) left by
   agentops/evidence tests. Root scratch files (`debug_test.py`, APK,
   `freebuff-chat-*.md`) are gitignored locals, not tracked pollution.
10. **Evidence tripwire friction (P2).** Two `tools/evidence` tests assert the
    committed evidence is current against the live tree, so the suite is red
    for any in-progress work until evidence is regenerated — locally useless
    as a health signal mid-change (CI on a clean checkout is the real gate).
    Consider skipping those two when the tree is dirty, keeping `check.py`
    itself strict in CI.

Security posture: no real secrets found (pattern scan hits are labeled fakes in
tests, e.g. `AKIAFAKEFAKEFAKE1234`, `AKIAIOSFODNN7EXAMPLE`); no tracked `.env`
(only `.example`); `rojo/Rokit/` (per-machine auth) is ignored.

## Fixes applied in this audit (each its own commit)

- `tasks.py`: register history-yt, youtube-niche-scan, r-agi, small-model-fleet
  (+ aliases). Verified with `list`, a green niche-scan run through it, ruff
  check + format check on the file.
- `small-projects/r-agi/.gitignore` + tracked `tests/data/knowledge_eval.json`:
  fresh-clone suite error fixed (4 tests pass).
- `small-projects/mini-llm/kaggle/run_recipe.py`: `PYTHONIOENCODING=utf-8` for
  recipe subprocesses; `test_kaggle_recipe` (18) pass and full mini-llm suite
  completes (332 OK, 4 skipped) where it previously died with no summary.

Not touched: the other session's uncommitted files (r-agi archive feature,
mini-llm `src/evaluate|generate|train.py`, ai-token-tracker test), branch
merge/rebase, evidence regeneration, any push.

## Recommended execution order

1. Decide canonical line per product (r-agi, small-model-fleet) and reconcile
   the branch — everything else is cheaper after that decision.
2. Add CI workflows for history-yt, r-agi, small-model-fleet,
   youtube-niche-scan mirroring existing patterns (pytest install steps differ
   per product; smf needs the runner question settled first).
3. Port the smf subprocess runner to main (or convert its scripts to pytest
   tests), and fix PROJECTS.md/catalog claims to match the real command.
4. Owner-side: harden `evaluate.py` stdout encoding; convert the mini-llm
   `setUpClass` SystemExit path so failures report instead of killing the run.
5. Docs sweep: root README table, `.agents/AGENTS.md` product list,
   `mini-llm/AGENTS.md` count, main catalog r-agi entry.
6. Hygiene: decide on tracked bloat (20MB sample, dist zip, web/dist);
   add cleanup of `.agents/tmp-tests/` to the producing tests or a periodic
   sweep; run `npm ci` in qr-generator locally.
7. Once the tree is clean at a commit, regenerate evidence per measured
   product and commit it as its own change.

## Post-reconciliation update (2026-12-07)

Waves 1–3 are merged into `origin/main` (tip `9791db7`) via PRs #108–#113, in
dependency order: ai-token hermeticity test (#108), mini-llm sync incl. the
cp1252 printing fix and the setUpClass SystemExit conversion (#110), histyt
archive-providers port keeping main's research tree (#109), r-agi 2.0 +
archive/trash backend with regenerated docs indexes and LF-pinned hashed
datasets (#113), small-model-fleet reconcile excluding `results/`,
`artifacts/` and the 20MB sample (#111), and the `tasks.py` registry (#112,
merged last because its smf entry needs the runner from #111). Measured on
the integration base before merging: mini-llm 335 OK, r-agi 831 passed,
histyt 90 passed, smf 18/18 harness scripts, ai-token 128 OK.

Items 2, 3, 5 and 6 above are addressed by the follow-up branch
`chore/ci-docs-agents-sync`: the four missing workflows
(`history-yt.yml`, `youtube-niche-scan.yml`, `r-agi.yml`,
`small-model-fleet.yml`; 13 workflow files total, all YAML-valid), README /
PROJECTS.md / project-index.json / AGENTS.md sync, this memory resync, and
the `.agents/tmp-tests/` leak fix. Item 7 (evidence regeneration) is
deliberately still open: records at `e80755e` are stale for mini-llm and
ai-token-tracker after the merges and must be regenerated in the measurement
environment, not from a dirty Windows tree. `RideANoob_UI_Pack.zip` is backed
up at `D:\tmp\RideANoob_UI_Pack.zip` and remains uncommitted.
