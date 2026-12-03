"""Answer an agent's ask_user call in a benchmark cell with a model playing the user."""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from llm_prompts.benchmark.agents.pi import (
    USAGE_KEYS,
    USER_CONFIG,
    USER_USAGE,
    PiAdapter,
)
from llm_prompts.install import pi_provider_extensions

TIMEOUT_S = 120
SYSTEM = (
    "You play the user who gave an AI coding agent a task, and the agent asked you a question. "
    "Answer it in one or two short sentences as that user would, following the brief when there is one. "
    "Where the question lists options, pick one by its title. Reply with the answer only."
)


def user_prompt(config: Mapping[str, str], tool_input: object) -> str:
    """Return the text the user model sees: the task, the follow-up and brief when given, and the agent's question."""
    follow_up = (
        f"Your latest message:\n{config['follow_up']}\n\n"
        if config.get("follow_up")
        else ""
    )
    brief = f"Brief:\n{config['brief']}\n\n" if config.get("brief") else ""
    question = json.dumps(tool_input, indent=2)
    return f"Task you gave:\n{config['prompt']}\n\n{follow_up}{brief}The agent's ask_user call:\n{question}\n"


def main() -> int:
    """Print the user model's answer to the ask_user input on stdin, or fail with the reason on stderr."""
    try:
        agent_dir = Path(os.environ["PI_CODING_AGENT_DIR"])
        config = json.loads((agent_dir / USER_CONFIG).read_text())
        agent = PiAdapter()
        providers = [
            arg for path in pi_provider_extensions(agent_dir) for arg in ("-e", path)
        ]
        result = subprocess.run(
            [*agent.judge_argv(SYSTEM), *providers, "--model", str(config["model"])],
            input=user_prompt(config, json.loads(sys.stdin.read())),
            capture_output=True,
            text=True,
            check=False,
            timeout=TIMEOUT_S,
        )
        reply = agent.parse(((0.0, line) for line in result.stdout.splitlines()), 0.0)
        usage: dict[str, object] = dict(
            zip(USAGE_KEYS, dataclasses.astuple(reply.tokens), strict=True)
        )
        if reply.cost_usd is not None:
            usage["cost"] = {"total": reply.cost_usd}
        with (agent_dir / USER_USAGE).open("a") as file:
            file.write(json.dumps(usage) + "\n")
        answer = reply.final_text.strip()
        if result.returncode or reply.error or not answer:
            raise RuntimeError(
                reply.error or result.stderr.strip()[:500] or "empty answer"
            )
    except Exception as error:
        print(f"benchmark user failed: {error}", file=sys.stderr)
        return 1
    print(answer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
