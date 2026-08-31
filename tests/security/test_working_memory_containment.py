"""Working memory import confinement.

`harness/store/working_memory.py`'s module docstring: this table holds
working knowledge, never durable facts, and nothing written here may ever
reach the `memories` table. Two invariants follow: the store module is
touched only through its closed set of owning callers, and none of them can
reach the durable-memory write path directly.

The owning set is `harness/memory/working.py` (capture and search) plus the
two direct callers that need narrow store operations the capture/search API
does not expose: `harness/jobs/handlers.py` (retention sweep, embedding
write-back) and `harness/agent/nodes/retrieval.py` (recency read for context
assembly). Confinement here means this set is closed, not that it is a
single file.
"""

from __future__ import annotations

import ast
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[2] / "harness"

OWNERS = {
    "harness/store/working_memory.py",
    "harness/memory/working.py",
    "harness/jobs/handlers.py",
    "harness/agent/nodes/retrieval.py",
}

# Only these two modules embed the store's own logic and are held to the
# stricter "never touches `memories`" rule below.
CORE_OWNERS = {"harness/store/working_memory.py", "harness/memory/working.py"}

FORBIDDEN = {"harness.store.memories", "harness.memory.extraction"}


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module)
            # `from harness.store import working_memory` names the package,
            # not the submodule; record the resolved submodule too.
            for alias in node.names:
                modules.add(f"{node.module}.{alias.name}")
    return modules


def test_no_external_imports_of_working_memory_store():
    offenders = []
    for path in sorted(HARNESS.rglob("*.py")):
        relative = str(path.relative_to(HARNESS.parent))
        if relative in OWNERS:
            continue
        modules = imported_modules(path)
        if "harness.store.working_memory" in modules:
            offenders.append(relative)

    assert offenders == [], (
        f"working_memory store imported outside its owners: {offenders}"
    )


def test_working_memory_never_imports_memories():
    offenders = []
    for relative in CORE_OWNERS:
        path = HARNESS.parent / relative
        modules = imported_modules(path)
        hit = modules & FORBIDDEN
        if hit:
            offenders.append((relative, sorted(hit)))

    assert offenders == [], f"working memory imports the durable-memory path: {offenders}"
