from fakes import ScriptedLLM

from laken_agent import game as game_stage
from laken_agent.changes import Classification, classify
from laken_agent.game import FIRST_BUILD, Edit, GameDraft, ModuleDraft, Review, build_game
from laken_agent.manifest import GameModule, Module, Param, Scenario, compile_manifest
from laken_agent.world.schema import Request, WorldState

CODE = "export default function setup(game, params) { return { state: () => ({}) }; }"
SHOT = {"name": "idle", "expect": "the world", "state": {}, "errors": [], "screenshot": "AAAA"}
PASS = {"problems": [], "scenarios": [SHOT]}
FAIL = {"problems": ["idle: frozen"], "scenarios": []}
SPEED = Param(name="lift_speed", value=4, min=1, max=8, unit="m/s", description="how fast the chairs move")


def manifest(requests=(), mechanics=("lift",)):
    zone = {"id": "slope", "name": "Slope", "biome": "snow"}
    mechs = {m: {"id": m, "name": f"riding the {m}"} for m in mechanics}
    reqs = [r if isinstance(r, dict) else {"module": "lift", "text": r} for r in requests]
    state = WorldState.model_validate({"zones": {"slope": zone}, "mechanics": mechs, "requests": reqs})
    return compile_manifest("proj_x", 1, state, {})


def playtests(monkeypatch, *results):
    """Stands in for playtest.mjs, answering with `results` in order; returns the payloads it got."""
    queue, calls = list(results), []

    def fake(script, payload, timeout):
        calls.append(payload)
        return queue.pop(0)

    async def baseline(base, manifest, scenarios):  # the game before a change: no saved states
        return [m.model_copy(update={"exposes": m.exposes or {}}) for m in base], {}

    monkeypatch.setattr(game_stage, "run_node", fake)
    monkeypatch.setattr(game_stage, "_baseline", baseline)
    return calls


def module(name, code=CODE, params=()):
    return ModuleDraft(name=name, summary=f"the {name}", code=code, params=list(params))


def drafts(*module_lists, scenarios=()):
    answers = [GameDraft(modules=list(ms), controls="E ride", scenarios=list(scenarios)) for ms in module_lists]
    return ScriptedLLM({GameDraft: answers})


def reviews(*verdicts):
    return ScriptedLLM({Review: [Review(approved=a, feedback=f) for a, f in verdicts]})


FULL = [module("core"), module("lift", params=[SPEED])]


async def first_game(monkeypatch, m=None):
    playtests(monkeypatch, PASS)
    return await build_game(m or manifest(), None, "plan", drafts(FULL), reviews((True, "")))


async def test_the_first_build_writes_every_module_after_play_test_and_review(monkeypatch):
    calls = playtests(monkeypatch, FAIL, PASS)
    ride = Scenario(name="ride", module="lift", steps=[{"keys": ["KeyE"], "seconds": 1}], expect="on the lift")
    fixed = [module("lift", code=CODE + "// chairs")]
    writer = drafts(FULL, fixed, scenarios=[ride])
    game = (await build_game(manifest(), None, "plan", writer, reviews((True, "")))).game
    assert [m.name for m in game.modules] == ["core", "lift"] and game.version == 1
    assert game.modules[1].code.endswith("chairs")  # a retry returns only the modules it fixes
    assert game.built == [FIRST_BUILD, "mechanic: lift"] and game.scenarios == [ride]
    assert "frozen" in writer.calls[-1][1][3].content
    assert len(calls) == 2 and game.last_build["kind"] == "rebuild" and game.last_build["attempts"] == 2


async def test_a_retry_sends_only_the_newest_code_not_every_attempt(monkeypatch):
    monkeypatch.setattr(game_stage, "MAX_ATTEMPTS", 3)
    playtests(monkeypatch, PASS, PASS, PASS)
    writer = drafts(FULL, [module("lift", code=CODE + "// chairs")], [module("core")])
    reviewer = reviews((False, "no chairs"), (False, "no seats"), (True, ""))
    await build_game(manifest(), None, "plan", writer, reviewer)
    last = writer.calls[-1][1]
    assert len(last) == 4 and "no seats" in last[3].content and "no chairs" not in last[3].content
    sent = GameDraft.model_validate_json(last[2].content)
    assert sorted(m.name for m in sent.modules) == ["core", "lift"] and sent.modules[1].code.endswith("chairs")


async def test_a_first_build_needs_every_module(monkeypatch):
    playtests(monkeypatch, PASS)
    writer = drafts([module("core")], FULL)
    game = (await build_game(manifest(), None, "plan", writer, reviews((True, "")))).game
    assert "module lift is missing" in writer.calls[-1][1][3].content and len(game.modules) == 2


