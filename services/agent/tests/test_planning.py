from fakes import HashEmbedding, ScriptedLLM

from laken_agent.graph.build import RouteDecision
from laken_agent.runtime import build_memory_runtime
from laken_agent.world.brief import CreativeBrief, PlanTurn
from laken_agent.world.schema import WorldPatch

FULL = {
    "premise": "Find the lost lure",
    "genre_tone": "cozy fantasy",
    "art_style": "watercolor",
    "setting": "a misty lake",
    "starting_area": "a fishing village",
    "player_character": "a young angler",
    "main_quest": "recover the lucky lure",
    "key_characters": ["Old fisherman Bram"],
    "mechanics": "fishing from the dock",
}
BUILD = {
    "summary": "Built the village",
    "ops": [
        {"op": "ADD_ZONE", "zone": {"id": "village", "name": "Village", "biome": "village"}},
        {"op": "ADD_ENTITY", "entity": {"id": "npc_bram", "zone_id": "village", "type": "npc", "name": "Bram"}},
        {"op": "ADD_ENTITY", "entity": {"id": "hero_angler", "zone_id": "village", "type": "hero", "name": "Angler"}},
        {"op": "ADD_ENTITY", "entity": {"id": "item_lure", "zone_id": "village", "type": "item", "name": "Lure"}},
        {
            "op": "ADD_QUEST",
            "quest": {"id": "quest_lure", "title": "Find the lure", "giver": "npc_bram", "target_entity": "item_lure"},
        },
        {"op": "LOCK_RULE", "rule": {"id": "style", "category": "art_style", "text": "Watercolor"}},
    ],
}


def runtime(llm):
    return build_memory_runtime(llm, HashEmbedding(size=16))


def test_brief_missing_and_merge():
    brief = CreativeBrief(premise="p", key_characters=["a"])
    assert "the art style" in brief.missing() and "the premise" not in brief.missing()
    assert "the core gameplay" in brief.missing()
    merged = brief.merge(PlanTurn(art_style="watercolor", reply="nice"))
    assert merged.premise == "p" and merged.art_style == "watercolor" and merged.key_characters == ["a"]
    assert not CreativeBrief(**FULL).missing()


async def test_interview_continues_while_items_missing():
    llm = ScriptedLLM({PlanTurn: [PlanTurn(premise="lake game", reply="Love it! What art style?")]})
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    result = await rt.runner.send(pid, "a game about a misty lake")
    assert result.replies == ["Love it! What art style?"] and result.phase == "interviewing"
    assert (await rt.repo.get_brief(pid)).premise == "lake game"
    assert (await rt.repo.get_state(pid))[0] == 0
    assert [name for name, _ in llm.calls] == ["PlanTurn"]


async def test_build_request_before_summary_does_not_build():
    turns = [PlanTurn(**FULL, ready_to_build=True, reply="Here's the plan... build it?", summarized=True)]
    rt = runtime(ScriptedLLM({PlanTurn: turns}))
    pid = await rt.repo.create_project("t")
    result = await rt.runner.send(pid, "everything at once, build it")
    assert result.phase == "review" and result.outcome is None
    assert (await rt.repo.get_state(pid))[0] == 0


async def test_build_request_without_summary_shows_the_plan_instead_of_claiming_a_build():
    turns = [PlanTurn(**FULL, ready_to_build=True, reply="Building it now!")]
    rt = runtime(ScriptedLLM({PlanTurn: turns}))
    pid = await rt.repo.create_project("t")
    result = await rt.runner.send(pid, "everything at once, build it")
    assert result.phase == "review" and result.outcome is None
    assert result.replies[0].startswith("Here's the plan") and "Find the lost lure" in result.replies[0]
    assert (await rt.repo.get_state(pid))[0] == 0


async def test_unsummarized_complete_plan_stays_in_interview():
    rt = runtime(ScriptedLLM({PlanTurn: [PlanTurn(**FULL, reply="Great, and what about music?")]}))
    pid = await rt.repo.create_project("t")
    assert (await rt.runner.send(pid, "here is everything")).phase == "interviewing"


