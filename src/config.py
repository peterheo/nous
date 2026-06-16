"""Centralized configuration loader."""

import os
from pathlib import Path
from typing import Any

import yaml


class Config:
    """Load and resolve configuration from config.yaml."""

    def __init__(self, path: str = "config.yaml"):
        self._path = Path(path)
        self._data: dict[str, Any] = {}
        self._load()

    def _load(self):
        with open(self._path) as f:
            self._data = yaml.safe_load(f)

    def _resolve(self, value: Any) -> Any:
        if isinstance(value, str):
            return os.path.expandvars(value)
        if isinstance(value, dict):
            return {k: self._resolve(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._resolve(item) for item in value]
        return value

    def get(self, dotted_key: str, default: Any = None) -> Any:
        """Get a config value using dot notation, e.g. 'models.reasoning.path'."""
        keys = dotted_key.split(".")
        val = self._data
        for key in keys:
            if isinstance(val, dict) and key in val:
                val = val[key]
            else:
                return default
        return self._resolve(val)

    def section(self, key: str) -> dict[str, Any]:
        """Get a full config section as a resolved dict."""
        val = self._data
        for k in key.split("."):
            if isinstance(val, dict) and k in val:
                val = val[k]
            else:
                return {}
        return self._resolve(val)

    @property
    def data(self) -> dict[str, Any]:
        return self._resolve(self._data)


# Global singleton
_config: Config | None = None


def get_config(path: str | None = None) -> Config:
    global _config
    if _config is None:
        _config = Config(path) if path else Config()
    return _config
