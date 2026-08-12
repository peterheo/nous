"""Make ``servers/`` importable, the way ``tests/contract/`` does.

The launcher under test is a standalone stdio script the harness spawns by
absolute path, not a package module. Only ``test_docling_launcher.py`` needs
this; the rest of the directory imports from ``harness``.
"""

from __future__ import annotations

import sys
from pathlib import Path

SERVERS = Path(__file__).resolve().parents[2] / "servers"

if str(SERVERS) not in sys.path:
    sys.path.insert(0, str(SERVERS))
