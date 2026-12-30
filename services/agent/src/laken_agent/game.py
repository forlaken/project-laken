"""Game-building stage of a generation job: Gemini writes the whole game, and it ships only after review.

The viewer's fixed code draws exactly the world data as wireframes: terrain and a placeholder per entity
(apps/viewer/src/runtime.ts). The writer (Gemini 4 Neon) gets the plan, the manifest and any requests, and
writes one JavaScript module whose `start(ctx)` adds the behaviour: player, camera, controls, realistic physics,
every mechanic, dialogue, quests and a plain HUD, inventing nothing beyond what was asked. It also writes
play-test scenarios. Every draft must pass, in order:

1. the play test: `node apps/viewer/playtest.mjs` runs the scenarios in headless Chrome and reports errors,
   a failed start or a frozen page;
2. the review: a second model (Gemini 3.1 Pro) reads the code, the requests and each scenario's screenshot and
   game state, and approves it or says what to fix, like a code reviewer.

Problems go back to the writer, up to MAX_ATTEMPTS times. Like mechanics (building.py), the approved game is kept
and carried into later manifests; a later Generate only asks the writer again for requests it hasn't built,
giving it the current code. A request that never passes is recorded in `failed` and the previous game stays.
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
from .manifest import GameModule, Scenario, WorldManifest
from .node import NodeError, run_node

MAX_ATTEMPTS = 4
CONTRACT = 2  # the apps/viewer/src/runtime.ts contract; code written for another isn't kept
PLAYTEST_SECONDS = 240
KEPT_SCENARIOS = 6  # the play test runs at most this many, plus an idle one
FIRST_BUILD = "the game as planned"
log = logging.getLogger(__name__)


class GameCode(BaseModel):
    """The writer's draft of the game."""

    code: str = Field(
        description="One JavaScript module: export default function start({THREE, RAPIER, canvas, hud, manifest})"
    )
    controls: str = Field(description="How to play, e.g. 'WASD move, mouse look, Space shoot, E talk'")
    scenarios: list[Scenario] = Field(default=[], description="Play-test scenarios that show the requests work")


class Review(BaseModel):
    """The reviewer's verdict on a draft that passed the play test."""

    approved: bool = Field(description="True only if the game is sensible, playable and does what was asked")
    feedback: str = Field(default="", description="Specific changes the writer must make; empty when approved")


async def build_game(
    manifest: WorldManifest, previous: dict | None, plan: str, writer: Any, reviewer: Any
) -> WorldManifest:
    """The manifest with the previous game carried over, and written or edited for anything new that was asked."""
    game = WorldManifest.model_validate(previous).game if previous else None
    # until a first build passes for this contract, everything is new
    game = game if game and game.code and game.contract == CONTRACT else GameModule()
    new = [r for r in _asks(manifest, game) if r not in game.built and r not in game.failed]
    if not new:
        return manifest.model_copy(update={"game": game})
    try:
        draft, verdict = await _write(game, new, manifest, plan, writer, reviewer)
    except NodeError as e:  # e.g. no Chrome on the worker: publish the world, and retry everything next Generate
        log.warning("play test couldn't run: %s", e)
        problem = f"the play test couldn't run: {e}"
        return manifest.model_copy(update={"game": game.model_copy(update={"problem": problem})})
    if draft is None:
        # without a game yet everything is tried again on the next Generate; a failed edit isn't
        failed = {r: verdict for r in new} if game.code else {}
        return manifest.model_copy(
            update={"game": game.model_copy(update={"failed": game.failed | failed, "problem": verdict})}
        )
    built = game.model_copy(
        update={
            "contract": CONTRACT,
            "code": draft.code,
            "controls": draft.controls,
            "built": game.built + new,
            "scenarios": (game.scenarios + draft.scenarios)[-KEPT_SCENARIOS:],
            "review": verdict,
            "problem": None,
        }
    )
    return manifest.model_copy(update={"game": built})


def _asks(manifest: WorldManifest, game: GameModule) -> list[str]:
    """What the game must include: the plan, every mechanic and each mechanic's requests, named by mechanic."""
    asks = [] if game.code else [FIRST_BUILD]
    for m in manifest.mechanics:
        asks += [f"{m.name} ({m.id})"] + [f"{m.name} ({m.id}): {r}" for r in m.requests]
    return asks


async def _write(
    game: GameModule, new: list[str], manifest: WorldManifest, plan: str, writer: Any, reviewer: Any
) -> tuple[GameCode | None, str]:
    """An approved draft and the reviewer's note, or None and why the last attempt failed."""
    world = manifest.model_dump(mode="json", exclude={"game"})
    task = f"## The plan\n{plan}\n\n## The manifest\n{json.dumps(world)}\n\n"
    if game.code:
        task += f"## Current code\n{game.code}\n\n## Requests\n- " + "\n- ".join(new)
    else:
        task += "Write the whole game for this plan and manifest."
    messages: list[BaseMessage] = [SystemMessage(prompts.GAME_CODE), HumanMessage(task)]
    problem = "no valid game was written"
    for _ in range(MAX_ATTEMPTS):
        try:
            draft: GameCode = await structured(writer, GameCode, loose=True).ainvoke(messages)
        except (OutputParserException, ValidationError):  # a malformed draft costs an attempt; API errors fail the job
            log.warning("invalid game draft", exc_info=True)
            problem = "the model's answer was malformed"
            continue
        except ModelRefusalError:
            return None, "the model declined to write it"
        scenarios = (game.scenarios + draft.scenarios)[-KEPT_SCENARIOS:]
        payload = {"code": draft.code, "manifest": world, "scenarios": [s.model_dump() for s in scenarios]}
        test = await asyncio.to_thread(run_node, "playtest.mjs", json.dumps(payload), PLAYTEST_SECONDS)
        if test["problems"]:
            problem = "the play test failed: " + "; ".join(test["problems"])
            feedback = "The play test found problems:\n- " + "\n- ".join(test["problems"])
        else:
            review = await _review(draft, new, plan, world["mechanics"], test["scenarios"], reviewer)
            if review.approved:
                return draft, review.feedback
            problem = "the reviewer didn't approve it: " + review.feedback
            feedback = "The reviewer didn't approve it. Fix this:\n" + review.feedback
        log.warning("game attempt failed: %s", problem)
        messages += [AIMessage(draft.code), HumanMessage(feedback)]
    return None, problem


async def _review(
    draft: GameCode, new: list[str], plan: str, mechanics: list[dict], results: list[dict], reviewer: Any
) -> Review:
    """The reviewer's verdict, from the code, what was asked and each scenario's screenshot and state."""
    content: list[str | dict] = [
        {
            "type": "text",
            "text": f"## The plan\n{plan}\n\n## What was asked\n- "
            + "\n- ".join(new)
            + f"\n\n## Mechanics\n{json.dumps(mechanics)}\n\n## Controls\n{draft.controls}\n\n## Code\n{draft.code}\n\n## Play test",
        }
    ]
    for r in results:
        content.append(
            {"type": "text", "text": f"Scenario '{r['name']}': expect {r['expect']}. State: {json.dumps(r['state'])}"}
        )
        content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + r["screenshot"]}})
    messages = [SystemMessage(prompts.GAME_REVIEW), HumanMessage(content=content)]
    try:
        return await structured(reviewer, Review).ainvoke(messages)
    except (OutputParserException, ValidationError, ModelRefusalError) as e:
        return Review(approved=False, feedback=f"the review couldn't be read ({type(e).__name__}); try again")
