from laken_agent.world.apply import apply_patch, validate_world
from laken_agent.world.index import display_names, involvement, story_order, storyboard, talk_order, where
from laken_agent.world.schema import Chapter, Entity, Quest, Reaction, WorldPatch, WorldState

WORLD = WorldState.model_validate(
    {
        "zones": {"valley": {"id": "valley", "name": "Coastal Valley", "biome": "coast"}},
        "entities": {
            "town_2": {"id": "town_2", "zone_id": "valley", "type": "area", "name": "Town 2"},
            "town_3": {"id": "town_3", "zone_id": "valley", "type": "area", "name": "Town 3"},
            "inn_3": {
                "id": "inn_3",
                "zone_id": "valley",
                "type": "landmark",
                "name": "Cliffside Inn",
                "placement": {"near": "town_3"},
            },
            "keeper_2": {
                "id": "keeper_2",
                "zone_id": "valley",
                "type": "npc",
                "name": "Innkeeper",
                "placement": {"near": "town_2"},
            },
            "keeper_3": {
                "id": "keeper_3",
                "zone_id": "valley",
                "type": "npc",
                "name": "Innkeeper",
                "dialogue_graph_id": "keeper_3_talk",
                "behavior": {"activity": "wander", "at": "inn_3", "lines": ["Careful near the edge."]},
            },
            "guard": {
                "id": "guard",
                "zone_id": "valley",
                "type": "npc",
                "name": "Guard",
                "placement": {"near": "town_2"},
            },
        },
        "quests": {
            "report": {
                "id": "report",
                "title": "Guard Report",
                "giver": "guard",
                "sets": ["report_done"],
                "steps": [{"kind": "talk", "target": "keeper_3"}],
            },
            "pier": {
                "id": "pier",
                "title": "Pier Check",
                "giver": "keeper_3",
                "requires": ["report_done"],
                "steps": [{"kind": "reach", "target": "inn_3"}],
            },
        },
        "dialogues": {
            "keeper_3_talk": {
                "id": "keeper_3_talk",
                "entity_id": "keeper_3",
                "start_node": "hi",
                "nodes": [
                    {"id": "hi", "speaker": "Innkeeper", "text": "Welcome."},
                    {"id": "after", "speaker": "Innkeeper", "text": "The guard sent you? Check the pier."},
                ],
                "start_when": [{"requires": ["report_done"], "node": "after"}],
            }
        },
    }
)


def test_characters_sharing_a_name_are_told_apart_by_their_area():
    names = display_names(WORLD)
    assert names["keeper_2"] == "Innkeeper (Town 2)"
    assert names["keeper_3"] == "Innkeeper (Town 3)"
    assert names["guard"] == "Guard"


def test_where_follows_the_routine_to_the_area_and_keeps_the_built_position():
    e = WORLD.entities["keeper_3"]
    assert where(WORLD, e, display_names(WORLD), [12.4, 0, -30.6]) == {
        "zone": "Coastal Valley",
        "map": "valley",
        "area": "Town 3",
        "near": "Cliffside Inn",
        "position": [12, -31],
    }
    assert where(WORLD, WORLD.entities["guard"], display_names(WORLD), None)["position"] is None


def test_involvement_says_what_the_entity_does_in_each_quest():
    world = WORLD.model_copy(deep=True)
    world.entities["keeper_3"].behavior.reactions = [
        Reaction(activity="idle", at="inn_3", requires=["report_done"], line="Pier's that way.")
    ]
    world.quests["report"].steps[0].text = "Tell the innkeeper"
    assert involvement(world, "keeper_3") == [
        {
            "topic": "quest-report",
            "title": "Guard Report",
            "parts": [
                "Step 1 “Tell the innkeeper”: the player talks to them",
                "Once it's done: says “The guard sent you? Check the pier.”",
                "Once it's done: stays at Cliffside Inn and says “Pier's that way.” in passing",
            ],
        },
        {
            "topic": "quest-pier",
            "title": "Pier Check",
            "parts": ["Gives this quest: the player gets it by talking to them"],
        },
    ]
    assert involvement(world, "inn_3") == [
        {"topic": "quest-pier", "title": "Pier Check", "parts": ["Step 1: the player goes to it"]}
    ]


def test_talk_order_puts_story_lines_first_then_the_quest_then_the_rest():
    assert talk_order(WORLD, WORLD.entities["keeper_3"]) == [
        ["After Guard Report", "The guard sent you? Check the pier."],
        ["Quest offer", "Pier Check"],
        ["Otherwise", "Welcome."],
        ["In passing", "Careful near the edge."],
    ]


def test_story_order_puts_each_quest_after_the_quests_it_needs():
    world = WORLD.model_copy(deep=True)
    world.quests = {"pier": world.quests["pier"], "report": world.quests["report"]}
    assert story_order(world) == ["report", "pier"]


def test_storyboard_groups_quests_into_the_users_chapters_and_flags_extra_quests():
    world = WORLD.model_copy(deep=True)
    world.chapters = [Chapter(id="ch_a", name="The valley", quests=["pier"])]
    world.quests["extra"] = world.quests["pier"].model_copy(update={"id": "extra", "title": "Extra", "requires": []})
    board = storyboard(world)
    assert [(c["name"], [q["title"] for q in c["quests"]]) for c in board["chapters"]] == [
        ("The valley", ["Pier Check"])
    ]
    assert [q["title"] for q in board["loose"]] == ["Guard Report", "Extra"]
    assert board["chapters"][0]["quests"][0]["after"] == ["Guard Report"]
    assert board["warnings"] == [
        "Innkeeper (Town 3) gives 2 quests (Pier Check, Extra); for now each character gives one"
    ]


def test_chapters_must_hold_known_quests_once_and_lose_removed_ones():
    bad = WORLD.model_copy(
        update={
            "chapters": [
                Chapter(id="ch_a", name="A", quests=["pier", "nope"]),
                Chapter(id="ch_b", name="B", quests=["pier"]),
            ]
        }
    )
    errors = validate_world(bad)
    assert (
        "chapter 'ch_a' holds unknown quest 'nope'" in errors and "quest 'pier' is in more than one chapter" in errors
    )
    world = WORLD.model_copy(update={"chapters": [Chapter(id="ch_a", name="A", quests=["pier", "report"])]})
    after = apply_patch(
        world, WorldPatch.model_validate({"summary": "x", "ops": [{"op": "REMOVE_QUEST", "quest_id": "pier"}]})
    )
    assert after.chapters[0].quests == ["report"]


def test_involvement_gives_unlocks_as_the_game_checks_them():
    world = WORLD.model_copy(deep=True)
    world.entities["hero"] = Entity(id="hero", zone_id="valley", type="hero", name="Hero")
    world.quests["intro"] = Quest(id="intro", title="Arrival", giver="hero", sets=["report_done"])
    world.entities["keeper_3"].behavior.reactions = [
        Reaction(activity="follow", requires=["report_done", "storm_over"], line="Let's go.")
    ]
    assert involvement(world, "hero") == [
        {"topic": "quest-intro", "title": "Arrival", "parts": ["Gives this quest: it starts on its own once it's open"]}
    ]
    changes = {q["title"]: q["parts"] for q in involvement(world, "keeper_3")}
    follows = "follows the player and says \u201cLet's go.\u201d in passing"
    assert f"Once it's done (and \u2018storm_over\u2019 is set): {follows}" in changes["Guard Report"]
    assert f"Once it's done (and \u2018storm_over\u2019 is set): {follows}" in changes["Arrival"]
