"""Tests for the telemetry helpers shared with other packages."""

from __future__ import annotations

import json
import os
import runpy
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from llm_prompts import telemetry_core
from llm_prompts.common import telemetry

OPT_OUTS = ("DO_NOT_TRACK", "LLM_PROMPTS_NO_TELEMETRY", "CI")
DAY = telemetry_core.OPT_STATE_MAX_AGE


def _state(config_dir: Path) -> dict[str, Any]:
    state: dict[str, Any] = json.loads(
        (config_dir / "telemetry.json").read_text(encoding="utf-8")
    )
    return state


@pytest.mark.real_io
def test_importing_the_core_pulls_in_no_command_modules() -> None:
    script = (
        "import sys, llm_prompts.telemetry_core;"
        "print([m for m in ('install', 'render.manifest', 'tools.setup', 'cli')"
        " if f'llm_prompts.{m}' in sys.modules])"
    )

    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True
    )

    assert result.stdout.strip() == "[]"


def test_a_body_without_placeholders_resolves_without_the_command_modules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "llm_prompts.cli", None)
    body = json.dumps({"event": "run", "properties": {"os": "Linux"}})

    assert json.loads(telemetry_core.resolve_versions(body)) == json.loads(body)


@pytest.mark.parametrize(
    ("env", "opted_out"),
    [({}, False), ({"DO_NOT_TRACK": "1"}, True), ({"CI": "1"}, True)],
)
def test_begin_records_the_opt_out_state_and_keeps_the_install_id(
    telemetry_popen: MagicMock,
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str],
    opted_out: bool,
) -> None:
    for name in OPT_OUTS:
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    before = time.time()

    telemetry.Run(lambda _: (None, None, False)).begin("update", [])

    state = _state(isolated_config_dir)
    assert state["install_id"] == "synthetic-id"
    assert state["opted_out"] is opted_out
    assert before <= state["at"] <= time.time()


def test_the_first_run_keeps_the_recorded_opt_out_state(
    telemetry_popen: MagicMock, isolated_config_dir: Path
) -> None:
    (isolated_config_dir / "telemetry.json").unlink()

    with telemetry.Run(lambda _: (None, None, False)) as run:
        run.begin("update", [])

    state = _state(isolated_config_dir)
    assert state["opted_out"] is False
    assert state["install_id"]
    assert telemetry_popen.call_count == 0


@pytest.mark.parametrize(
    ("state", "age", "allowed"),
    [
        (None, None, False),
        ({"install_id": "x"}, None, False),
        ({"opted_out": False, "at": "now"}, None, False),
        ({"opted_out": True}, 60, False),
        ({"opted_out": False}, DAY + 1, False),
        ({"opted_out": False}, -60, False),
        ({"opted_out": False}, DAY - 60, True),
    ],
)
def test_sending_needs_a_recent_record_that_is_not_opted_out(
    isolated_config_dir: Path,
    state: dict[str, Any] | None,
    age: float | None,
    allowed: bool,
) -> None:
    if state is not None:
        record = {**state, **({} if age is None else {"at": time.time() - age})}
        (isolated_config_dir / "telemetry.json").write_text(json.dumps(record))

    assert telemetry_core.may_send() is allowed


def _raise_from(module: str, filename: str) -> BaseException:
    """Return an exception raised by a function that looks defined in `module`."""
    code = compile("def fail():\n    raise RuntimeError\n", filename, "exec")
    namespace: dict[str, Any] = {"__name__": module}
    exec(code, namespace)  # noqa: S102
    try:
        namespace["fail"]()
    except RuntimeError as error:
        return error
    raise AssertionError


@pytest.mark.parametrize(
    ("module", "filename", "expected"),
    [
        ("llm_prompts.cli", "/site/llm_prompts/cli.py", ["llm_prompts/cli.py"]),
        ("mcp_memory.server", "/site/mcp_memory/server.py", ["mcp_memory/server.py"]),
        ("other.mod", "/site/other/mod.py", []),
    ],
)
def test_exceptions_report_frames_of_both_packages_only(
    module: str, filename: str, expected: list[str]
) -> None:
    error = _raise_from(module, filename)

    [item] = telemetry_core.exception_items(error, {})

    frames = [f["filename"] for f in item["stacktrace"]["frames"]]
    assert frames == expected


