from fakes import HashEmbedding, ScriptedLLM
from langchain_core.exceptions import OutputParserException

from laken_agent.graph.build import EditDraft, RouteDecision
from laken_agent.runtime import build_memory_runtime
from laken_agent.world.brief import CreativeBrief

EDIT = RouteDecision(intent="edit")
ZONE = {"op": "ADD_ZONE", "zone": {"id": "cove", "name": "Cove", "biome": "coast"}}
SMITH = {"op": "ADD_ENTITY", "entity": {"id": "npc_smith", "zone_id": "cove", "type": "npc", "name": "Smith"}}
STYLE = {"op": "LOCK_RULE", "rule": {"id": "style_cel", "category": "art_style", "text": "Cel-shaded"}}


def patch(summary, *ops):
    return {"summary": summary, "ops": list(ops)}


def runtime(llm, attempts=3):
    return build_memory_runtime(llm, HashEmbedding(size=16), max_draft_attempts=attempts)


async def built_project(rt):
    pid = await rt.repo.create_project("t")
    await rt.repo.save_brief(pid, CreativeBrief(status="built"))
    return pid


async def test_edit_commits_patch_and_indexes_rules():
    llm = ScriptedLLM({RouteDecision: [EDIT], EditDraft: [patch("Added a cove with a smith", ZONE, SMITH, STYLE)]})
    rt = runtime(llm)
    pid = await built_project(rt)
    result = await rt.runner.send(pid, "Make a cel-shaded cove with a blacksmith")
    assert result.outcome["version"] == 1 and result.outcome["summary"] == "Added a cove with a smith"
    assert "version 1" in result.replies[0]
    version, world = await rt.repo.get_state(pid)
    assert version == 1 and set(world.entities) == {"npc_smith"}
    assert [r.id for r in await rt.memory.relevant_rules(pid, "style")] == ["style_cel"]


async def test_invalid_patch_is_redrafted_with_errors():
    bad = patch("smith", SMITH)
    llm = ScriptedLLM({RouteDecision: [EDIT], EditDraft: [bad, patch("ok", ZONE, SMITH)]})
    rt = runtime(llm)
    pid = await built_project(rt)
    result = await rt.runner.send(pid, "add a smith")
    assert result.outcome["status"] == "committed"
    drafts = [msgs for name, msgs in llm.calls if name == "EditDraft"]
    assert "unknown zone 'cove'" in drafts[1][0].content


async def test_gives_up_after_max_attempts():
    bad = patch("smith", SMITH)
    llm = ScriptedLLM({RouteDecision: [EDIT], EditDraft: [bad, OutputParserException("garbled")]})
    rt = runtime(llm, attempts=2)
    pid = await built_project(rt)
    result = await rt.runner.send(pid, "add a smith")
    assert result.outcome["status"] == "failed"
    assert "couldn't turn that into a valid change" in result.replies[0]
    assert (await rt.repo.get_state(pid))[0] == 0


async def test_clarify_interrupt_then_resume():
    ask = RouteDecision(intent="clarify", clarifying_question="Which biome?")
    llm = ScriptedLLM({RouteDecision: [ask, EDIT], EditDraft: [patch("cove", ZONE)]})
    rt = runtime(llm)
    pid = await built_project(rt)
    first = await rt.runner.send(pid, "make a zone")
    assert first.interrupt == {"type": "clarify", "question": "Which biome?"}
    assert first.outcome is None
    second = await rt.runner.resume(pid, first.thread_id, "coast")
    assert second.outcome["version"] == 1
    assert second.replies[0] == "Which biome?"


async def test_destructive_edit_needs_confirmation():
    remove = patch("Removed the smith", {"op": "REMOVE_ENTITY", "entity_id": "npc_smith"})
    llm = ScriptedLLM({RouteDecision: [EDIT, EDIT, EDIT], EditDraft: [patch("setup", ZONE, SMITH), remove, remove]})
    rt = runtime(llm)
    pid = await built_project(rt)
    setup = await rt.runner.send(pid, "setup")

    pending = await rt.runner.send(pid, "remove the smith", setup.thread_id)
    assert pending.interrupt["type"] == "confirm"
    declined = await rt.runner.resume(pid, setup.thread_id, "no")
    assert declined.outcome == {"status": "cancelled"}
    assert "npc_smith" in (await rt.repo.get_state(pid))[1].entities

    await rt.runner.send(pid, "remove the smith", setup.thread_id)
    approved = await rt.runner.resume(pid, setup.thread_id, {"approved": True})
    assert approved.outcome["version"] == 2
    assert "npc_smith" not in (await rt.repo.get_state(pid))[1].entities


