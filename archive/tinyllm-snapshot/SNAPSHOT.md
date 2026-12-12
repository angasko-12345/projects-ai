# tinyllm snapshot (archived)

Archived 2026-12-12 from base `75e64c8` (`chore/phase2-extract-and-consolidate`).

This directory is a snapshot, not a live product. It contains the two
character-level GPT learning demos that formerly lived directly under
`small-projects/`:

- `tinyllm.py` — the earlier single-file form.
- `verytinyllm/` — the same exercise as a small directory (`tiny_llm.py`,
  `input.txt`, `README.md`).

The two are near-duplicates (a 3+/6− line diff between `tinyllm.py` and
`verytinyllm/tiny_llm.py`), untested, and were learning demos rather than
maintained products.

Superseded by `small-projects/mini-llm/`, the maintained, tested
from-scratch GPT implementation. `small-model-fleet/` is a separate stack
and is kept live; it is not part of this snapshot.

The files were moved verbatim with `git mv` and were not reformatted:
both Python files already pass `ruff format --check`.
