"""Read-only live-model checks used immediately before a harvest."""

from __future__ import annotations

import argparse
import json
from typing import Any
from urllib.parse import urlsplit
from urllib.request import urlopen


def _loopback_url(value: str) -> str:
    host = (urlsplit(value).hostname or "").casefold()
    if host not in {"127.0.0.1", "::1", "localhost"}:
        raise ValueError("preflight endpoint must be loopback-local")
    return value.rstrip("/")


def _get_json(url: str) -> Any:
    with urlopen(url, timeout=10) as response:  # noqa: S310 - loopback validated by caller
        if response.status != 200:
            raise RuntimeError(f"{url} returned HTTP {response.status}")
        return json.loads(response.read())


def verify_harvest_endpoint(base_url: str, model: str) -> dict[str, object]:
    """Verify health, model identity, and detached LoRA state."""
    endpoint = _loopback_url(base_url)
    health = _get_json(f"{endpoint}/health")
    if not isinstance(health, dict) or health.get("status") != "ok":
        raise RuntimeError("production endpoint is not healthy")

    models = _get_json(f"{endpoint}/v1/models")
    if not isinstance(models, dict):
        raise RuntimeError("production endpoint returned an invalid model catalog")
    identifiers = {
        str(value)
        for collection in (models.get("data"), models.get("models"))
        if isinstance(collection, list)
        for item in collection
        if isinstance(item, dict)
        for value in (item.get("id"), item.get("name"), item.get("model"))
        if value
    }
    if model not in identifiers:
        raise RuntimeError(
            f"production model {model!r} is not served; available={sorted(identifiers)}"
        )

    adapters = _get_json(f"{endpoint}/lora-adapters")
    if not isinstance(adapters, list):
        raise RuntimeError("production endpoint returned an invalid LoRA state")
    active = [
        adapter
        for adapter in adapters
        if not isinstance(adapter, dict)
        or not isinstance(adapter.get("scale"), (int, float))
        or float(adapter["scale"]) != 0.0
    ]
    if active:
        raise RuntimeError("one or more LoRA adapters are active; scale zero is not confirmed")
    return {
        "endpoint": endpoint,
        "model": model,
        "health": "ok",
        "adapter_count": len(adapters),
        "scale_zero_confirmed": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify the live harvest model endpoint.")
    parser.add_argument("--url", required=True)
    parser.add_argument("--model", required=True)
    args = parser.parse_args(argv)
    print(json.dumps(verify_harvest_endpoint(args.url, args.model), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
