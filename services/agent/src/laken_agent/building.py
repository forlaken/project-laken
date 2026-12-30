"""Mechanic-building stage of a generation job.

A mechanic gets code when the catalog can't fully play it (`missing`) or the user asked for changes to it
(`requests`). The model writes a small movement module against the fixed `step(state, input, world)` contract
in apps/viewer/src/sandbox.ts, plus the gear the rider visibly uses and checks that show each request works.
`node apps/viewer/trial.mjs` plays it in the QuickJS sandbox on the world's real terrain; any problems go back
to the model, up to MAX_ATTEMPTS times.

Built code is kept: each Generate carries a mechanic's code from the previous manifest and only asks the model
again for requests it hasn't built yet, giving it the current code to change. A request that never passes is
recorded in `failed` and the previous code stays, so a mechanic never gets worse by itself.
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
from .manifest import Check, Colour, Gear, ManifestMechanic, WorldManifest
from .tuning import run_node

MAX_ATTEMPTS = 3
log = logging.getLogger(__name__)


class MechanicCode(BaseModel):
    """Gemini's attempt at a generated mechanic."""

    feasible: bool = Field(description="False if the mechanic mainly needs more than moving the player")
    code: str = Field(default="", description="Plain JavaScript defining step(state, input, world)")
    controls: str = Field(default="", description="How to play it, e.g. 'Space to jump, Shift in the air to glide'")
    still_missing: str | None = Field(default=None, description="What the code doesn't cover, e.g. 'shooting'")
    gear: Gear = Field(default="none", description="What the rider visibly uses")
    gear_colour: Colour = Field(default="#ef4444", description="A hex colour like #a1b2c3")
    checks: list[Check] = Field(default=[], description="Tests that show each request works")


async def build_mechanics(manifest: WorldManifest, previous: dict | None, llm: Any) -> WorldManifest:
    """The manifest with each mechanic's code carried from `previous`, and built where something new is asked for."""
    saved = {m.id: m for m in WorldManifest.model_validate(previous).mechanics} if previous else {}
    built = [await _build(m, saved.get(m.id), manifest, llm) for m in manifest.mechanics]
    return manifest.model_copy(update={"mechanics": built})


async def _build(
    mechanic: ManifestMechanic, saved: ManifestMechanic | None, manifest: WorldManifest, llm: Any
) -> ManifestMechanic:
    """`mechanic` with its saved code, changed for its new requests; unchanged where the model can't pass the trial."""
    if saved and saved.code and saved.built:  # code from before requests were tracked is rebuilt once
        keep = {"kind", "missing", "code", "controls", "gear", "gear_colour", "built", "checks", "failed"}
        mechanic = mechanic.model_copy(update={k: getattr(saved, k) for k in keep})
    first = [] if mechanic.code or not mechanic.missing else [mechanic.missing]  # what to write from scratch
    new = [r for r in first + mechanic.requests if r not in mechanic.built and r not in mechanic.failed]
    if not new:
        return mechanic
    attempt, problem = await _write(mechanic, new, manifest, llm)
    if attempt is None:
        return mechanic.model_copy(update={"failed": mechanic.failed | dict.fromkeys(new, problem)})
    return mechanic.model_copy(
        update={
            "kind": None,
            "code": attempt.code,
            "controls": attempt.controls,
            "missing": attempt.still_missing,
            "gear": attempt.gear,
            "gear_colour": attempt.gear_colour,
            "built": mechanic.built + new,
            "checks": mechanic.checks + attempt.checks,
        }
    )


async def _write(
    mechanic: ManifestMechanic, new: list[str], manifest: WorldManifest, llm: Any
) -> tuple[MechanicCode | None, str]:
    """Code for `mechanic` that passes its trial and checks, or None and why not."""
    world = manifest.model_dump(mode="json")
    if mechanic.code:
        task = (
            f"Mechanic: {mechanic.name}\nCurrent gear: {mechanic.gear} {mechanic.gear_colour}\nCurrent code:\n{mechanic.code}\nRequests:\n- "
            + "\n- ".join(new)
        )
    else:
        task = f"Mechanic: {mechanic.name}\nWhat it must do: " + "; ".join(new)
    messages: list[BaseMessage] = [SystemMessage(prompts.MECHANIC_CODE), HumanMessage(task)]
    problem = "no valid code was written"
    for _ in range(MAX_ATTEMPTS):
        try:
            attempt: MechanicCode = await structured(llm, MechanicCode, loose=True).ainvoke(messages)
        except (OutputParserException, ValidationError):  # a malformed draft costs an attempt; API errors fail the job
            log.warning("invalid mechanic draft for %s", mechanic.id, exc_info=True)
            problem = "the model's answer was malformed"
            continue
        except ModelRefusalError:
            return None, "the model declined to write it"
        if not attempt.feasible:
            return None, f"it needs more than movement: {attempt.still_missing or 'not possible'}"
        trial = {
            "code": attempt.code,
            "manifest": world,
            "checks": [c.model_dump() for c in mechanic.checks + attempt.checks],
        }
        problems = await asyncio.to_thread(run_node, "trial.mjs", json.dumps(trial))
        if not problems:
            return attempt, ""
        problem = "; ".join(problems)
        log.warning("mechanic %s attempt failed: %s", mechanic.id, problem)
        messages += [AIMessage(attempt.code), HumanMessage("The trial run found problems:\n- " + "\n- ".join(problems))]
    log.warning("couldn't build mechanic %s in %d attempts", mechanic.id, MAX_ATTEMPTS)
    return None, problem