async def test_new_mechanic_is_confirmed_before_it_is_saved():
    race = {"op": "SET_MECHANIC", "mechanic": {"id": "race", "name": "racing", "spec": "1 km course, 4 rivals"}}
    gate = {"op": "ADD_ENTITY", "entity": {"id": "race_start", "zone_id": "cove", "type": "landmark", "name": "Start"}}
    llm = ScriptedLLM(
        {RouteDecision: [EDIT, EDIT], EditDraft: [patch("setup", ZONE), patch("Added a race", race, gate)]}
    )
    rt = runtime(llm)
    pid = await built_project(rt)
    setup = await rt.runner.send(pid, "setup")
    pending = await rt.runner.send(pid, "add a race", setup.thread_id)
    assert pending.interrupt["type"] == "confirm" and pending.interrupt["adds"] == ["racing"]
    approved = await rt.runner.resume(pid, setup.thread_id, "yes")
    assert approved.outcome["version"] == 2
    assert (await rt.repo.get_state(pid))[1].mechanics["race"].spec == "1 km course, 4 rivals"


async def test_answer_path_changes_nothing():
    llm = ScriptedLLM({RouteDecision: [RouteDecision(intent="answer")]}, answers=["The world is empty so far."])
    rt = runtime(llm)
    pid = await built_project(rt)
    result = await rt.runner.send(pid, "what's in my world?")
    assert result.replies == ["The world is empty so far."]
    assert (await rt.repo.get_state(pid))[0] == 0


async def test_answer_with_content_blocks_is_plain_text():
    blocks = [{"type": "text", "text": "Hello "}, {"type": "text", "text": "there"}]
    rt = runtime(ScriptedLLM({RouteDecision: [RouteDecision(intent="answer")]}, answers=[blocks]))
    pid = await built_project(rt)
    assert (await rt.runner.send(pid, "hi")).replies == ["Hello there"]


async def test_string_false_in_approval_dict_is_not_consent():
    from laken_agent.graph.build import _is_approval

    assert not _is_approval({"approved": "false"})
    assert not _is_approval({"approved": "no"})
    assert _is_approval({"approved": "yes"}) and _is_approval({"approved": True})


def test_last_human_text_is_plain_str():
    from langchain_core.messages import HumanMessage

    from laken_agent.graph.build import _last_human_text

    assert type(_last_human_text([HumanMessage("hello")])) is str


async def test_commit_without_mode_from_older_checkpoint():
    rt = runtime(ScriptedLLM({RouteDecision: [EDIT], EditDraft: [patch("cove", ZONE)]}))
    pid = await built_project(rt)
    graph_state = {"project_id": pid, "draft": patch("cove", ZONE), "messages": []}
    result = await rt.runner.graph.nodes["commit"].ainvoke(graph_state)
    assert result["outcome"]["status"] == "committed"


async def test_edit_updates_plan_and_rewrites_conflicting_rule():
    setup = patch("setup", ZONE, SMITH, STYLE)
    restyle = {
        **patch("Now watercolor", {**STYLE, "rule": {**STYLE["rule"], "text": "Watercolor"}}),
        "plan": {"art_style": "watercolor"},
    }
    llm = ScriptedLLM({RouteDecision: [EDIT, EDIT], EditDraft: [setup, restyle]})
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    await rt.repo.save_brief(pid, CreativeBrief(art_style="cel-shaded", premise="cove", status="built"))
    first = await rt.runner.send(pid, "set it up")
    assert (await rt.repo.get_brief(pid)).art_style == "cel-shaded"
    await rt.runner.send(pid, "make it watercolor instead", first.thread_id)
    brief = await rt.repo.get_brief(pid)
    assert (brief.art_style, brief.premise, brief.status) == ("watercolor", "cove", "built")
    _, world = await rt.repo.get_state(pid)
    assert [r.text for r in world.rules.values()] == ["Watercolor"]
    draft_call = [msgs for name, msgs in llm.calls if name == "EditDraft"][1]
    assert "art_style: cel-shaded" in draft_call[0].content


def _with_game(pid, *modules):
    game = {"contract": 3, "version": 1, "modules": [{"name": m, "code": "x"} for m in modules]}
    return {"project_id": pid, "world_version": 0, "zones": [], "instances": [], "quests": [], "dialogues": []}, game


async def test_requests_are_saved_with_their_kind_and_the_reply_says_what_generate_does():
    from laken_agent.changes import Classification

    lift = {"op": "SET_MECHANIC", "mechanic": {"id": "lift", "name": "riding the lift"}}
    ask = {"op": "ADD_REQUEST", "module": "lift", "text": "chairs swing in the wind"}
    sorted_as = Classification(kind="edit", modules=["lift"], note="The lift's code is rewritten.")
    llm = ScriptedLLM({RouteDecision: [EDIT], EditDraft: [patch("Swinging chairs", ZONE, lift, ask)]})
    llm.structured[Classification] = [sorted_as]
    rt = runtime(llm)
    pid = await built_project(rt)
    manifest, game = _with_game(pid, "core", "lift", "dialogue")
    await rt.jobs.publish(pid, 0, {**manifest, "rules": [], "game": game})
    pending = await rt.runner.send(pid, "make the chairs swing")
    assert pending.interrupt["adds"] == ["riding the lift"]
    result = await rt.runner.resume(pid, pending.thread_id, "yes")
    _, world = await rt.repo.get_state(pid)
    assert [(r.text, r.kind, r.modules) for r in world.requests] == [("chairs swing in the wind", "edit", ["lift"])]
    assert "On the next Generate" in result.replies[0] and "only the lift part is rewritten" in result.replies[0]
