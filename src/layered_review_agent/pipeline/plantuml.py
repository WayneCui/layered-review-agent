"""Optional local PlantUML PNG render. Missing binary is not an error."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path


def render_png(puml: str, dest: Path, *, timeout: float = 30.0) -> str | None:
    """Write dest PNG from PlantUML source.

    Returns an error string on failure, or None on success.
    Never raises for missing tools.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    plantuml = shutil.which("plantuml")
    jar = os.environ.get("PLANTUML_JAR", "").strip()
    try:
        if plantuml:
            return _pipe_png([plantuml, "-tpng", "-pipe"], puml, dest, timeout)
        if jar and Path(jar).is_file():
            return _pipe_png(
                ["java", "-jar", jar, "-tpng", "-pipe"], puml, dest, timeout
            )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return str(exc)[:500]
    return "plantuml not installed"


def _pipe_png(
    cmd: list[str], puml: str, dest: Path, timeout: float
) -> str | None:
    proc = subprocess.run(
        cmd,
        input=puml.encode("utf-8"),
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
        return (err or "plantuml failed")[:500]
    if not proc.stdout or len(proc.stdout) < 32:
        return "plantuml produced empty output"
    dest.write_bytes(proc.stdout)
    return None
