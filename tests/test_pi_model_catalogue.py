"""Tests for listing pi's models from inside a memory-capped hook."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

_HOOK_DATA_BYTES = 640 * 1024 * 1024

_FAKE_PI = f"""#!{sys.executable}
import resource, sys
from pathlib import Path
with Path(__file__).with_name("calls").open("a") as calls:
    calls.write("x")
data = resource.getrlimit(resource.RLIMIT_DATA)
if data[0] != data[1] or resource.getrlimit(resource.RLIMIT_CORE) != (0, 0):
    sys.exit(134)
print("provider model")
print("acme opus-5")
"""

_CALLER = f"""
import contextlib, json, resource
# macOS can reject a finite RLIMIT_DATA, so cline-hooks runs the hook uncapped there.
with contextlib.suppress(ValueError):
    resource.setrlimit(
        resource.RLIMIT_DATA,
        ({_HOOK_DATA_BYTES}, resource.getrlimit(resource.RLIMIT_DATA)[1]),
    )
from llm_prompts.pi_models import catalogue
print(json.dumps([catalogue(), catalogue()]))
"""


@pytest.mark.real_io
def test_pi_lists_models_once_without_the_hook_memory_cap(tmp_path: Path) -> None:
    pi = tmp_path / "pi"
    pi.write_text(_FAKE_PI)
    pi.chmod(0o755)

    result = subprocess.run(
        [sys.executable, "-c", _CALLER],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin", "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        check=True,
    )

    expected = {"acme/opus-5": "acme/opus-5"}
    assert json.loads(result.stdout) == [expected, expected]
    assert (tmp_path / "calls").read_text() == "x"
