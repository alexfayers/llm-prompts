"""What the benchmark needs from an agent."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Protocol

from llm_prompts.benchmark.types import PreparedCell, Scenario, Session, Trace
from llm_prompts.common.python_argv import python_argv

GUARD_ARGV = [*python_argv(), "-m", "llm_prompts.benchmark.guard.claude"]
USER_ARGV = [*python_argv(), "-m", "llm_prompts.benchmark.guard.user"]
USER_CONFIG = "bench-user.json"


def user_config(scenario: Scenario, model: str) -> dict[str, str]:
    """Return what the model playing the user needs: the task, the follow-up, the brief and the model."""
    return {
        "prompt": scenario.ask,
        "follow_up": "" if scenario.prompt == scenario.ask else scenario.prompt,
        "brief": scenario.user_brief,
        "model": scenario.user_model or model,
    }


class VariantBuildError(Exception):
    def __init__(self, ref: str, reason: str) -> None:
        super().__init__(f"{ref}: {reason}")
        self.ref = ref
        self.reason = reason


class ModelNotSet(ValueError):
    """The agent's own settings name no model to use."""


class AgentAdapter(Protocol):
    """Everything agent specific: its command and output, its home layout and its judge."""

    template_name: str
    cumulative_cost: bool
    shared_dirs: tuple[Path, ...]
    git_packages: Path | None
    mcp_config: Path
    """The MCP config file of the agent, relative to its home."""

    @property
    def default_model(self) -> str:
        """Return the model to run the agent with when none is chosen.

        Raises:
            ModelNotSet: If the agent's settings name no model.
        """

    @property
    def judge_model(self) -> str:
        """Return the model to run the agent as a judge with when none is chosen.

        Raises:
            ModelNotSet: If the agent's settings name no model.
        """

    @property
    def user_model(self) -> str:
        """Return the cheap model, on the agent's provider, that plays the user when none is chosen.

        Raises:
            ModelNotSet: If the agent's settings name no model.
        """

    def command(
        self,
        prepared: PreparedCell,
        scenario: Scenario,
        model: str,
        session: Session | None = None,
    ) -> list[str]:
        """Return the argv that runs the agent on the scenario, in a saved session when given."""

    def add_delegates(self, trace: Trace, home: Path, since: float) -> Trace:
        """Return ``trace`` with the usage and tool calls of the delegates that the agent in ``home`` ran outside its own output since ``since``."""

    def replied(self, line: str) -> bool:
        """Return whether a streamed output line is an assistant reply."""

    def tool_started(self, line: str) -> list[str]:
        """Return the names of the tools a streamed output line starts."""

    def parse(self, lines: Iterable[tuple[float, str]], wall_s: float) -> Trace:
        """Build a trace from the timestamped output lines."""

    def point_memory(self, home: Path, url: str) -> None:
        """Point the agent config in ``home`` at the memory server ``url``."""

    def install_guard(self, template_dir: Path) -> None:
        """Install the Bash guard into the agent template."""

    def install_user(self, home: Path, scenario: Scenario) -> None:
        """Let a model playing the user answer the agent in ``home`` when it asks the user during ``scenario``."""

    def install_features(self, home: Path, features: Mapping[str, bool]) -> None:
        """Switch the measured features of the agent in ``home`` on or off where that takes files."""

    def copy_logins(self, home: Path) -> tuple[Path, ...]:
        """Copy the live agent logins into ``home`` and return the paths created."""

    def sets_up_provider(self, prompts: Path) -> bool:
        """Return whether the overlay prompts directory ``prompts`` sets up the agent's model provider."""

    def judge_argv(self, system_prompt: str) -> list[str]:
        """Return the argv, without the model, that runs the agent as a judge."""

    def judge_env(self, model: str, timeout_s: int) -> dict[str, str]:
        """Return the environment to run the judge ``model`` in."""