async def test_nothing_new_reuses_the_game(monkeypatch):
    first = await first_game(monkeypatch)
    again = await build_game(manifest(), first.model_dump(mode="json"), "plan", ScriptedLLM(), ScriptedLLM())
    assert again.game.modules == first.game.modules and again.game.version == 1
    assert again.game.last_build["kind"] == "none"


async def test_a_tune_changes_only_settings_with_a_play_test_and_no_model(monkeypatch):
    first = await first_game(monkeypatch)
    tune = {"module": "lift", "text": "faster lift", "kind": "tune", "modules": ["lift"]}
    tune["settings"] = [{"module": "lift", "param": "lift_speed", "value": 6}]
    calls = playtests(monkeypatch, PASS)
    game = (await build_game(manifest([tune]), first.model_dump(mode="json"), "plan", ScriptedLLM(), None)).game
    assert next(m for m in game.modules if m.name == "lift").params[0].value == 6
    assert [m.code for m in game.modules] == [m.code for m in first.game.modules]
    assert game.version == 2 and game.built[-1] == "lift: faster lift" and game.last_build["kind"] == "tune"
    assert len(calls) == 1 and game.last_build["written_chars"] == 0


async def test_an_edit_rewrites_only_its_modules(monkeypatch):
    first = await first_game(monkeypatch)
    edit = {"module": "lift", "text": "chairs swing", "kind": "edit", "modules": ["lift"]}
    playtests(monkeypatch, PASS)
    writer = drafts([module("lift", code=CODE + "// swing")])
    game = (await build_game(manifest([edit]), first.model_dump(mode="json"), "plan", writer, reviews((True, "")))).game
    task = writer.calls[0][1][1].content
    assert "Current code of lift" in task and "Current code of core" not in task and "chairs swing" in task
    assert [m.name for m in game.modules] == ["core", "lift"]
    assert next(m for m in game.modules if m.name == "lift").code.endswith("swing")
    assert game.version == 2 and game.last_build["kind"] == "edit"


async def test_a_failed_edit_keeps_the_game_and_records_why(monkeypatch):
    first = await first_game(monkeypatch)
    edit = {"module": "lift", "text": "chairs swing", "kind": "edit", "modules": ["lift"]}
    playtests(monkeypatch, *[FAIL] * game_stage.MAX_ATTEMPTS)
    writer = drafts(*[[module("lift", code="x")]] * game_stage.MAX_ATTEMPTS)
    game = (await build_game(manifest([edit]), first.model_dump(mode="json"), "plan", writer, ScriptedLLM())).game
    assert game.modules == first.game.modules and game.version == 1 and "frozen" in game.failed["lift: chairs swing"]


async def test_a_new_mechanic_adds_a_module_and_a_removed_one_drops_it(monkeypatch):
    first = await first_game(monkeypatch)
    playtests(monkeypatch, PASS)
    writer = drafts([module("board")])
    both = manifest(mechanics=("lift", "board"))
    game = (await build_game(both, first.model_dump(mode="json"), "plan", writer, reviews((True, "")))).game
    assert [m.name for m in game.modules] == ["core", "lift", "board"]
    assert "Write or change only these modules: board" in writer.calls[0][1][1].content
    playtests(monkeypatch, PASS)
    only_board = manifest(mechanics=("board",))
    later = await build_game(only_board, {**both.model_dump(mode="json"), "game": game.model_dump()}, "p", None, None)
    assert "lift" not in {m.name for m in later.game.modules} and later.game.changes == ["removed lift"]


async def test_a_rebuild_writes_everything_again(monkeypatch):
    first = await first_game(monkeypatch)
    pivot = {"module": "game", "text": "make it a racing game", "kind": "rebuild"}
    playtests(monkeypatch, PASS)
    writer = drafts(FULL)
    game = (await build_game(manifest([pivot]), first.model_dump(mode="json"), "p", writer, reviews((True, "")))).game
    task = writer.calls[0][1][1].content
    assert "Write or change only these modules: core, lift" in task and "core is the fixed default" in task
    assert game.version == 2
    assert game.last_build["kind"] == "rebuild" and "game: make it a racing game" in game.built


