from __future__ import annotations

from harness.cli import task as task_cli
from harness.config import Settings


class _Client:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None


def test_bare_nous_opens_interactive_shell(monkeypatch):
    opened: dict[str, object] = {}
    ui = object()

    monkeypatch.setattr(task_cli.sys, "argv", ["nous"])
    monkeypatch.setattr(task_cli, "load", lambda _path: Settings())
    monkeypatch.setattr(task_cli.httpx, "Client", lambda **_kwargs: _Client())
    monkeypatch.setattr(task_cli, "AgentUI", lambda *_args, **_kwargs: ui)
    monkeypatch.setattr(
        task_cli,
        "run_shell",
        lambda received, *, session_id=None: opened.update(
            {"ui": received, "session_id": session_id}
        ),
    )

    task_cli.main()

    assert opened == {"ui": ui, "session_id": None}
