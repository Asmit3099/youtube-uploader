#!/usr/bin/env python3
"""Entry point kept at this path so existing Claude registrations keep working.

The server itself lives in src/social_uploader/mcp_server.py.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from social_uploader.mcp_server import main  # noqa: E402

if __name__ == "__main__":
    main()
