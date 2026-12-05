"""Repo and package names, read from the `repos.json` registry that the CI repo syncs."""

from __future__ import annotations

import json
import os
from pathlib import Path

_REGISTRY = json.loads((Path(__file__).parent.parent / "repos.json").read_text("utf-8"))
# shortcut: every `repos` entry counts as a tool, so a non-tool repo would join the
# default tools and telemetry. Filter entries once the registry lists one.
_REPOS: dict[str, str] = {
    entry["package"]: entry["repo"] for entry in _REGISTRY["repos"]
}
OWNER: str = _REGISTRY["owner"]
CI: str = _REGISTRY["ci"]
CI_REPO = f"{OWNER}/{CI}"
TOOLS = tuple(_REPOS)


def repo_url(package: str) -> str:
    """Return the GitHub URL of the repo that holds ``package``.

    Args:
        package: A ``TOOLS`` name.

    Returns:
        The repo's ``https://github.com/...`` URL.
    """
    return f"https://github.com/{OWNER}/{_REPOS[package]}"


def clone_url(package: str) -> str:
    """Return the URL a clone of ``package`` comes from, under ``LLM_PROMPTS_REPO_BASE`` when it is set, as in install.sh."""
    base = os.environ.get("LLM_PROMPTS_REPO_BASE", "").rstrip("/")
    return f"{base or f'https://github.com/{OWNER}'}/{_REPOS[package]}.git"


def ci_url() -> str:
    """Return the GitHub URL of the shared CI repo.

    Returns:
        The CI repo's ``https://github.com/...`` URL.
    """
    return f"https://github.com/{CI_REPO}"
