"""One module per graph phase. A node function is `async (state, deps) -> dict[str, Any]`,
decorated with `@node(name)`, and returns a `route` key. Nodes never import each other;
shared helpers live beside the node that owns them or in `state.py`."""
