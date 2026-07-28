"""Make the bridges importable the way they run.

Each bridge under ``servers/`` is a standalone stdio script that imports its
shared helpers as top-level modules (``from http_bridge import ...``),
because that is how it is launched. Putting ``servers/`` on ``sys.path``
lets the contract tests import and call the tool functions directly, which
is the right level here: what is under test is request construction and
response normalization, not process spawning.
"""

from __future__ import annotations

import sys
from pathlib import Path

SERVERS = Path(__file__).resolve().parents[2] / "servers"

if str(SERVERS) not in sys.path:
    sys.path.insert(0, str(SERVERS))
