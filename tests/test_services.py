import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from llm_prompts import tool_paths
from llm_prompts.benchmark.cell import audit
from llm_prompts.services import services

TELEMETRY_TS = (
    Path(__file__).parents[1]
    / "src/llm_prompts/prompts/pi/extensions/session-telemetry.ts"
)


@pytest.fixture(autouse=True)
def fake_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    for name in (
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
        "XDG_CACHE_HOME",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv(tool_paths.ROOT_ENV, raising=False)
    monkeypatch.setattr("llm_prompts.services.SYSTEMD_UNIT", tmp_path / "none.service")
    return tmp_path


def test_unit_is_the_system_unit_on_linux(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")

    assert services().memory_unit == tmp_path / "none.service"


def test_unit_is_the_launch_agent_on_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")

    assert services().memory_unit == (
        Path.home() / "Library" / "LaunchAgents" / "com.mcp-memory.plist"
    )


def test_databases_are_the_tool_data_dir_then_the_old_root_path() -> None:
    assert services().memory_databases == (
        Path.home() / ".local" / "share" / "mcp-memory" / "memory.db",
        tool_paths.root() / "mcp-memory" / "data" / "memory.db",
    )


def test_audit_reads_the_environment_of_the_system_unit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unit = tmp_path / "mcp-memory.service"
    unit.write_text("Environment=MCP_MEMORY_DB_PATH=/data/m.db MCP_MEMORY_PORT=1234\n")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr("llm_prompts.services.SYSTEMD_UNIT", unit)

    assert audit.live_memory() == (Path("/data/m.db"), 1234)


def test_audit_falls_back_to_the_existing_database() -> None:
    legacy = services().memory_databases[1]
    legacy.parent.mkdir(parents=True)
    legacy.touch()

    assert audit.live_memory()[0] == legacy


def test_audit_falls_back_to_the_shared_root_database() -> None:
    assert audit.live_memory()[0] == services().memory_databases[0]


@pytest.mark.real_io
@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize(
    "env",
    [
        {},
        {"XDG_DATA_HOME": "/xdg"},
        {"XDG_STATE_HOME": "/xdg-state"},
        {"LLM_PROMPTS_HOME": "/override"},
        {"LLM_PROMPTS_HOME": "~/under-home"},
        {"LLM_PROMPTS_HOME": "/override", "XDG_DATA_HOME": "/xdg"},
    ],
)
def test_pi_telemetry_spool_matches_tool_paths(
    env: dict[str, str], fake_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = TELEMETRY_TS.read_text()
    start = source.index("const spoolDir = ")
    spool_dir = source[start : source.index(";\n", start)].removeprefix("const ")
    script = (
        'const path = require("path"), os = require("os");'
        f"const {spool_dir}; process.stdout.write(spoolDir());"
    )
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    spool = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    ).stdout

    assert (
        Path(spool) == tool_paths.tool_dir("llm-prompts", "state") / "telemetry-spool"
    )