async def test_requests_are_sorted_against_the_game():
    first = Request(module="lift", text="faster")
    assert (await classify(first, GameModule(), [], ScriptedLLM())).kind is None  # the first build has it
    built = GameModule(modules=[Module(name="lift", code=CODE, params=[SPEED])])
    too_fast = [{"module": "lift", "param": "lift_speed", "value": 20}]
    llm = ScriptedLLM({Classification: [Classification(kind="tune", settings=too_fast, note="faster")]})
    tuned = await classify(first, built, [], llm)
    assert tuned.kind == "tune" and tuned.settings[0].value == 8 and tuned.modules == ["lift"]
    unknown = [{"module": "lift", "param": "nope", "value": 1}]
    llm = ScriptedLLM({Classification: [Classification(kind="tune", settings=unknown, note="")]})
    assert (await classify(first, built, [], llm)).kind == "edit"
    fishing = Request(module="fishing", text="bigger fish")
    assert (await classify(fishing, built, [], ScriptedLLM())).kind == "add"


async def test_a_tune_whose_param_an_edit_replaced_becomes_an_edit(monkeypatch):
    first = await first_game(monkeypatch)
    tune = {"module": "lift", "text": "faster", "kind": "tune", "modules": ["lift"]}
    tune["settings"] = [{"module": "lift", "param": "chair_speed", "value": 6}]  # not a param of the lift any more
    playtests(monkeypatch, PASS)
    writer = drafts([module("lift")])
    game = (await build_game(manifest([tune]), first.model_dump(mode="json"), "p", writer, reviews((True, "")))).game
    assert writer.calls and game.last_build["kind"] == "edit"


async def test_a_part_added_by_request_is_kept_without_a_mechanic(monkeypatch):
    first = await first_game(monkeypatch)
    board = {"module": "game", "text": "add a scoreboard", "kind": "add", "modules": ["scoreboard"]}
    playtests(monkeypatch, PASS)
    m = manifest([board])
    game = await build_game(m, first.model_dump(mode="json"), "p", drafts([module("scoreboard")]), reviews((True, "")))
    again = await build_game(m, game.model_dump(mode="json"), "p", None, None)
    assert "scoreboard" in {x.name for x in again.game.modules} and again.game.last_build["kind"] == "none"


async def test_an_edit_can_send_changed_lines_instead_of_the_module(monkeypatch):
    first = await first_game(monkeypatch)
    playtests(monkeypatch, PASS)
    req = {"module": "lift", "text": "let the chairs sway", "kind": "edit", "modules": ["lift"]}
    bad = ModuleDraft(name="lift", edits=[Edit(find="nope", replace="x")])
    good = ModuleDraft(name="lift", edits=[Edit(find="return {", replace="const sway = 1; return {")])
    writer = drafts([bad], [good])
    game = (await build_game(manifest([req]), first.model_dump(mode="json"), "p", writer, reviews((True, "")))).game
    lift = next(m for m in game.modules if m.name == "lift")
    assert "const sway = 1; return {" in lift.code and lift.params == [SPEED] and lift.summary == "the lift"
    assert "find text isn't in the current code" in writer.calls[-1][1][3].content
    assert game.last_build["written_chars"] < len(CODE)


async def test_an_older_games_dialogue_module_is_dropped_for_the_story_system(monkeypatch):
    first = await first_game(monkeypatch)
    old = first.model_dump(mode="json")
    old["game"]["modules"].append(module("dialogue").model_dump(mode="json"))
    playtests(monkeypatch, PASS)
    game = (await build_game(manifest(), old, "plan", ScriptedLLM(), reviews((True, "")))).game
    assert [m.name for m in game.modules] == ["core", "lift"]


async def test_core_is_the_fixed_controller_until_a_request_needs_more(monkeypatch):
    playtests(monkeypatch, PASS)
    built = await build_game(manifest(), None, "plan", drafts([module("lift", params=[SPEED])]), reviews((True, "")))
    core = built.game.modules[0]
    assert core.name == "core" and core.code == "" and "camera_distance" in [p.name for p in core.params]
    tune = {"module": "game", "text": "camera further back", "kind": "tune", "modules": ["core"]}
    tune["settings"] = [{"module": "core", "param": "camera_distance", "value": 12}]
    playtests(monkeypatch, PASS)
    game = (await build_game(manifest([tune]), built.model_dump(mode="json"), "plan", ScriptedLLM(), None)).game
    assert next(p.value for p in game.modules[0].params if p.name == "camera_distance") == 12
    assert game.modules[0].code == "" and game.last_build["kind"] == "tune"


def test_node_errors_keep_their_message_whatever_the_code_page(tmp_path, monkeypatch):
    import pytest

    from laken_agent import node

    script = 'process.stderr.write("══ browser missing"); process.exit(1);'
    (tmp_path / "fails.mjs").write_text(script, encoding="utf-8")
    monkeypatch.setattr(node, "VIEWER", tmp_path)
    with pytest.raises(node.NodeError, match="browser missing"):
        node.run_node("fails.mjs", "{}")
