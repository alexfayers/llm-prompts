"""Tests for the size, duplication and test-ratio checks."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from cline_hooks.plugins.file_structure import MAX_FILES_PER_FOLDER

from llm_prompts.guards.quality_limits import limit_findings
from llm_prompts.guards.quality_ruff import ruff_findings
from llm_prompts.guards.quality_scope import SINCE_FILE
from llm_prompts.home import state_dir

pytestmark = pytest.mark.real_io

CONFIG = "[quality]\nenabled = true\nmax_file_lines = 5\nmax_test_ratio = 1\nmin_test_ratio_lines = 1\n"
PYLINT_STUB = """#!/bin/sh
echo "a.py:1: R0801 Similar lines in 2 files"
echo "==a:[1:9]"
echo "==b:[1:9]"
echo "other.py:2: R0801 Similar lines in 2 files"
echo "==other:[1:9]"
"""


@pytest.fixture(autouse=True)
def quality_on_since_epoch(isolated_config_dir: Path) -> None:
    """Count every test repo as made after quality checks were turned on."""
    marker = state_dir(SINCE_FILE)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("0", encoding="utf-8")


def _repo(path: Path) -> Path:
    path.mkdir()
    subprocess.run(["git", "-C", str(path), "init", "-q"], check=True)
    (path / "ruff.toml").write_text('[lint]\nselect = ["F401"]\n', encoding="utf-8")
    return path


def test_flags_long_files_test_heavy_changes_and_duplicates(
    isolated_config_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (isolated_config_dir / "config.toml").write_text(CONFIG, encoding="utf-8")
    repo = _repo(tmp_path / "r")
    (repo / "a.py").write_text("x = 1\n" * 6, encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_a.py").write_text("y = 1\n" * 10, encoding="utf-8")
    stub = tmp_path / "bin" / "pylint"
    stub.parent.mkdir()
    stub.write_text(PYLINT_STUB, encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub.parent}:/usr/bin:/bin")

    findings = limit_findings(repo)

    assert any("a.py: file has 6 lines" in line for line in findings)
    assert any("10 test lines for 6 source lines" in line for line in findings)
    assert any(line.startswith("a.py:1: R0801") for line in findings)
    assert not any("other.py" in line for line in findings)


@pytest.mark.parametrize(("lines", "flagged"), [(7, False), (8, False), (9, True)])
def test_flags_a_long_committed_file_only_when_the_change_grows_it(
    isolated_config_dir: Path, tmp_path: Path, lines: int, flagged: bool
) -> None:
    (isolated_config_dir / "config.toml").write_text(CONFIG, encoding="utf-8")
    repo = _repo(tmp_path / "r")
    (repo / "a.py").write_text("x = 1\n" * 8, encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "a.py"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
        + ["commit", "-qm", "base"],
        check=True,
    )
    (repo / "a.py").write_text("x = 2\n" * lines, encoding="utf-8")

    findings = limit_findings(repo)

    assert any("a.py: file has" in line for line in findings) is flagged
    if flagged:
        assert (
            "a.py: file has 9 lines, over the limit of 5,"
            " and the change grew it from 8 to 9 non-import statements"
        ) in findings


def test_skips_a_long_python_file_that_gains_only_imports_and_wrapped_lines(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    (isolated_config_dir / "config.toml").write_text(CONFIG, encoding="utf-8")
    repo = _repo(tmp_path / "r")
    (repo / "a.py").write_text("x = 1\n" * 8, encoding="utf-8")
    _commit(repo)
    (repo / "a.py").write_text(
        "import os\n" + "x = 1\n" * 7 + "x = (\n    1\n)\n", encoding="utf-8"
    )

    assert not any("a.py: file has" in line for line in limit_findings(repo))


def test_skips_a_long_file_the_repo_marks_generated(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    (isolated_config_dir / "config.toml").write_text(CONFIG, encoding="utf-8")
    repo = _repo(tmp_path / "r")
    (repo / ".gitattributes").write_text("b.js linguist-generated\n", encoding="utf-8")
    (repo / "b.js").write_text("x;\n" * 9, encoding="utf-8")

    assert not any("b.js" in line for line in limit_findings(repo))


def _commit(repo: Path) -> None:
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
        + ["commit", "-qm", "base"],
        check=True,
    )


def _move(repo: Path, old: str, new: str, staged: bool) -> None:
    if staged:
        subprocess.run(["git", "-C", str(repo), "mv", old, new], check=True)
    else:
        (repo / old).rename(repo / new)


@pytest.mark.parametrize("staged", [True, False])
def test_skips_a_long_committed_file_that_was_only_renamed(
    isolated_config_dir: Path, tmp_path: Path, staged: bool
) -> None:
    (isolated_config_dir / "config.toml").write_text(CONFIG, encoding="utf-8")
    repo = _repo(tmp_path / "r")
    (repo / "a.py").write_text("x = 1\n" * 8, encoding="utf-8")
    _commit(repo)
    _move(repo, "a.py", "b.py", staged)

    assert not any("b.py: file has" in line for line in limit_findings(repo))


@pytest.mark.parametrize("staged", [True, False])
def test_counts_only_the_lines_a_renamed_test_file_adds(
    isolated_config_dir: Path, tmp_path: Path, staged: bool
) -> None:
    (isolated_config_dir / "config.toml").write_text(
        "[quality]\nenabled = true\nmax_test_ratio = 1\n", encoding="utf-8"
    )
    repo = _repo(tmp_path / "r")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_a.py").write_text("y = 1\n" * 10, encoding="utf-8")
    _commit(repo)
    _move(repo, "tests/test_a.py", "tests/test_b.py", staged)
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")

    assert not any("test lines" in line for line in limit_findings(repo))


def test_counts_only_the_test_lines_a_change_adds_on_net(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    (isolated_config_dir / "config.toml").write_text(CONFIG, encoding="utf-8")
    repo = _repo(tmp_path / "r")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_a.py").write_text("y = 1\n" * 10, encoding="utf-8")
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    _commit(repo)
    (repo / "tests" / "test_a.py").write_text("y = 2\n" * 10, encoding="utf-8")
    (repo / "a.py").write_text("x = 1\n" * 3, encoding="utf-8")

    assert not any("test lines" in line for line in limit_findings(repo))


@pytest.mark.parametrize(("source", "flagged"), [(1, False), (9, False), (10, True)])
def test_checks_the_test_ratio_only_from_the_default_source_floor(
    isolated_config_dir: Path, tmp_path: Path, source: int, flagged: bool
) -> None:
    (isolated_config_dir / "config.toml").write_text(
        "[quality]\nenabled = true\n", encoding="utf-8"
    )
    repo = _repo(tmp_path / "r")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_a.py").write_text("y = 1\n" * 4 * source, encoding="utf-8")
    (repo / "a.py").write_text("x = 1\n" * source, encoding="utf-8")

    assert any("test lines" in line for line in limit_findings(repo)) is flagged


def test_ruff_flags_complexity_over_our_limit_where_the_repo_sets_none(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    (isolated_config_dir / "config.toml").write_text(
        "[quality]\nenabled = true\nmax_complexity = 1\n", encoding="utf-8"
    )
    repo = _repo(tmp_path / "r")
    (repo / "a.py").write_text(
        "def f(a):\n    if a:\n        return 1\n    return 2\n", encoding="utf-8"
    )

    assert any("C901" in line for line in ruff_findings(repo))


@pytest.mark.parametrize(
    ("first", "second", "flagged"),
    [
        ("        x = 1\n", "", False),
        ("        if a > 1:\n            return 3\n", "", True),
        ("", "        if a:\n            return 1\n", True),
    ],
)
def test_flags_complexity_only_when_the_change_grows_it(
    isolated_config_dir: Path, tmp_path: Path, first: str, second: str, flagged: bool
) -> None:
    (isolated_config_dir / "config.toml").write_text(
        "[quality]\nenabled = true\nmax_complexity = 1\n", encoding="utf-8"
    )
    repo = _repo(tmp_path / "r")
    source = (
        "class A:\n    def f(self, a):\n        if a:\n            return 1\n"
        "{}        return 2\n\n\nclass B:\n    def f(self, a):\n{}        return 2\n"
    )
    (repo / "a.py").write_text(source.format("", ""), encoding="utf-8")
    _commit(repo)
    (repo / "a.py").write_text(source.format(first, second), encoding="utf-8")

    assert any("C901" in line for line in ruff_findings(repo)) is flagged


@pytest.mark.parametrize(
    ("at_base", "flagged"), [("", True), ("b.py", False), ("c.py", False)]
)
def test_flags_only_duplicates_new_since_the_base(
    isolated_config_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    at_base: str,
    flagged: bool,
) -> None:
    (isolated_config_dir / "config.toml").write_text(CONFIG, encoding="utf-8")
    repo = _repo(tmp_path / "r")
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    if at_base:
        (repo / at_base).write_text("x = 1\n", encoding="utf-8")
    _commit(repo)
    if at_base == "c.py":
        _move(repo, "c.py", "b.py", staged=True)
    else:
        (repo / "b.py").write_text("x = 2\n", encoding="utf-8")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    stub = tmp_path / "bin" / "pylint"
    stub.parent.mkdir()
    stub.write_text(
        "#!/bin/sh\nfor m in b c; do [ -f $m.py ] && printf"
        " 'a.py:1: R0801 Similar lines in 2 files\\n==a:[1:9]\\n==%s:[1:9]\\n' $m; done\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub.parent}:/usr/bin:/bin")

    findings = limit_findings(repo)

    assert any(line.startswith("a.py:1: R0801") for line in findings) is flagged


def test_skips_duplicates_where_pylint_is_missing(
    isolated_config_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (isolated_config_dir / "config.toml").write_text(CONFIG, encoding="utf-8")
    repo = _repo(tmp_path / "r")
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    git_only = tmp_path / "bin"
    git_only.mkdir()
    (git_only / "git").symlink_to(shutil.which("git") or "git")
    monkeypatch.setenv("PATH", str(git_only))

    assert limit_findings(repo) == []


@pytest.mark.parametrize(
    ("folder", "committed", "flagged"),
    [
        ("pkg", MAX_FILES_PER_FOLDER - 1, True),
        ("pkg", MAX_FILES_PER_FOLDER - 2, False),
        (".", MAX_FILES_PER_FOLDER - 1, False),
    ],
)
def test_flags_a_new_file_only_in_a_non_root_folder_it_takes_to_the_limit(
    isolated_config_dir: Path,
    tmp_path: Path,
    folder: str,
    committed: int,
    flagged: bool,
) -> None:
    (isolated_config_dir / "config.toml").write_text(
        "[quality]\nenabled = true\n", encoding="utf-8"
    )
    repo = _repo(tmp_path / "r")
    (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
    (repo / folder).mkdir(exist_ok=True)
    for n in range(committed):
        (repo / folder / f"m{n}.py").write_text("x = 1\n", encoding="utf-8")
    _commit(repo)
    (repo / folder / "ignored.log").write_text("", encoding="utf-8")
    (repo / folder / "new.py").write_text("x = 1\n", encoding="utf-8")

    assert any("folder has" in line for line in limit_findings(repo)) is flagged
