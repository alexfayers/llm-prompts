"""Give each test process its own temp root, removed when the process exits or is terminated."""

from __future__ import annotations

import atexit
import os
import shutil
import signal
import tempfile
from pathlib import Path

_REAL_TMPDIR = "LLM_PROMPTS_REAL_TMPDIR"


def real_temp_root() -> Path:
    """The temp root outside every test process's own root."""
    return Path(os.environ.get(_REAL_TMPDIR) or tempfile.gettempdir())


def isolate_temp_root() -> Path:
    """Point tempfile and child processes at a new temp root that this process removes on exit."""
    os.environ.setdefault(_REAL_TMPDIR, tempfile.gettempdir())
    root = tempfile.mkdtemp(prefix="llm-prompts-tests-")
    os.environ["TMPDIR"] = tempfile.tempdir = root
    atexit.register(shutil.rmtree, root, ignore_errors=True)

    def remove_root_and_reraise(signum: int, _frame: object) -> None:
        shutil.rmtree(root, ignore_errors=True)
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)

    for signum in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(signum) is signal.SIG_DFL:
            signal.signal(signum, remove_root_and_reraise)
    return Path(root)
