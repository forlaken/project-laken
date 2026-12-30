import shutil

import pytest

from laken_agent.manifest import compile_manifest
from laken_agent.quests import check_quests
from laken_agent.world.schema import WorldState

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="the quest check runs the viewer code in Node")


def world(dialogue: bool):
    zone = {"id": "town", "name": "Town", "biome": "meadow"}
    npc = {"id": "mira", "zone_id": "town", "type": "npc", "name": "Mira"}
    elk = {"id": "elk", "zone_id": "town", "type": "creature", "name": "Elk"}
    quest = {"id": "hunt", "title": "The Hunt", "giver": "mira", "target_entity": "elk"}
    lines = {
        "id": "mira_lines",
        "entity_id": "mira",
        "start_node": "hello",
        "nodes": [{"id": "hello", "speaker": "Mira", "text": "Hi"}],
    }
    return WorldState.model_validate(
        {
            "zones": {"town": zone},
            "entities": {"mira": npc, "elk": elk},
            "quests": {"hunt": quest},
            "dialogues": {"mira_lines": lines} if dialogue else {},
        }
    )


def test_a_playable_quest_has_no_problems():
    assert check_quests(compile_manifest("proj_x", 1, world(dialogue=True), {})).quest_problems == []


def test_a_quest_giver_without_dialogue_is_reported():
    problems = check_quests(compile_manifest("proj_x", 1, world(dialogue=False), {})).quest_problems
    assert problems == ["Mira gives a quest but has no dialogue"]
