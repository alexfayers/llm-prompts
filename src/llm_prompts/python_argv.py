"""The start of a command line that runs Python without the working directory on ``sys.path``."""

from __future__ import annotations

import os
import sys


def python_argv(python: str | os.PathLike[str] = sys.executable) -> list[str]:
    """Return ``python -P``, so a file such as ``types.py`` in the working directory cannot hide a module."""
    return [os.fspath(python), "-P"]