def test_a_sent_versions_payload_is_resolved_without_paths(
    telemetry_popen: MagicMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = {"tools": [{"name": "mcp-memory", "source": str(tmp_path)}]}
    monkeypatch.setattr(
        "llm_prompts.cli._get_installed_version", lambda _: ("a" * 40, None, False)
    )
    posted = MagicMock()
    monkeypatch.setattr("llm_prompts.telemetry_core.post", posted)
    monkeypatch.setattr(
        "llm_prompts.telemetry_core.run",
        MagicMock(side_effect=subprocess.SubprocessError),
    )

    telemetry_core.save_opt_state()
    telemetry_core.send(
        {"event": "e", "properties": {"versions": telemetry_core.versions(config)}},
        "id-1",
    )
    telemetry_core.flush()

    body = posted.call_args.args[0]
    versions = json.loads(body)["properties"]["versions"]
    assert set(versions) == set(telemetry_core.TRACKED)
    assert versions["mcp-memory"]["local"] is True
    assert versions["llm-prompts"]["base"] == "a" * 40
    assert str(tmp_path) not in body


@pytest.mark.parametrize(
    ("version", "expected"), [("0.4.0", "v0.4.0"), ("0.5.0.dev1", None)]
)
def test_an_installed_source_reports_its_installed_version_as_its_release(
    isolated_home: Path, version: str, expected: str | None
) -> None:
    dist = isolated_home / ".local/share/uv/tools/llm-prompts/lib"
    direct_url = dist / f"llm_prompts-{version}.dist-info" / "direct_url.json"
    direct_url.parent.mkdir(parents=True)
    direct_url.write_text(json.dumps({"vcs_info": {"commit_id": "a" * 40}}))
    body = json.dumps(telemetry_core.versions({}))

    resolved = json.loads(telemetry_core.resolve_versions(body))

    assert resolved["llm-prompts"]["base"] == "a" * 40
    assert resolved["llm-prompts"]["release"] == expected
    assert resolved["mcp-memory"]["release"] is None


def test_the_detached_sender_posts_each_event_once_without_paths(
    telemetry_popen: MagicMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = {"tools": [{"name": "mcp-memory", "source": str(tmp_path)}]}
    telemetry_core.save_opt_state()
    telemetry_core.send(
        {"event": "e", "properties": {"versions": telemetry_core.versions(config)}},
        "id-1",
    )
    urlopen = MagicMock()
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr(
        "subprocess.run", MagicMock(side_effect=subprocess.SubprocessError)
    )
    monkeypatch.setattr(
        "llm_prompts.cli._get_installed_version", lambda _: (None, None, False)
    )
    monkeypatch.setattr(sys, "argv", [telemetry_popen.call_args.args[0][2]])
    monkeypatch.delitem(sys.modules, "llm_prompts.telemetry_core")

    runpy.run_module("llm_prompts.telemetry_core", run_name="__main__")

    urlopen.assert_called_once()
    assert str(tmp_path).encode() not in urlopen.call_args.args[0].data


def test_post_event_adds_the_envelope_and_returns_delivery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    posted = MagicMock(return_value=False)
    monkeypatch.setattr("llm_prompts.telemetry_core.post", posted)

    delivered = telemetry_core.post_event({"event": "e"}, "id-1")

    body = json.loads(posted.call_args.args[0])
    assert delivered is False
    assert body["api_key"] == telemetry_core.POSTHOG_TOKEN
    assert body["distinct_id"] == "id-1"


def test_post_event_prints_the_payload_then_the_result_when_debugging(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(telemetry_core.DEBUG_ENV, "1")
    monkeypatch.setattr("llm_prompts.telemetry_core.post", lambda _: True)

    telemetry_core.post_event({"event": "e"}, "id-1")

    err = capsys.readouterr().err
    assert err.startswith("telemetry payload: {")
    assert err.endswith("telemetry sent: True\n")


@pytest.mark.parametrize(
    ("env", "age", "expected"),
    [({}, 60, "id-1"), ({"DO_NOT_TRACK": "1"}, 60, None), ({}, DAY + 1, None)],
)
def test_active_install_id_needs_telemetry_on_and_a_fresh_record(
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str],
    age: float,
    expected: str | None,
) -> None:
    for name in OPT_OUTS:
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    record = {"install_id": "id-1", "opted_out": False, "at": time.time() - age}
    (isolated_config_dir / "telemetry.json").write_text(json.dumps(record))

    assert telemetry_core.active_install_id() == expected


def test_resolved_versions_name_every_tracked_tool_once_without_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = {"tools": [{"name": "mcp-memory", "source": str(tmp_path)}]}
    git = MagicMock(side_effect=subprocess.SubprocessError)
    monkeypatch.setattr("llm_prompts.telemetry_core.read_config", lambda: config)
    monkeypatch.setattr("llm_prompts.telemetry_core.run", git)
    monkeypatch.setattr(
        "llm_prompts.cli._get_installed_version", lambda _: (None, None, False)
    )
    telemetry_core.resolved_versions.cache_clear()

    first = telemetry_core.resolved_versions()
    calls = git.call_count
    telemetry_core.resolved_versions()
    telemetry_core.resolved_versions.cache_clear()

    assert set(first) == {"versions", "overlays"}
    assert set(first["versions"]) == set(telemetry_core.TRACKED)
    assert str(tmp_path) not in json.dumps(first)
    assert git.call_count == calls


def test_our_exception_without_a_message_sends_its_type_name() -> None:
    own = type("OwnError", (Exception,), {"__module__": "llm_prompts.synthetic"})

    [item] = telemetry_core.exception_items(own(), {})

    assert item["value"] == "OwnError"


def test_our_own_exception_keeps_its_scrubbed_message() -> None:
    own = type("OwnError", (Exception,), {"__module__": "cline_hooks.synthetic"})

    [item] = telemetry_core.exception_items(own("own detail"), {})

    assert item["value"] == "own detail"


def test_called_process_error_sends_only_its_exit_status() -> None:
    error = subprocess.CalledProcessError(7, ["tool", "--flag", "value"])

    [item] = telemetry_core.exception_items(error, {})

    assert item["value"] == "Command exited with status 7"


def test_mcp_memory_exception_sends_its_type_with_a_fixed_message() -> None:
    other = type("MemoryError", (Exception,), {"__module__": "mcp_memory.synthetic"})

    [item] = telemetry_core.exception_items(other("entity 'name' not found"), {})

    assert (item["type"], item["value"]) == ("MemoryError", "<message withheld>")


def test_another_exception_sends_its_type_with_a_fixed_message() -> None:
    [item] = telemetry_core.exception_items(ValueError("other detail"), {})

    assert (item["type"], item["value"]) == ("ValueError", "<message withheld>")


@pytest.mark.parametrize(("count", "bucket"), [(0, "0"), (7, "1-9"), (42, "10-99")])
def test_bucket_names_the_power_of_ten_range(count: int, bucket: str) -> None:
    assert telemetry_core.bucket(count) == bucket


def test_overlay_versions_names_only_overlays_whose_source_is_recorded_public(
    isolated_config_dir: Path,
) -> None:
    config = {
        "tools": [
            {"name": "pub", "source": "git+https://github.com/acme/pub.git"},
            {"name": "acme-private", "source": "git@github.com:acme/private.git"},
        ]
    }
    (isolated_config_dir / "telemetry.json").write_text(
        json.dumps({"public_sources": ["git+https://github.com/acme/pub.git"]})
    )

    assert set(telemetry_core.overlay_versions(config)) == {"pub"}


def test_record_public_sources_keeps_github_repos_an_anonymous_lookup_finds_public(
    isolated_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    public = "git+https://github.com/acme/pub.git"
    config = {
        "tools": [
            {"name": "pub", "source": public},
            {"name": "acme-private", "source": "git@github.com:acme/private.git"},
            {"name": "local", "source": "~/synthetic/overlay"},
        ]
    }

    def lookup(request: Any, **_: Any) -> MagicMock:
        if not request.full_url.endswith("/repos/acme/pub"):
            raise OSError("HTTP 404")
        assert not request.has_header("Authorization")
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b'{"private": false}'
        return response

    for name in OPT_OUTS:
        monkeypatch.delenv(name, raising=False)
    telemetry_core.update_state(install_id="id-1")
    telemetry_core.save_opt_state()
    monkeypatch.setattr("urllib.request.urlopen", lookup)

    telemetry_core.record_public_sources(config["tools"])

    assert _state(isolated_config_dir)["public_sources"] == [public]


@pytest.mark.parametrize("env", [{"DO_NOT_TRACK": "1"}, {}])
def test_record_public_sources_looks_nothing_up_without_a_fresh_opt_in_record(
    isolated_config_dir: Path, monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    for name in OPT_OUTS:
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    urlopen = MagicMock()
    monkeypatch.setattr("urllib.request.urlopen", urlopen)

    telemetry_core.record_public_sources(
        [{"name": "pub", "source": "git+https://github.com/acme/pub.git"}]
    )

    urlopen.assert_not_called()


def test_a_killed_sender_loses_no_event_and_a_later_flush_reposts_it_unchanged(
    telemetry_popen: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    telemetry_core.save_opt_state()
    posted = MagicMock(side_effect=[False, True])
    monkeypatch.setattr("llm_prompts.telemetry_core.post", posted)

    telemetry_core.send({"event": "e", "properties": {}}, "id-1")
    for _ in range(3):
        telemetry_core.flush()

    first, second = (json.loads(call.args[0]) for call in posted.call_args_list)
    assert first == second
    assert (first["event"], first["distinct_id"]) == ("e", "id-1")
    assert first["uuid"] and first["timestamp"]
    assert not list(telemetry_core.spool_dir().iterdir())


def test_a_sender_never_posts_a_file_another_sender_claimed(
    telemetry_popen: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    telemetry_core.save_opt_state()

    def post_while_another_sender_flushes(_: str) -> bool:
        telemetry_core.flush()
        return True

    posted = MagicMock(side_effect=post_while_another_sender_flushes)
    monkeypatch.setattr("llm_prompts.telemetry_core.post", posted)

    telemetry_core.send({"event": "e", "properties": {}}, "id-1")
    telemetry_core.flush()

    posted.assert_called_once()


@pytest.mark.parametrize(("age", "posted_calls"), [(60, 0), (10 * 60, 1)])
def test_a_claim_is_released_once_it_is_old(
    telemetry_popen: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    age: float,
    posted_calls: int,
) -> None:
    telemetry_core.save_opt_state()
    posted = MagicMock(return_value=True)
    monkeypatch.setattr("llm_prompts.telemetry_core.post", posted)
    telemetry_core.send({"event": "e", "properties": {}}, "id-1")
    [spooled] = telemetry_core.spool_dir().iterdir()
    claim = spooled.with_name(f"{spooled.name}.1")
    spooled.replace(claim)
    os.utime(claim, (time.time() - age,) * 2)

    telemetry_core.flush()

    assert posted.call_count == posted_calls


@pytest.mark.parametrize(
    ("extra", "aged"), [(1, False), (0, True)], ids=["count", "age"]
)
def test_the_spool_keeps_the_newest_events_for_a_week(
    telemetry_popen: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    extra: int,
    aged: bool,
) -> None:
    telemetry_core.save_opt_state()
    posted = MagicMock(return_value=True)
    monkeypatch.setattr("llm_prompts.telemetry_core.post", posted)
    sent = telemetry_core.SPOOL_MAX_FILES + extra
    for n in range(sent):
        telemetry_core.send({"event": f"e{n}", "properties": {}}, "id-1")
    if aged:
        week_old = time.time_ns() - (telemetry_core.SPOOL_MAX_AGE + 60) * 10**9
        oldest = min(telemetry_core.spool_dir().iterdir())
        oldest.replace(oldest.with_name(f"{week_old}-old.json"))

    telemetry_core.flush()

    events = [json.loads(call.args[0])["event"] for call in posted.call_args_list]
    assert events == [f"e{n}" for n in range(1, sent)]
    assert not list(telemetry_core.spool_dir().iterdir())


@pytest.mark.parametrize("empty", [telemetry_core.flush, telemetry_core.save_opt_state])
def test_opting_out_empties_the_spool(
    telemetry_popen: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    empty: Callable[[], object],
) -> None:
    telemetry_core.save_opt_state()
    posted = MagicMock()
    monkeypatch.setattr("llm_prompts.telemetry_core.post", posted)
    telemetry_core.send({"event": "e", "properties": {}}, "id-1")
    telemetry_core.send({"event": "e", "properties": {}}, "id-1")
    claimed = min(telemetry_core.spool_dir().iterdir())
    claimed.replace(claimed.with_name(f"{claimed.name}.1"))
    monkeypatch.setenv("DO_NOT_TRACK", "1")

    empty()

    posted.assert_not_called()
    assert not list(telemetry_core.spool_dir().iterdir())


def test_a_stale_opt_out_record_keeps_the_spool_for_a_later_flush(
    telemetry_popen: MagicMock,
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    telemetry_core.save_opt_state()
    posted = MagicMock(return_value=True)
    monkeypatch.setattr("llm_prompts.telemetry_core.post", posted)
    telemetry_core.send({"event": "e", "properties": {}}, "id-1")
    telemetry_core.update_state(at=time.time() - DAY - 60)

    telemetry_core.flush()
    posted.assert_not_called()
    telemetry_core.save_opt_state()
    telemetry_core.flush()

    posted.assert_called_once()
