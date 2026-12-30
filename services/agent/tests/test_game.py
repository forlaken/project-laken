from fakes import ScriptedLLM

from laken_agent import game as game_stage
from laken_agent.game import FIRST_BUILD, GameCode, Review, build_game
from laken_agent.manifest import Scenario, compile_manifest
from laken_agent.world.schema import WorldState

CODE = "export default function start() { return { state: () => ({}) }; }"
SHOT = {"name": "idle", "expect": "the world", "state": {}, "errors": [], "screenshot": "AAAA"}
PASS = {"problems": [], "scenarios": [SHOT]}


def manifest(requests=()):
    zone = {"id": "court", "name": "Court", "biome": "village"}
    hoops = {"id": "hoops", "name": "basketball", "kind": None, "requests": list(requests)}
    state = WorldState.model_validate({"zones": {"court": zone}, "mechanics": {"hoops": hoops}})
    return compile_manifest("proj_x", 1, state, {})


def playtests(monkeypatch, *results):
    """Stands in for playtest.mjs, answering with `results` in order; returns the payloads it got."""
    queue, calls = list(results), []

    def fake(script, payload, timeout):
        calls.append(payload)
        return queue.pop(0)

    monkeypatch.setattr(game_stage, "run_node", fake)
    return calls


def drafts(*codes, scenarios=()):
    return ScriptedLLM({GameCode: [GameCode(code=c, controls="Space shoot", scenarios=list(scenarios)) for c in codes]})


def reviews(*verdicts):
    return ScriptedLLM({Review: [Review(approved=a, feedback=f) for a, f in verdicts]})


async def test_a_draft_ships_only_after_the_play_test_and_review_pass(monkeypatch):
    calls = playtests(monkeypatch, {"problems": ["idle: boom"], "scenarios": []}, PASS, PASS)
    shoot = Scenario(name="shoot", steps=[{"keys": ["Space"], "seconds": 1}], expect="the ball flies")
    writer = drafts("bad", "meh", CODE, scenarios=[shoot])
    reviewer = reviews((False, "no hoop"), (True, ""))
    game = (await build_game(manifest(), None, "a basketball game", writer, reviewer)).game
    assert game.code == CODE and game.built[0] == FIRST_BUILD and game.scenarios == [shoot]
    feedback = [m.content for m in writer.calls[-1][1][3::2]]  # after each AI draft
    assert "idle: boom" in feedback[0] and "no hoop" in feedback[1]
    assert len(calls) == 3


async def test_the_game_is_kept_and_only_new_requests_are_built(monkeypatch):
    playtests(monkeypatch, PASS)
    first = await build_game(manifest(), None, "plan", drafts(CODE), reviews((True, "")))
    previous = first.model_dump(mode="json")
    again = await build_game(manifest(), previous, "plan", ScriptedLLM(), ScriptedLLM())
    assert again.game == first.game  # nothing new: no model call
    playtests(monkeypatch, *[{"problems": ["idle: frozen"], "scenarios": []}] * game_stage.MAX_ATTEMPTS)
    edit = drafts(*["x"] * game_stage.MAX_ATTEMPTS)
    failed = await build_game(manifest(["dunking"]), previous, "plan", edit, ScriptedLLM())
    assert failed.game.code == CODE and "frozen" in failed.game.failed["basketball (hoops): dunking"]
    assert "Current code" in edit.calls[0][1][1].content and "dunking" in edit.calls[0][1][1].content


async def test_a_failed_first_build_is_retried_next_time(monkeypatch):
    playtests(monkeypatch, *[{"problems": ["idle: start() didn't finish"], "scenarios": []}] * game_stage.MAX_ATTEMPTS)
    writer = drafts(*["x"] * game_stage.MAX_ATTEMPTS)
    first = await build_game(manifest(["dunking"]), None, "plan", writer, ScriptedLLM())
    first_manifest, game = first.model_dump(mode="json"), first.game
    assert game.code is None and game.failed == {} and "start() didn't finish" in game.problem
    playtests(monkeypatch, PASS)
    retry = drafts(CODE)
    later = await build_game(
        manifest(["dunking"]), {**first_manifest, "game": game.model_dump()}, "plan", retry, reviews((True, ""))
    )
    assert later.game.built == [FIRST_BUILD, "basketball (hoops)", "basketball (hoops): dunking"]


async def test_a_new_mechanic_is_added_to_the_game(monkeypatch):
    playtests(monkeypatch, PASS, PASS)
    first = await build_game(manifest(), None, "plan", drafts(CODE), reviews((True, "")))
    zone = {"id": "court", "name": "Court", "biome": "village"}
    both = {
        "hoops": {"id": "hoops", "name": "basketball", "kind": None},
        "skate": {"id": "skate", "name": "skating", "kind": None},
    }
    bigger = compile_manifest("proj_x", 2, WorldState.model_validate({"zones": {"court": zone}, "mechanics": both}), {})
    writer = drafts(CODE)
    game = (await build_game(bigger, first.model_dump(mode="json"), "plan", writer, reviews((True, "")))).game
    assert "skating (skate)" in writer.calls[0][1][1].content and game.built[-1] == "skating (skate)"
