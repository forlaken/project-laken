import shutil

import pytest
from fakes import ScriptedLLM
from langchain_core.exceptions import ModelRefusalError

from laken_agent.building import MechanicCode, build_mechanics
from laken_agent.manifest import compile_manifest
from laken_agent.world.schema import WorldState

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="building trials code in Node")

GLIDE = "function step(s, i, w) { return { speed: i.forward ? 10 : 0, yaw: s.yaw, vy: w.grounded ? null : -2 }; }"
STUCK = "function step(s) { return { speed: 0, yaw: s.yaw, vy: null }; }"


def manifest():
    zone = {"id": "peak", "name": "Peak", "biome": "snow", "terrain": {"seed": 3, "height_scale": 30}}
    glide = {"id": "glide", "name": "gliding", "kind": "board", "missing": "gliding"}  # board as a stand-in
    board = {"id": "ride", "name": "snowboarding", "kind": "board"}
    state = WorldState.model_validate({"zones": {"peak": zone}, "mechanics": {"glide": glide, "ride": board}})
    return compile_manifest("proj_x", 1, state, {})


async def built(*attempts: MechanicCode):
    llm = ScriptedLLM({MechanicCode: list(attempts)})
    return {m.id: m for m in (await build_mechanics(manifest(), llm)).mechanics}, llm


async def test_code_that_fails_its_trial_is_retried_with_the_problems():
    mechanics, llm = await built(MechanicCode(feasible=True, code=STUCK), MechanicCode(feasible=True, code=GLIDE))
    assert mechanics["glide"].code == GLIDE and mechanics["glide"].missing is None and mechanics["glide"].kind is None
    assert "holding W moved only 0.0 m" in llm.calls[1][1][-1].content
    assert mechanics["ride"].code is None  # catalog mechanics are left to the tuning stage


async def test_a_mechanic_stays_flagged_when_it_is_not_feasible_or_never_passes():
    mechanics, _ = await built(MechanicCode(feasible=False))
    assert mechanics["glide"].code is None and mechanics["glide"].missing == "gliding"
    assert mechanics["glide"].kind == "board"
    mechanics, _ = await built(*[MechanicCode(feasible=True, code="while (true) {}")] * 3)
    assert mechanics["glide"].code is None


async def test_a_malformed_draft_costs_an_attempt_not_the_job():
    mechanics, _ = await built({"feasible": "maybe"}, MechanicCode(feasible=True, code=GLIDE))
    assert mechanics["glide"].code == GLIDE


async def test_a_refused_draft_leaves_the_mechanic_flagged():
    mechanics, _ = await built(ModelRefusalError("declined"))
    assert mechanics["glide"].code is None and mechanics["glide"].missing == "gliding"
