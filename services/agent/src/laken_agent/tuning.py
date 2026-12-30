"""Mechanic tuning stage of a generation job.

Runs the viewer's own mechanic and terrain code headless (`node apps/viewer/tune.mjs`), so the settings
are tested on exactly the ride the player gets. A scripted rider rides each catalog mechanic around every
spawn and area; the stage caps its top speed, lowers its grip if riding stalls, and records the results.
"""

import json
import subprocess
from pathlib import Path
from typing import Any

from .manifest import ManifestMechanic, WorldManifest

VIEWER = Path(__file__).resolve().parents[4] / "apps" / "viewer"
TIMEOUT_SECONDS = 60


class TuningError(Exception):
    pass


def run_node(script: str, payload: str, timeout: float = TIMEOUT_SECONDS) -> Any:
    """Run one of the viewer's headless entry points (e.g. `tune.mjs`) with `payload` on stdin; its JSON output."""
    try:
        done = subprocess.run(
            ["node", "--experimental-strip-types", str(VIEWER / script)],  # Node 22.6+ runs the TypeScript directly
            check=False,
            input=payload,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise TuningError(f"{script} couldn't run: {e}") from e
    if done.returncode:
        raise TuningError(f"{script} failed: {done.stderr.strip()[-500:]}")
    return json.loads(done.stdout)


def tune_mechanics(manifest: WorldManifest) -> WorldManifest:
    """The manifest with its catalog mechanics tuned for its terrain; unchanged when it has none."""
    if not any(m.kind for m in manifest.mechanics):
        return manifest
    tuned = [ManifestMechanic.model_validate(m) for m in run_node("tune.mjs", manifest.model_dump_json())]
    return manifest.model_copy(update={"mechanics": tuned})
