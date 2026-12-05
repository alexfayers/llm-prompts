"""Tests for the context-dedupe saving in pi session telemetry."""

from __future__ import annotations

import pytest

from llm_prompts.common.telemetry import session_event

SESSION = {
    "role": "main",
    "model": "acme-proxy/claude-opus-4-1",
    "calls": 1,
    "cost": 0.1,
    "context": 1000,
    "peak": 1000,
    "cacheRead": 0,
    "compactions": 0,
    "wallMs": 1000,
}


@pytest.mark.parametrize(("saved", "sent"), [({"dedupeChars": 1200}, 1200), ({}, 0)])
def test_a_pi_session_sends_the_chars_context_dedupe_saved(
    saved: dict[str, int], sent: int
) -> None:
    properties = session_event({**SESSION, **saved})["properties"]

    assert properties["dedupe_saved_chars"] == sent
