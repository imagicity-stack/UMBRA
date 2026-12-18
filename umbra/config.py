"""Loads config.toml and resolves paths relative to the project folder."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class Config(dict):
    """A dict with attribute access for sections: cfg.memory["minutes"]."""

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


# Secrets live in a .env file (never committed), not in config.toml.
ENV_KEYS = {
    "UMBRA_TELEGRAM_TOKEN": ("alerts", "telegram_token"),
    "UMBRA_RESPONDER_CHAT_ID": ("alerts", "responder_chat_id"),
    "UMBRA_SECOND_CHAT_ID": ("alerts", "second_chat_id"),
}


def _read_env(path: Path) -> dict:
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def load(path: str | Path | None = None) -> Config:
    path = Path(path) if path else ROOT / "config.toml"
    with open(path, "rb") as fh:
        data = tomllib.load(fh)
    env = {**_read_env(ROOT / ".env"), **{k: v for k, v in os.environ.items() if k in ENV_KEYS}}
    for key, (section, field) in ENV_KEYS.items():
        if env.get(key):
            data.setdefault(section, {})[field] = env[key]
    return Config(data)


def resolve(p: str | Path) -> Path:
    """Paths in the config are relative to the project root."""
    p = Path(p)
    return p if p.is_absolute() else ROOT / p
