"""Interactive chat REPL against the harness API."""

from __future__ import annotations

import argparse
import sys

import httpx

from harness.cli.history import PromptHistory, default_history_file
from harness.config import load


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat with the local assistant.")
    parser.add_argument("--config", default="config.toml", help="path to config.toml")
    args = parser.parse_args()

    settings = load(args.config)
    headers = {}
    if settings.server.bearer_token:
        headers["Authorization"] = f"Bearer {settings.server.bearer_token}"

    history = PromptHistory(default_history_file())
    if history.available and sys.stdin.isatty():
        history.load()
    session_id: str | None = None
    base_url = f"http://{settings.server.host}:{settings.server.port}"
    with httpx.Client(base_url=base_url, headers=headers, timeout=settings.llm.timeout_s) as client:
        print(f"connected to {base_url} — empty line or Ctrl-D to quit")
        while True:
            before = history.length()
            try:
                message = input("you> ")
            except (EOFError, KeyboardInterrupt):
                print()
                return
            history.reconcile(before, message, record=True)
            if not message.strip():
                return
            try:
                response = client.post("/chat", json={"session_id": session_id, "message": message})
            except httpx.HTTPError as error:
                print(f"[error] {error}")
                continue
            if response.status_code != 200:
                print(f"[error] HTTP {response.status_code}: {response.text}")
                continue
            body = response.json()
            session_id = body["session_id"]
            print(f"assistant> {body['response']}")


if __name__ == "__main__":
    main()
