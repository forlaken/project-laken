"""Mechanic-building stage of a generation job.

For each mechanic the catalog can't fully play (no catalog mechanic, or only a stand-in), Gemini writes a small movement module against the fixed
`step(state, input, world)` contract in apps/viewer/src/sandbox.ts. `node apps/viewer/trial.mjs` plays it
in the QuickJS sandbox on the world's real terrain; any problems go back to Gemini, up to MAX_ATTEMPTS
times. Code that passes is stored in the manifest, which never changes, so each world version keeps the
exact code it was tested with. Passing code replaces the stand-in; mechanics that need more than movement (aiming, items, menus) stay flagged.
"""

import asyncio
import json
import logging
from typing import Any

from langchain_core.exceptions import ModelRefusalError, OutputParserException
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field, ValidationError

from .graph import prompts
from .graph.structured import structured
from .manifest import ManifestMechanic, WorldManifest
from .tuning import run_node

MAX_ATTEMPTS = 3
log = logging.getLogger(__name__)


class MechanicCode(BaseModel):
    """Gemini's attempt at a generated mechanic."""

    feasible: bool = Field(description="False if the mechanic mainly needs more than moving the player")
    code: str = Field(default="", description="Plain JavaScript defining step(state, input, world)")
    controls: str = Field(default="", description="How to play it, e.g. 'Space to jump, Shift in the air to glide'")
    still_missing: str | None = Field(default=None, description="What the code doesn't cover, e.g. 'shooting'")


async def build_mechanics(manifest: WorldManifest, llm: Any) -> WorldManifest:
    """The manifest with code built for each mechanic that isn't playable yet, where it can be."""
    built = [await _build(m, manifest, llm) if m.missing else m for m in manifest.mechanics]
    return manifest.model_copy(update={"mechanics": built})


async def _build(mechanic: ManifestMechanic, manifest: WorldManifest, llm: Any) -> ManifestMechanic:
    """Write and trial code for one mechanic; the mechanic unchanged if it isn't feasible or never passes."""
    world = manifest.model_dump(mode="json")
    messages: list[BaseMessage] = [
        SystemMessage(prompts.MECHANIC_CODE),
        HumanMessage(f"Mechanic: {mechanic.name}\nWhat the game can't play yet: {mechanic.missing}"),
    ]
    for _ in range(MAX_ATTEMPTS):
        try:
            attempt: MechanicCode = await structured(llm, MechanicCode).ainvoke(messages)
        except (OutputParserException, ValidationError):  # a malformed draft costs an attempt; API errors fail the job
            log.warning("invalid mechanic draft for %s", mechanic.id, exc_info=True)
            continue
        except ModelRefusalError:  # Gemini declined to write it: leave the mechanic flagged
            return mechanic
        if not attempt.feasible:
            return mechanic
        problems = await asyncio.to_thread(run_node, "trial.mjs", json.dumps({"code": attempt.code, "manifest": world}))
        if not problems:
            return mechanic.model_copy(
                update={
                    "kind": None,
                    "code": attempt.code,
                    "controls": attempt.controls,
                    "missing": attempt.still_missing,
                }
            )
        messages += [AIMessage(attempt.code), HumanMessage("The trial run found problems:\n- " + "\n- ".join(problems))]
    log.warning("couldn't build mechanic %s in %d attempts", mechanic.id, MAX_ATTEMPTS)
    return mechanic
