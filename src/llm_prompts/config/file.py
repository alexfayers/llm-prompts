"""The llm-prompts config file location and parser."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from .. import home


def config_path() -> Path:
    """Return the path of the llm-prompts config file."""
    return home.config_dir() / "config.toml"


def load_config(path: Path) -> dict[str, Any]:
    """Return the parsed config file at ``path``, or an empty dict when it does not exist.

    Raises:
        tomllib.TOMLDecodeError: If the file is not valid TOML.
    """
    if not path.exists():
        return {}
    config: dict[str, Any] = tomllib.loads(path.read_text(encoding="utf-8"))
    return config
