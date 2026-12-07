"""Local HTTP bridge between the web client and the R-AGI core.

The bridge is a presentation adapter and nothing else: every route maps onto an
existing core call (``Brain``, ``Database``, ``DocumentReader``, ``CodeintelService``).
If a page needs behaviour the desktop pages also need, that behaviour belongs in
``features/`` or ``core/``, not here.
"""

from __future__ import annotations

from bridge.core_api import ApiError, Core

__all__ = ["ApiError", "Core"]