async def test_review_changes_then_build():
    llm = ScriptedLLM(
        {
            PlanTurn: [
                PlanTurn(**FULL, summarized=True, reply="Plan: ... Anything to add, or shall I build?"),
                PlanTurn(mood="foggy dawn", reply="Added foggy dawns. Anything else, or build?"),
                PlanTurn(ready_to_build=True, reply="Building now!"),
            ],
            WorldPatch: [BUILD],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "all the details")
    assert first.phase == "review"
    second = await rt.runner.send(pid, "make it foggy at dawn", first.thread_id)
    assert second.phase == "review" and (await rt.repo.get_brief(pid)).mood == "foggy dawn"
    third = await rt.runner.send(pid, "build it", first.thread_id)
    assert third.outcome["status"] == "committed" and third.outcome["version"] == 1
    assert third.phase == "built" and "world is ready" in third.replies[-1]
    build_call = next(msgs for name, msgs in llm.calls if name == "WorldPatch")
    assert "foggy dawn" in build_call[0].content and "approved" in build_call[0].content
    assert [r.id for r in await rt.memory.relevant_rules(pid, "style")] == ["style"]


async def test_after_build_uses_edit_flow():
    rt = runtime(ScriptedLLM({RouteDecision: [RouteDecision(intent="answer")]}, answers=["Bram lives here."]))
    pid = await rt.repo.create_project("t")
    await rt.repo.save_brief(pid, CreativeBrief(**FULL, status="built"))
    assert (await rt.runner.send(pid, "who lives here?")).replies == ["Bram lives here."]


async def test_existing_world_without_brief_skips_planning():
    rt = runtime(ScriptedLLM({RouteDecision: [RouteDecision(intent="answer")]}, answers=["ok"]))
    pid = await rt.repo.create_project("t")
    await rt.repo.commit_patch(pid, WorldPatch.model_validate(BUILD))
    assert (await rt.runner.send(pid, "hi")).replies == ["ok"]


async def test_build_without_hero_or_quest_is_redrafted():
    incomplete = {"summary": "zone only", "ops": BUILD["ops"][:2]}
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldPatch: [incomplete, BUILD],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    result = await rt.runner.send(pid, "build it", first.thread_id)
    assert result.outcome["status"] == "committed"
    redraft = [msgs for name, msgs in llm.calls if name == "WorldPatch"][1]
    assert "needs a hero" in redraft[0].content and "needs the main quest" in redraft[0].content


async def test_saved_world_with_unfinished_brief_uses_edit_flow():
    rt = runtime(ScriptedLLM({RouteDecision: [RouteDecision(intent="answer")]}, answers=["ok"]))
    pid = await rt.repo.create_project("t")
    await rt.repo.commit_patch(pid, WorldPatch.model_validate(BUILD))
    await rt.repo.save_brief(pid, CreativeBrief(**FULL, status="review"))
    assert (await rt.runner.send(pid, "build it")).replies == ["ok"]


async def test_rollback_to_empty_world_keeps_planning():
    rt = runtime(ScriptedLLM({PlanTurn: [PlanTurn(premise="lake", reply="Tell me more")]}))
    pid = await rt.repo.create_project("t")
    await rt.repo.rollback(pid, 0)
    assert (await rt.runner.send(pid, "a lake game")).phase == "interviewing"


async def test_rollback_restores_the_plan_of_that_version():
    rt = runtime(ScriptedLLM())
    pid = await rt.repo.create_project("t")
    await rt.repo.commit_patch(pid, WorldPatch.model_validate(BUILD))
    await rt.repo.save_brief(pid, CreativeBrief(**FULL, status="built"))
    await rt.repo.commit_patch(
        pid,
        WorldPatch.model_validate(
            {
                "summary": "rule",
                "ops": [{"op": "LOCK_RULE", "rule": {"id": "r2", "category": "lore", "text": "Hunting"}}],
            }
        ),
    )
    await rt.repo.save_brief(pid, CreativeBrief(**{**FULL, "premise": "hunting"}, status="built"))
    await rt.repo.rollback(pid, 1)
    assert (await rt.repo.get_brief(pid)).premise == FULL["premise"]
    await rt.repo.rollback(pid, 2)
    assert (await rt.repo.get_brief(pid)).premise == "hunting"


async def test_build_request_with_an_incomplete_plan_asks_for_what_is_missing():
    partial = {k: v for k, v in FULL.items() if k != "main_quest"}
    turns = [PlanTurn(**partial, ready_to_build=True, reply="Building it now!")]
    rt = runtime(ScriptedLLM({PlanTurn: turns}))
    pid = await rt.repo.create_project("t")
    result = await rt.runner.send(pid, "just build it")
    assert result.replies == [
        "Before I build, I still need the main goal or first quest. Tell me, or I can pick something."
    ]
    assert (await rt.repo.get_state(pid))[0] == 0
