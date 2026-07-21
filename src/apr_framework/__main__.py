"""Enable ``python -m apr_framework ...`` as an entry point."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
