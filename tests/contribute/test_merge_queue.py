"""Tests that a PR in the merge queue counts as auto-merge on, as GitHub clears its autoMergeRequest there."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from conftest import ContributeRemote

from llm_prompts import contribute


def _queue(*numbers: int) -> dict[str, Any]:
    nodes = [{"number": number, "mergeQueueEntry": {"id": "q"}} for number in numbers]
    nodes.append({"number": 9, "mergeQueueEntry": None})
    return {"data": {"search": {"pageInfo": {"hasNextPage": False}, "nodes": nodes}}}


def _behind_prs(contribute_remote: ContributeRemote) -> None:
    contribute_remote.main()
    for number in (3, 4):
        contribute_remote.unmanaged_pr(f"someone/{number}", number, [])
        contribute_remote.head(number, f"s{number}")

    def behind(argv: list[str], kwargs: dict[str, Any]) -> None:
        raise subprocess.CalledProcessError(1, argv, stderr="")

    contribute_remote.fake.on("merge-base", "--is-ancestor", side_effect=behind)


def _updated(contribute_remote: ContributeRemote) -> list[str]:
    updates = contribute_remote.fake.matching("gh", "pr", "update-branch")
    return [argv[3] for argv in updates]


def test_update_leaves_a_queued_pr_to_the_queue(
    contribute_remote: ContributeRemote, tmp_path: Path
) -> None:
    _behind_prs(contribute_remote)
    contribute_remote.fake.on("gh", "api", "graphql", stdout=json.dumps(_queue(3)))

    contribute.run_update(tmp_path, True)

    assert _updated(contribute_remote) == ["4"]


def test_update_warns_and_updates_every_pr_when_the_queue_search_fails(
    contribute_remote: ContributeRemote, tmp_path: Path, capsys: Any
) -> None:
    _behind_prs(contribute_remote)
    contribute_remote.fake.on("gh", "api", "graphql", returncode=1, stderr="boom")

    contribute.run_update(tmp_path, True)

    assert sorted(_updated(contribute_remote)) == ["3", "4"]
    assert "merge queue search failed" in capsys.readouterr().err
