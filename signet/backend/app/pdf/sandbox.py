"""Run PDF operations in a separate, resource-limited process.

PDF parsers are the largest attack surface here. The child gets no environment variables, no
database handle and no key material, and is killed when it exceeds its time limit. On Linux with
Landlock it can only open its scratch directory and the installed libraries.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.errors import AppError

log = logging.getLogger("signet.pdf")
SLOTS = threading.BoundedSemaphore(settings.pdf_parallel)
_warned = False
confined: bool | None = None  # of the last process, for the self-check
WORKER = Path(__file__).with_name("worker.py")


def _warn_unconfined(version: int) -> None:
    global _warned, confined
    confined = bool(version)
    if version or _warned:
        return
    _warned = True
    log.warning("this kernel has no Landlock: PDF processes can reach files of this user")


def run(
    op: str, *inputs: bytes, want_output: bool = False, **args: Any
) -> tuple[dict[str, Any], bytes | None]:
    """Run ``op`` on ``inputs``. Returns its JSON result and the output PDF, if any."""
    with tempfile.TemporaryDirectory(prefix="signet-pdf-", dir=settings.scratch_dir) as tmp:
        d = Path(tmp)
        if len(inputs) == 1:
            (d / "in.pdf").write_bytes(inputs[0])
        else:
            for i, data in enumerate(inputs):
                (d / f"in{i}.pdf").write_bytes(data)
        call = {
            "op": op, "args": args, "memory_mb": settings.pdf_memory_mb,
            "cpu_seconds": settings.pdf_timeout_seconds,
        }  # fmt: skip
        (d / "args.json").write_text(json.dumps(call))
        if not SLOTS.acquire(timeout=settings.pdf_timeout_seconds):
            raise AppError(503, "pdf_busy", "Many documents are being processed. Try again soon.")
        try:
            proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
                [sys.executable, "-I", str(WORKER), str(d)],
                env={"LC_ALL": "C.UTF-8", "TMPDIR": str(d), "HOME": str(d)},
                cwd=d, capture_output=True, timeout=settings.pdf_timeout_seconds, check=False,
            )  # fmt: skip
        except subprocess.TimeoutExpired as exc:
            raise AppError(422, "pdf_timeout", "This PDF took too long to process.") from exc
        finally:
            SLOTS.release()
        result_file = d / "result.json"
        if proc.returncode != 0 or not result_file.exists():
            tail = proc.stderr.decode(errors="replace").strip().splitlines()[-1:]
            log.error("pdf worker failed", extra={"op": op, "rc": proc.returncode, "tail": tail})
            raise AppError(
                422, "pdf_unprocessable", "This PDF could not be processed. Re-export and retry."
            )
        result = json.loads(result_file.read_text())
        _warn_unconfined(result["confined"])
        if not result["ok"]:
            raise AppError(422, result["code"], result["message"])
        out = d / "out.pdf"
        data = out.read_bytes() if out.exists() else None
        if want_output and data is None:
            raise AppError(500, "pdf_no_output", "The PDF operation produced no output.")
        return result["value"], data
