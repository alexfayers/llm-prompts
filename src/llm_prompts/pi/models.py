"""List the models this pi install can select."""

from __future__ import annotations

import shutil
import subprocess
from functools import cache
from resource import RLIMIT_CORE, RLIMIT_DATA, getrlimit, setrlimit

_LIST_MODELS_TIMEOUT_SECONDS = 30


def _lift_memory_cap() -> None:
    """Raise this process's data limit to its hard limit and turn off core dumps."""
    setrlimit(RLIMIT_DATA, (getrlimit(RLIMIT_DATA)[1],) * 2)
    setrlimit(RLIMIT_CORE, (0, 0))


@cache
def catalogue() -> dict[str, str]:
    """Map every ``provider/model`` pi lists to itself, empty when pi is unavailable.

    pi runs without the calling hook's memory cap, which node aborts under.

    Returns:
        Mapping of ``provider/model`` to the value to request.
    """
    from ..install import _pi_env

    pi = shutil.which("pi")
    if pi is None:
        return {}
    try:
        listing = subprocess.run(
            [pi, "--offline", "--list-models"],
            env=_pi_env(),
            capture_output=True,
            text=True,
            timeout=_LIST_MODELS_TIMEOUT_SECONDS,
            check=False,
            preexec_fn=_lift_memory_cap,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if listing.returncode:
        return {}
    columns = (line.split() for line in listing.stdout.splitlines()[1:])
    return {f"{c[0]}/{c[1]}": f"{c[0]}/{c[1]}" for c in columns if len(c) > 1}
