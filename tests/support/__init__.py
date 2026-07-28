"""Shared test helpers.

Not collected by pytest (``python_files = ["test_*.py"]``). Everything here
fakes something the project does *not* own — the model, the clock, the
network, a provider, the OS process boundary. Nothing here fakes the store,
the router, the context assembler, the gateway, the scheduler, or the
worker; those always run for real. See ``tests/CLAUDE.md``.
"""
