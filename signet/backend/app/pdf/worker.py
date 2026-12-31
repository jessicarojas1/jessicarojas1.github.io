"""Sandbox entry point: runs one PDF operation and exits.

Started by ``sandbox.py`` with an empty environment. Reads ``args.json`` from the scratch
directory and writes ``result.json``.
"""

from __future__ import annotations

import json
import resource
import sys
from pathlib import Path


def limit(memory_mb: int, cpu_seconds: int) -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 5))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 30, 1 << 30))
    if sys.platform == "linux":  # macOS does not enforce RLIMIT_AS
        size = memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (size, size))


def main() -> int:
    scratch = Path(sys.argv[1])
    call = json.loads((scratch / "args.json").read_text())
    limit(call["memory_mb"], call["cpu_seconds"])
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from app.pdf.landlock import confine
    from app.pdf.ops import OPERATIONS, PdfProblem
    from app.pdf.render import UnsupportedCharacters

    # Everything is loaded. From here on, before the file is opened, only the libraries and the
    # scratch directory can be reached: no secrets, no stored documents, no TCP connections.
    app = Path(__file__).resolve().parents[1]
    system = ("/usr", "/lib", "/lib64", "/etc/ld.so.cache", "/dev/urandom", "/dev/null")
    confined = confine(
        [app, Path(sys.prefix), Path(sys.base_prefix), *map(Path, system)], scratch.resolve()
    )
    try:
        result = {"ok": True, "value": OPERATIONS[call["op"]](scratch, **call["args"])}
    except PdfProblem as exc:
        result = {"ok": False, "code": exc.code, "message": exc.message}
    except UnsupportedCharacters as exc:
        result = {"ok": False, "code": "pdf_font", "message": str(exc)}
    result["confined"] = confined
    (scratch / "result.json").write_text(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
