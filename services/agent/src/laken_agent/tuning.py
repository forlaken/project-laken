"""Mechanic tuning stage of a generation job.

Runs the viewer's own mechanic and terrain code headless (`node apps/viewer/tune.mjs`), so the settings
are tested on exactly the ride the player gets. A scripted rider rides each catalog mechanic around every
spawn and area; the stage caps its top speed, lowers its grip if riding stalls, and records the results.
"""

import json
import subprocess
from pathlib import Path

from .manifest import ManifestMechanic, WorldManifest

TUNER = Path(__file__).resolve().parents[4] / "apps" / "viewer" / "tune.mjs"
TIMEOUT_SECONDS = 60


class TuningError(Exception):
    pass


def tune_mechanics(manifest: WorldManifest) -> WorldManifest:
    """The manifest with its catalog mechanics tuned for its terrain; unchanged when it has none."""
    if not any(m.kind for m in manifest.mechanics):
        return manifest
    try:
        done = subprocess.run(
            ["node", "--experimental-strip-types", str(TUNER)],  # Node 22.6+ runs the TypeScript directly
            check=False,
            input=manifest.model_dump_json(),
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise TuningError(f"mechanic tuning couldn't run: {e}") from e
    if done.returncode:
        raise TuningError(f"mechanic tuning failed: {done.stderr.strip()[-500:]}")
    tuned = [ManifestMechanic.model_validate(m) for m in json.loads(done.stdout)]
    return manifest.model_copy(update={"mechanics": tuned})
