"""Entry point for ``python -m agent_bridge``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())

__all__ = ["main"]
