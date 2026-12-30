import shutil

import pytest
from fakes import ScriptedLLM
from langchain_core.exceptions import ModelRefusalError

from laken_agent.building import MechanicCode, build_mechanics
from laken_agent.manifest import Check, compile_manifest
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
    return {m.id: m for m in (await build_mechanics(manifest(), None, llm)).mechanics}, llm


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


BRAKE = "function step(s, i, w) { return { speed: i.forward ? 10 : i.back ? 0 : s.speed, yaw: s.yaw, vy: null }; }"


def saved(**update):
    """The manifest from a previous Generate, with gliding already built."""
    old = manifest()
    glide = next(m for m in old.mechanics if m.id == "glide")
    glide = glide.model_copy(
        update={"kind": None, "missing": None, "code": GLIDE, "gear": "wings", "built": ["gliding"], **update}
    )
    return old.model_copy(update={"mechanics": [glide]}).model_dump(mode="json")


def with_requests(*requests):
    m = manifest()
    return m.model_copy(
        update={
            "mechanics": [
                x.model_copy(update={"requests": list(requests) if x.id == "glide" else []}) for x in m.mechanics
            ]
        }
    )


async def test_built_code_is_kept_until_something_new_is_asked_for():
    llm = ScriptedLLM({MechanicCode: []})
    glide = next(m for m in (await build_mechanics(manifest(), saved(), llm)).mechanics if m.id == "glide")
    assert not llm.calls and glide.code == GLIDE and glide.gear == "wings"


async def test_a_request_edits_the_current_code_and_must_pass_its_checks():
    brake = {"name": "S brakes", "keys": ["back"], "start_speed": 10, "expect": "slower"}
    llm = ScriptedLLM({MechanicCode: [MechanicCode(feasible=True, code=BRAKE, checks=[brake], gear="board")]})
    out = await build_mechanics(with_requests("S brakes"), saved(), llm)
    glide = next(m for m in out.mechanics if m.id == "glide")
    assert GLIDE in llm.calls[0][1][-1].content  # the model changes the current code
    assert glide.code == BRAKE and glide.built == ["gliding", "S brakes"] and glide.gear == "board"


async def test_an_edit_must_still_pass_the_checks_of_earlier_requests():
    turn = Check(name="A turns", keys=["left"], expect="turns")
    llm = ScriptedLLM({MechanicCode: [MechanicCode(feasible=True, code=BRAKE)] * 3})
    out = await build_mechanics(with_requests("S brakes"), saved(checks=[turn]), llm)
    glide = next(m for m in out.mechanics if m.id == "glide")
    assert glide.code == GLIDE and "A turns" in glide.failed["S brakes"]


async def test_a_request_that_never_passes_keeps_the_previous_code():
    rise = {"name": "Space flies", "keys": ["back"], "expect": "faster"}
    stuck = MechanicCode(
        feasible=True,
        code=STUCK.replace("speed: 0", "speed: i.forward ? 5 : 0").replace("(s)", "(s, i)"),
        checks=[rise],
    )
    llm = ScriptedLLM({MechanicCode: [stuck] * 3})
    out = await build_mechanics(with_requests("fly with Space"), saved(), llm)
    glide = next(m for m in out.mechanics if m.id == "glide")
    assert glide.code == GLIDE and "Space flies" in glide.failed["fly with Space"]
    again = await build_mechanics(
        with_requests("fly with Space"), out.model_dump(mode="json"), ScriptedLLM({MechanicCode: []})
    )
    assert next(m for m in again.mechanics if m.id == "glide").code == GLIDE  # not retried every Generate
