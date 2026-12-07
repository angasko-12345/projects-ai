# R-AGI 2.0 execution status

This records what the approved 2.0 plan changed, what was measured, and what was
deliberately left out. Anything not listed here was not attempted.

## Delivered

| Slice | Change | Evidence |
| --- | --- | --- |
| Bridge hardening | Host must be loopback at the listening port, Origin must match it exactly, cookie set only after both pass, CSP/frame/COOP headers | `tests/test_bridge_api.py` (39 cases) |
| Chat concurrency and reasoning | Per-conversation abort controller, stale replies dropped, autoscroll only near the bottom, `Why?` panel over persisted sources/steps/support | `web/src/pages/ChatPage.tsx`, `tests/test_message_provenance.py` |
| Mathematics | Tokenizer + request classifier (`engines/math_notation.py`), typed dispatch, inequalities, systems, limits, definite integrals, domains/ranges, number theory, statistics, matrices, substitution, comparison, approximation; capability inventory | `tests/test_math.py`, `tests/test_math_v2.py` (175 cases across both), `evaluation/datasets/math_v2.jsonl` (62 cases) |
| Inference | Goal-directed backward proofs with depth/step bounds and the no-self-proof guard; contradictory facts refuse a comparison; knowledge metrics | `tests/test_logic.py`, `evaluation/datasets/logic.jsonl` (9 cases) |
| Documents | DOCX (WordprocessingML from the zip) and HTML ingestion, rename, 12,000-character paged preview, Markdown transcript export, stacked narrow layout | `tests/test_document_formats.py`, web build |

## Measurements

- `python -m pytest -q`: **786 passed** after the final slice.
- `python -m ruff check .` and `compileall`: clean.
- `python -m evaluation.runner --suite math,math_v2 --check`: correctness 1.0,
  unsafe accepted 0, on 22 + 62 cases.
- `python -m evaluation.runner --suite logic --check`: answer correctness 1.0 on
  9 cases, with 426 facts, 25 derivations, 0 contradictions reported.
- `python -m scripts.docs_index --check`: generated index up to date.
- `bun run build`: `tsc --noEmit` and Vite production build succeed; `web/dist`
  is committed.

## Deferred, with reasons

- **Qt settings parity was not audited.** The Qt settings screen reads and writes
  the same `config.DEFAULT_SETTINGS` map and resets from it, but no side-by-side
  comparison of every control was done, so parity is unproven rather than
  claimed. Adding controls without that audit would have been guesswork.
- **Qt document parity** (rename, paged preview, export) is web-only for now. The
  Qt document page still imports, searches, summarises, activates and deletes.
- **Graph visualisation** of the knowledge graph was not built: the existing
  topic/edge views answer the questions the graph is used for, and a canvas
  would add a large surface with no evaluation behind it.
- **Full topic authoring** in the UI was not built; topics remain curated files
  plus the existing knowledge packs.
- **OCR** was not added. Scanned PDFs still refuse with an explanation, and DOCX
  text is read only when the file carries real text.

## Not verified

The web client was built but not opened: no page was clicked through, no upload,
rename, pager or export was exercised in a browser, and the bridge was not
started for a live session. Those behaviours are covered only by the API-level
tests and the type-checked build.
