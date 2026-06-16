"""Graph-to-Text Compression - Phase 3 component."""

from __future__ import annotations


def compress_graph(edges: list[dict], max_edges: int = 10) -> str:
    """Convert graph edges to compact inline string format.

    Format: User->prefers->Python(0.9); User->uses->AWS(0.85)
    """
    sorted_edges = sorted(edges, key=lambda e: e.get("weight", 0), reverse=True)[:max_edges]
    parts = []
    for edge in sorted_edges:
        parts.append(f"{edge['from']}->{edge['relation']}->{edge['to']}({edge.get('weight', 1.0):.2f})")
    return "[GRAPH] " + "; ".join(parts) if parts else ""
