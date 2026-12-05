"""The pi-context ``forks.json`` content built from ``config.toml``."""

from __future__ import annotations

import json

from .afk import afk_factor
from .setup import read_config


def fork_limits_json() -> str:
    """Return the ``[forks]`` and ``[work]`` limits and the maintenance setting as the JSON that pi-context reads."""
    from .settings import configured

    limit = read_config().get("forks", {}).get("max_live")
    values = {
        "afkFactor": afk_factor(),
        "maxLive": limit,
        "maxWork": configured("work.max_in_flight"),
        "maintenance": configured("maintenance.enabled") or None,
    }
    return (
        json.dumps({key: value for key, value in values.items() if value is not None})
        + "\n"
    )
