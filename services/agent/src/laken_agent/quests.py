"""Quest check stage of a generation job.

Plays every quest headlessly with the viewer's own quest rules (`node apps/viewer/quests.mjs`, see
checkQuests in apps/viewer/src/quests.ts) and records why any quest can't be played to the end.
"""

from .manifest import WorldManifest
from .tuning import run_node


def check_quests(manifest: WorldManifest) -> WorldManifest:
    """The manifest with its `quest_problems` filled in; unchanged when it has no quests."""
    if not manifest.quests:
        return manifest
    return manifest.model_copy(update={"quest_problems": run_node("quests.mjs", manifest.model_dump_json())})
