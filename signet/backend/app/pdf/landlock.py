"""Confine the current process with Landlock, the Linux kernel's unprivileged sandbox.

Only the standard library is used, because this runs in the isolated PDF process. The numbers are
part of the kernel's stable interface: https://docs.kernel.org/userspace-api/landlock.html
"""

from __future__ import annotations

import ctypes
import os
import sys
from collections.abc import Iterable
from pathlib import Path

CREATE, ADD_RULE, RESTRICT = 444, 445, 446  # the same on every architecture
EXECUTE, WRITE, READ, READ_DIR, TRUNCATE = 1 << 0, 1 << 1, 1 << 2, 1 << 3, 1 << 14
PR_SET_NO_NEW_PRIVS = 38


class _Ruleset(ctypes.Structure):
    _fields_ = [("fs", ctypes.c_uint64), ("net", ctypes.c_uint64)]


class _PathRule(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("allowed", ctypes.c_uint64), ("fd", ctypes.c_int32)]


def confine(read: Iterable[Path], write: Path) -> int:
    """Allow reading ``read`` and using ``write``; refuse all other files, and TCP when possible.

    Returns the kernel's Landlock version, or 0 when it is not available.
    """
    if sys.platform != "linux":
        return 0
    libc = ctypes.CDLL(None, use_errno=True)

    def call(number: int, *args: object) -> int:
        got = libc.syscall(ctypes.c_long(number), *args)
        if got < 0:
            raise OSError(ctypes.get_errno(), "landlock")
        return got

    try:
        version = call(CREATE, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    except OSError:
        return 0  # an old kernel, or one that has Landlock switched off
    bits = 13 if version == 1 else 14 if version == 2 else 15
    everything = (1 << bits) - 1
    rules = _Ruleset(everything, 3 if version >= 4 else 0)  # 3: bind and connect over TCP
    size = ctypes.sizeof(rules) if version >= 4 else 8
    ruleset = call(CREATE, ctypes.byref(rules), ctypes.c_size_t(size), ctypes.c_uint32(0))

    def allow(path: Path, access: int) -> None:
        if not path.exists():
            return
        if not path.is_dir():
            access &= EXECUTE | WRITE | READ | TRUNCATE
        fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
        try:
            rule = _PathRule(access & everything, fd)
            call(ADD_RULE, ctypes.c_int(ruleset), ctypes.c_int(1), ctypes.byref(rule),
                 ctypes.c_uint32(0))  # fmt: skip
        finally:
            os.close(fd)

    for path in read:
        allow(path, EXECUTE | READ | READ_DIR)
    allow(write, everything & ~EXECUTE)
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_NO_NEW_PRIVS) failed")
    call(RESTRICT, ctypes.c_int(ruleset), ctypes.c_uint32(0))
    os.close(ruleset)
    return version
