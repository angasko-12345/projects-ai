"""Worker adapters beyond local CLIs (web/assistant bridges)."""

from .web_bridge import (
    AUTH_EXPIRED,
    APPROVAL_REQUIRED,
    RATE_LIMITED,
    SELECTOR_BROKEN,
    WebBridgeAdapter,
)

__all__ = [
    "AUTH_EXPIRED",
    "APPROVAL_REQUIRED",
    "RATE_LIMITED",
    "SELECTOR_BROKEN",
    "WebBridgeAdapter",
]
