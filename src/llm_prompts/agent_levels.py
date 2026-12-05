"""Generic brain levels of agent roles, uncoupled from model names."""

from __future__ import annotations

from collections.abc import Container

BRAIN_LEVELS = {"low": "haiku-medium", "mid": "sonnet-medium", "deep": "opus-high"}
"""The ``<model>-<effort>`` variant each ``<role>-<level>`` alias copies."""


def levels_of(variants: Container[str]) -> list[tuple[str, str]]:
    """List the brain levels a role has, given its ``<model>-<effort>`` variants.

    Args:
        variants: The role's variant tokens.

    Returns:
        ``(level, variant token)`` pairs, in level order.
    """
    return [
        (level, token) for level, token in BRAIN_LEVELS.items() if token in variants
    ]
