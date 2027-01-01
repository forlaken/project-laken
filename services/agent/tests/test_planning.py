from fakes import HashEmbedding, ScriptedLLM

from laken_agent.graph import progress
from laken_agent.graph.build import RouteDecision, built_in
from laken_agent.runtime import build_memory_runtime
from laken_agent.world.brief import (
    CreativeBrief,
    DraftArea,
    DraftChallenge,
    DraftPerson,
    DraftPlace,
    MechanicSpec,
    PlanTurn,
    WorldDraft,
)
from laken_agent.world.schema import WorldPatch, WorldState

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

DRAFT = WorldDraft(
    areas=[
        DraftArea(
            name="Village",
            description="Stilt houses over the misty lake",
            places=[DraftPlace(name="Tackle shop", kind="shop", description="Rods and bait", sells="bait")],
            people=[DraftPerson(role="old fisherman", character="Bram", routine="Fishes at dawn")],
        )
    ],
    mechanics=[MechanicSpec(name="fishing from the dock", spec="Cast, wait for a bite, reel against line tension")],
    challenges=[
        DraftChallenge(name="Biggest catch", mechanic="fishing from the dock", summary="Run by the dockmaster")
    ],
    questions=["Who stole the lure?"],
)
CORE = {
    "summary": "A misty fishing village",
    "ops": [
        BUILD["ops"][0],
        {"op": "ADD_ENTITY", "entity": {"id": "area_village", "zone_id": "village", "type": "area", "name": "Village"}},
        BUILD["ops"][2],
        BUILD["ops"][5],
        {"op": "SET_MECHANIC", "mechanic": {"id": "fishing", "name": "Fishing from the dock", "spec": "Cast, reel"}},
    ],
}
BRAM = {**BUILD["ops"][1]["entity"], "id": "area_village_bram", "behavior": {"activity": "idle"}}
AREA = {
    "summary": "The village",
    "ops": [
        {"op": "ADD_ENTITY", "entity": BRAM},
        {"op": "SET_ECONOMY", "economy": {"currency": "shells"}},
        {"op": "SET_GOOD", "good": {"id": "area_village_bait", "name": "Bait", "price": 2}},
        {
            "op": "SET_SHOP",
            "shop": {
                "id": "area_village_tackle",
                "name": "Tackle shop",
                "keeper": "area_village_bram",
                "stock": [{"good": "area_village_bait"}],
            },
        },
    ],
}
QUESTS = {
    "summary": "The lure quest",
    "ops": [
        BUILD["ops"][3],
        {"op": "ADD_QUEST", "quest": {**BUILD["ops"][4]["quest"], "giver": "area_village_bram"}},
        {
            "op": "ADD_QUEST",
            "quest": {
                "id": "biggest_catch",
                "title": "Biggest catch",
                "giver": "area_village_bram",
                "steps": [{"kind": "event", "target": "biggest_catch_landed"}],
            },
        },
        {
            "op": "SET_DIALOGUE",
            "dialogue": {
                "id": "diag_bram",
                "entity_id": "area_village_bram",
                "start_node": "hello",
                "nodes": [{"id": "hello", "speaker": "area_village_bram", "text": "Find my lure."}],
            },
        },
        {"op": "UPDATE_ENTITY", "entity_id": "area_village_bram", "dialogue_graph_id": "diag_bram"},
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
    rt = runtime(ScriptedLLM({PlanTurn: turns, WorldDraft: [DRAFT]}))
    pid = await rt.repo.create_project("t")
    result = await rt.runner.send(pid, "everything at once, build it")
    assert result.phase == "review" and result.outcome is None
    reply = result.replies[0]
    assert "Tackle shop (shop, sells bait)" in reply and "reel against line tension" in reply
    assert "Bram, old fisherman: Fishes at dawn" in reply and "Who stole the lure?" in reply
    assert (await rt.repo.get_brief(pid)).draft == DRAFT
    assert (await rt.repo.get_state(pid))[0] == 0


async def test_build_request_without_summary_shows_the_plan_instead_of_claiming_a_build():
    turns = [PlanTurn(**FULL, ready_to_build=True, reply="Building it now!")]
    rt = runtime(ScriptedLLM({PlanTurn: turns, WorldDraft: [DRAFT]}))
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
            WorldDraft: [DRAFT, DRAFT],
            WorldPatch: [CORE, AREA, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "all the details")
    assert first.phase == "review"
    second = await rt.runner.send(pid, "make it foggy at dawn", first.thread_id)
    assert second.phase == "review" and (await rt.repo.get_brief(pid)).mood == "foggy dawn"
    assert "Tackle shop" in second.replies[-1], "a changed plan shows its redrawn world draft"
    third = await rt.runner.send(pid, "build it", first.thread_id)
    assert third.outcome["status"] == "committed" and third.outcome["version"] == 1
    assert third.phase == "built" and "world is ready" in third.replies[-1]
    core, area, quests = [msgs[0].content for name, msgs in llm.calls if name == "WorldPatch"]
    assert "foggy dawn" in core and "approved" in core and "Tackle shop" in core
    assert 'area_village ("Village")' in area and '"area_village_"' in area
    assert "ADD_QUEST for the main quest" in quests and "area_village_bram" in quests
    world = (await rt.repo.get_state(pid))[1]
    assert {"area_village", "area_village_bram", "item_lure"} <= set(world.entities) and "quest_lure" in world.quests
    assert [r.id for r in await rt.memory.relevant_rules(pid, "style")] == ["style"]


async def test_changing_the_plan_while_asking_to_build_shows_the_redrawn_draft_first():
    llm = ScriptedLLM(
        {
            PlanTurn: [
                PlanTurn(**FULL, summarized=True, reply="Plan..."),
                PlanTurn(mood="stormy", ready_to_build=True, reply="Building now!"),
            ],
            WorldDraft: [DRAFT, DRAFT],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    second = await rt.runner.send(pid, "make it stormy and build it", first.thread_id)
    assert second.phase == "review" and second.outcome is None and "Tackle shop" in second.replies[-1]
    assert "WorldPatch" not in [name for name, _ in llm.calls]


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
    no_hero = {"summary": "zone only", "ops": [op for op in CORE["ops"] if op is not BUILD["ops"][2]]}
    no_quest = {"summary": "only the item", "ops": [BUILD["ops"][3]]}
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT],
            WorldPatch: [no_hero, CORE, AREA, no_quest, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    result = await rt.runner.send(pid, "build it", first.thread_id)
    assert result.outcome["status"] == "committed"
    prompts = [msgs[0].content for name, msgs in llm.calls if name == "WorldPatch"]
    assert "needs a hero" in prompts[1] and "needs the main quest" in prompts[4]
    assert "The patch to fix" in prompts[1] and "zone only" in prompts[1]  # the retry fixes, not redrafts
    assert "The patch to fix" not in prompts[0]


async def test_areas_that_clash_are_drafted_again_on_top_of_each_other():
    core = {
        **CORE,
        "ops": [
            *CORE["ops"],
            {**CORE["ops"][1], "entity": {**CORE["ops"][1]["entity"], "id": "area_dock", "name": "Dock"}},
        ],
    }
    clash = {"summary": "dock", "ops": AREA["ops"]}
    dock = {
        "summary": "dock",
        "ops": [
            {
                "op": "ADD_ENTITY",
                "entity": {"id": "area_dock_pier", "zone_id": "village", "type": "landmark", "name": "Pier"},
            }
        ],
    }
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT],
            WorldPatch: [core, AREA, clash, dock, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    assert (await rt.runner.send(pid, "build it", first.thread_id)).outcome["status"] == "committed"
    assert {"area_village_bram", "area_dock_pier"} <= set((await rt.repo.get_state(pid))[1].entities)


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


async def test_a_build_whose_quests_keep_waiting_on_a_flag_nothing_sets_drops_that_condition():
    gated = {**QUESTS["ops"][2]["quest"], "requires": ["flag_earned_passage"]}
    locked = {**QUESTS, "ops": [*QUESTS["ops"][:2], {"op": "ADD_QUEST", "quest": gated}, *QUESTS["ops"][3:]]}
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT],
            WorldPatch: [CORE, AREA, locked, locked, locked],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    result = await rt.runner.send(pid, "build it", first.thread_id)
    assert result.outcome["status"] == "committed"
    _, world = await rt.repo.get_state(pid)
    assert world.quests["biggest_catch"].requires == []


def test_dropping_flag_conditions_keeps_what_sets_flags_and_every_update():
    from laken_agent.graph.build import without_requirements

    patch = WorldPatch.model_validate(
        {
            "summary": "s",
            "ops": [
                {"op": "UPDATE_QUEST", "quest_id": "quest_a", "steps": [], "requires": ["gone", "kept"]},
                {
                    "op": "SET_DIALOGUE",
                    "dialogue": {
                        "id": "diag_inn",
                        "entity_id": "npc",
                        "start_node": "hello",
                        "nodes": [
                            {
                                "id": "hello",
                                "speaker": "Innkeeper",
                                "text": "Hi",
                                "choices": [{"text": "Work?", "requires": ["gone"], "sets": ["job_taken"]}],
                            },
                            {
                                "id": "after",
                                "speaker": "Innkeeper",
                                "text": "Safe travels",
                                "choices": [{"text": "Thanks", "sets": ["farewell"]}],
                            },
                        ],
                        "start_when": [
                            {"requires": ["gone"], "node": "after"},
                            {"requires": ["kept"], "node": "hello"},
                        ],
                    },
                },
            ],
        }
    )
    update, dialogue = without_requirements(patch, {"gone"}).ops
    assert update.requires == ["kept"] and update.steps == []
    assert dialogue.dialogue.nodes[0].choices[0].requires == []
    assert dialogue.dialogue.nodes[0].choices[0].sets == ["job_taken"]
    assert [w.node for w in dialogue.dialogue.start_when] == ["hello"]
    assert [n.id for n in dialogue.dialogue.nodes] == ["hello"]


async def test_a_plain_go_ahead_builds_the_plan_as_shown_even_if_the_model_rewords_it():
    reworded = PlanTurn(ready_to_build=True, keeps_plan=True, player_character="Arthur, a knight", reply="Building!")
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), reworded],
            WorldDraft: [DRAFT],
            WorldPatch: [CORE, AREA, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    result = await rt.runner.send(pid, "build it", first.thread_id)
    assert result.outcome["status"] == "committed"
    assert (await rt.repo.get_brief(pid)).player_character == FULL["player_character"]


async def test_a_build_step_whose_output_is_unreadable_json_is_drafted_again():
    runaway = ValueError("Exceeds the limit (4300 digits) for integer string conversion")
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT],
            WorldPatch: [CORE, AREA, runaway, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    result = await rt.runner.send(pid, "build it", first.thread_id)
    assert result.outcome["status"] == "committed"
    prompts = [msgs[0].content for name, msgs in llm.calls if name == "WorldPatch"]
    assert "The patch to fix" not in prompts[3]  # nothing readable to fix


async def test_a_build_whose_people_keep_pointing_at_a_missing_dialogue_builds_them_without_it():
    person = {**AREA["ops"][0]["entity"], "dialogue_graph_id": "area_village_diag_missing"}
    broken = {**AREA, "ops": [{**AREA["ops"][0], "entity": person}]}
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT],
            WorldPatch: [CORE, broken, broken, broken, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    result = await rt.runner.send(pid, "build it", first.thread_id)
    assert result.outcome["status"] == "committed"
    _, world = await rt.repo.get_state(pid)
    assert world.entities["area_village_bram"].dialogue_graph_id == "diag_bram"  # the quests gave them lines


async def test_quests_whose_giver_has_nothing_to_say_are_drafted_again():
    silent = {**QUESTS, "ops": QUESTS["ops"][:-2]}
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT],
            WorldPatch: [CORE, AREA, silent, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    result = await rt.runner.send(pid, "build it", first.thread_id)
    assert result.outcome["status"] == "committed"
    _, world = await rt.repo.get_state(pid)
    assert world.entities["area_village_bram"].dialogue_graph_id == "diag_bram"


async def test_a_plan_mechanic_the_core_step_leaves_out_is_added_from_the_draft():
    core = {**CORE, "ops": [op for op in CORE["ops"] if op["op"] != "SET_MECHANIC"]}
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT],
            WorldPatch: [core, AREA, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    result = await rt.runner.send(pid, "build it", first.thread_id)
    assert result.outcome["status"] == "committed"
    assert [name for name, _ in llm.calls].count("WorldPatch") == 3, "no retry over a missing mechanic"
    mechanic = (await rt.repo.get_state(pid))[1].mechanics["fishing_from_the_dock"]
    assert mechanic.name == "fishing from the dock" and mechanic.spec == DRAFT.mechanics[0].spec


async def test_a_plain_go_ahead_builds_without_a_model_turn():
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan...")],
            WorldDraft: [DRAFT],
            WorldPatch: [CORE, AREA, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    result = await rt.runner.send(pid, "Looks good, build it!", first.thread_id)
    assert result.outcome["status"] == "committed"
    assert [name for name, _ in llm.calls].count("PlanTurn") == 1


def test_a_mechanic_named_its_own_way_counts_but_a_lookalike_does_not():
    from laken_agent.graph.build import has_mechanic
    from laken_agent.world.schema import Mechanic

    world = WorldState(mechanics={"crafting": Mechanic(id="crafting", name="Crafting", spec="s")})
    assert not has_mechanic(world, "Rafting")
    world = WorldState(mechanics={"chairlift_ride": Mechanic(id="chairlift_ride", name="Riding up", spec="s")})
    assert has_mechanic(world, "Chairlift")
    world = WorldState(mechanics={"ride": Mechanic(id="ride", name="骑马", spec="s")})
    assert not has_mechanic(world, "钓鱼") and has_mechanic(world, "骑马")
    world = WorldState(mechanics={"race": Mechanic(id="race", name="Fast 2 player race", spec="s")})
    assert has_mechanic(world, "2 player race")


async def test_a_build_whose_people_keep_walking_to_a_place_not_built_keeps_them_where_they_are():
    walks = {"activity": "patrol", "route": ["area_village", "area_market"]}
    walks["schedule"] = [{"from_hour": 8, "activity": "idle", "at": "area_market"}]
    person = {**AREA["ops"][0]["entity"], "behavior": walks}
    broken = {**AREA, "ops": [{**AREA["ops"][0], "entity": person}]}
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT],
            WorldPatch: [CORE, broken, broken, broken, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    result = await rt.runner.send(pid, "build it", first.thread_id)
    assert result.outcome["status"] == "committed"
    behavior = (await rt.repo.get_state(pid))[1].entities["area_village_bram"].behavior
    assert behavior.activity == "idle" and behavior.route == [] and behavior.schedule[0].at is None


async def test_build_it_again_after_a_failed_build_resumes_at_the_failed_step():
    no_quest = {"summary": "only the item", "ops": [BUILD["ops"][3]]}
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan...")],
            WorldDraft: [DRAFT],
            WorldPatch: [CORE, AREA, no_quest, no_quest, no_quest, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    failed = await rt.runner.send(pid, "build it", first.thread_id)
    assert failed.outcome is None or failed.outcome.get("status") != "committed"
    result = await rt.runner.send(pid, "build it", first.thread_id)
    assert result.outcome["status"] == "committed"
    assert [name for name, _ in llm.calls].count("WorldPatch") == 6, "the map and town aren't drafted again"
    assert (await rt.repo.get_brief(pid)).built_steps == {}


async def test_a_build_reports_each_step_as_it_goes(monkeypatch):
    seen = []
    report = progress.report

    def record(pid, step, status):
        seen.append((step, status))
        report(pid, step, status)

    monkeypatch.setattr(progress, "report", record)
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan...")],
            WorldDraft: [DRAFT],
            WorldPatch: [CORE, AREA, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    result = await rt.runner.send(pid, "build it", first.thread_id)
    assert result.outcome["status"] == "committed"
    assert seen[0] == ("core", "working") and seen[-1] == ("quests", "done")
    assert any(status == "done" and step not in ("core", "quests") for step, status in seen), "the town reports too"
    assert progress.of(pid) == [], "a finished build shows nothing"


def test_build_progress_keeps_the_steps_under_way_when_the_towns_are_known():
    progress.plan("p", [("core", "Map and hero"), ("quests", "Quests")])
    progress.report("p", "core", "done")
    progress.plan("p", [("core", "Map and hero"), ("town", "Sunbay"), ("quests", "Quests")])
    assert progress.of("p") == [
        {"name": "Map and hero", "status": "done"},
        {"name": "Sunbay", "status": "waiting"},
        {"name": "Quests", "status": "waiting"},
    ]
    progress.clear("p")


async def test_an_area_that_keeps_leaving_out_a_drafted_townsperson_gets_them_from_the_draft():
    baker = DraftPerson(role="baker", routine="Bakes bread by the Tackle shop at dawn")
    village = DRAFT.areas[0].model_copy(update={"people": [*DRAFT.areas[0].people, baker]})
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT.model_copy(update={"areas": [village]})],
            WorldPatch: [CORE, AREA, AREA, AREA, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    assert (await rt.runner.send(pid, "build it", first.thread_id)).outcome["status"] == "committed"
    retry = [m for name, m in llm.calls if name == "WorldPatch"][2]
    assert "the draft's baker in 'Village' has no npc" in retry[0].content
    people = [e for e in (await rt.repo.get_state(pid))[1].entities.values() if e.type == "npc"]
    assert sorted(e.name for e in people) == ["Baker", "Bram"]
    assert next(e for e in people if e.name == "Baker").behavior.activity == "wander"


async def test_an_area_that_leaves_out_a_drafted_shop_is_drafted_again():
    no_shop = {**AREA, "ops": AREA["ops"][:2]}
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT],
            WorldPatch: [CORE, no_shop, AREA, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    assert (await rt.runner.send(pid, "build it", first.thread_id)).outcome["status"] == "committed"
    assert "area_village_tackle" in (await rt.repo.get_state(pid))[1].shops
    retry = [m for name, m in llm.calls if name == "WorldPatch"][2]
    assert "the draft's shop 'Tackle shop' in 'Village' has no SET_SHOP" in retry[0].content


ERRAND = {
    "op": "ADD_QUEST",
    "quest": {
        "id": "errand",
        "title": "Say hello",
        "giver": "area_village_bram",
        "steps": [{"kind": "talk", "target": "area_village_bram"}],
    },
}


async def test_quests_that_are_only_talking_and_walking_are_drafted_again_with_real_play():
    dull = {**QUESTS, "ops": [*QUESTS["ops"], ERRAND]}
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT],
            WorldPatch: [CORE, AREA, dull, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    assert (await rt.runner.send(pid, "build it", first.thread_id)).outcome["status"] == "committed"
    assert "errand" not in (await rt.repo.get_state(pid))[1].quests
    retry = [m for name, m in llm.calls if name == "WorldPatch"][3]
    assert "quest 'errand' is only talking and walking" in retry[0].content


async def test_a_quest_that_stays_an_errand_after_every_try_is_built_as_it_is():
    dull = {**QUESTS, "ops": [*QUESTS["ops"], ERRAND]}
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT],
            WorldPatch: [CORE, AREA, dull, dull, dull],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    assert (await rt.runner.send(pid, "build it", first.thread_id)).outcome["status"] == "committed"
    assert "errand" in (await rt.repo.get_state(pid))[1].quests


def test_mechanics_the_fixed_systems_run_are_built_in():
    for name in [
        "Buying items",
        "Saving/loading",
        "Daily routines",
        "Talking",
        "Shop",
        "Day/night clock",
        "Day/night time cycle",
        "Time of day",
    ]:
        assert built_in(name), name
    for name in ["Fishing from the dock", "Combat encounter", "Time trial", "Time travel", "Fishing shop"]:
        assert not built_in(name), name


async def test_a_shop_mechanic_the_core_step_adds_is_dropped_so_the_hud_has_one_purse_and_clock():
    shop = {"op": "SET_MECHANIC", "mechanic": {"id": "shop", "name": "Shop", "spec": "Buy and sell with a clock"}}
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT],
            WorldPatch: [{**CORE, "ops": [*CORE["ops"], shop]}, AREA, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    assert (await rt.runner.send(pid, "build it", first.thread_id)).outcome["status"] == "committed"
    assert set((await rt.repo.get_state(pid))[1].mechanics) == {"fishing"}


async def test_a_townsperson_sharing_a_named_characters_role_is_not_taken_for_them():
    fisher = DraftPerson(role="old fisherman", routine="Mends nets")
    village = DRAFT.areas[0].model_copy(update={"people": [*DRAFT.areas[0].people, fisher]})
    townsperson = {**BRAM, "id": "area_village_fisherman", "name": "Old fisherman"}
    area = {**AREA, "ops": [{"op": "ADD_ENTITY", "entity": townsperson}, *AREA["ops"]]}
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT.model_copy(update={"areas": [village]})],
            WorldPatch: [CORE, area, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    assert (await rt.runner.send(pid, "build it", first.thread_id)).outcome["status"] == "committed"
    people = [e.name for e in (await rt.repo.get_state(pid))[1].entities.values() if e.type == "npc"]
    assert sorted(people) == ["Bram", "Old fisherman"]


async def test_a_town_whose_retries_for_a_missing_shop_break_it_is_built_from_the_try_before():
    no_shop = {**AREA, "ops": AREA["ops"][:2]}
    broken = {**AREA, "ops": [{"op": "UPDATE_ENTITY", "entity_id": "nobody", "name": "x"}]}
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT],
            WorldPatch: [CORE, no_shop, broken, broken, QUESTS],
        }
    )
    rt = runtime(llm)
    pid = await rt.repo.create_project("t")
    first = await rt.runner.send(pid, "everything")
    assert (await rt.runner.send(pid, "build it", first.thread_id)).outcome["status"] == "committed"
    assert "area_village_bram" in (await rt.repo.get_state(pid))[1].entities
