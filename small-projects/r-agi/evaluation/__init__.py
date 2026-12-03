"""Evaluation infrastructure for R-AGI (P0).

Layout and rules come from `docs/plans/R-AGI-2.0-IMPLEMENTATION-PLAN.md` §7:

* :mod:`evaluation.metrics` - pure metric helpers, no I/O.
* :mod:`evaluation.report` - reproducibility record (git, environment, dataset
  hashes) and JSON/Markdown output.
* :mod:`evaluation.runner` - functional suites, gates, baseline comparison.
* :mod:`evaluation.benchmark` - latency/throughput, reported separately.

This package imports the application; nothing in the application imports this
package (`tests/test_import_graph.py` enforces that).
"""

from __future__ import annotations

__all__ = ["datasets", "metrics", "report", "runner"]
