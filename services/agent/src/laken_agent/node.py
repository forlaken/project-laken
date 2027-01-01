"""Runs the viewer's headless entry points (apps/viewer/*.mjs) in Node for the generation worker."""

import json
import subprocess
from pathlib import Path
from typing import Any

VIEWER = Path(__file__).resolve().parents[4] / "apps" / "viewer"
TIMEOUT_SECONDS = 60


class NodeError(Exception):
    pass


def run_node(script: str, payload: str, timeout: float = TIMEOUT_SECONDS) -> Any:
    """Run one of the viewer's headless entry points (e.g. `playtest.mjs`) with `payload` on stdin; its JSON output."""
    try:
        done = subprocess.run(
            ["node", "--experimental-strip-types", str(VIEWER / script)],  # Node 22.6+ runs the TypeScript directly
            check=False,
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",  # Node writes UTF-8; the Windows default code page can fail to decode it
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise NodeError(f"{script} couldn't run: {e}") from e
    if done.returncode:
        raise NodeError(f"{script} failed: {done.stderr.strip()[-500:]}")
    return json.loads(done.stdout)
