"""Process hardening that Python's standard library does not offer. Linux only."""

from __future__ import annotations

import ctypes
import sys

PR_SET_DUMPABLE = 4


def protect_process() -> None:
    """Hide this process's memory and environment from others of the same user.

    PDF workers run as the same user. Without this, code running in one could read our keys
    from /proc.
    """
    if sys.platform == "linux":
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "prctl(PR_SET_DUMPABLE) failed")
