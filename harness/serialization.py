"""Small dependency-free serialization primitives shared by the harness."""

from __future__ import annotations

import json


def canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
