import json

import pytest
from langchain_core.exceptions import OutputParserException
from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel, ValidationError

from laken_agent.graph.structured import _read, gemini_schema, structured, validate
from laken_agent.world.schema import Quest, WorldPatch


def npc(**behavior):
    entity = {"id": "miller", "zone_id": "vale", "type": "npc", "name": "Miller", "behavior": behavior}
    return {"summary": "adds the miller", "ops": [{"op": "ADD_ENTITY", "entity": entity}]}


def test_out_of_range_numbers_fall_back_to_defaults_or_drop_their_entry():
    schedule = [{"activity": "idle", "from_hour": 8}, {"activity": "wander", "from_hour": 10**40}]
    patch = validate(WorldPatch, npc(radius=0, speed=30, schedule=schedule))

    behavior = patch.ops[0].entity.behavior
    assert behavior.radius == 6  # gt=0 can't be clamped to: the default instead
    assert behavior.speed == 8  # clamped to le=8
    assert [s.from_hour for s in behavior.schedule] == [8]


def test_a_malformed_id_is_renamed_everywhere_it_is_used():
    quest = {"id": "Pay-Debt", "title": "Pay", "giver": "miller", "steps": [{"kind": "event", "target": "500_coins"}]}
    data = npc(at="Pay-Debt")
    data["ops"].append({"op": "ADD_QUEST", "quest": quest})
    patch = validate(WorldPatch, data)

    assert patch.ops[1].quest.id == "pay_debt"
    assert patch.ops[0].entity.behavior.at == "pay_debt"
    assert patch.ops[1].quest.steps[0].target == "x_500_coins"


def test_content_it_cant_fix_still_fails():
    with pytest.raises(ValidationError):
        validate(WorldPatch, {"summary": "nothing", "ops": []})


def test_gemini_must_write_quest_steps():
    assert "steps" in gemini_schema(Quest)["required"]
    assert "steps" not in Quest.model_json_schema().get("required", [])  # saved quests without steps still load


def test_a_runaway_number_json_cant_read_is_dropped():
    class Raw:
        content = '{"summary": "s", "ops": [{"op": "REMOVE_QUEST", "id": "q", "n": ' + "9" * 5000 + "}]}"

    data = _read({"raw": Raw(), "parsed": None, "parsing_error": ValueError("Exceeds the limit")})
    assert data["ops"][0]["n"] is None


def test_a_name_equal_to_a_malformed_id_stays_as_written():
    entity = {"id": "Old Tom", "zone_id": "vale", "type": "npc", "name": "Old Tom"}
    patch = validate(WorldPatch, {"summary": "adds Old Tom", "ops": [{"op": "ADD_ENTITY", "entity": entity}]})

    assert patch.ops[0].entity.id == "old_tom"
    assert patch.ops[0].entity.name == "Old Tom"
    assert patch.summary == "adds Old Tom"


async def test_a_readable_reply_that_cant_be_fixed_is_kept_for_the_retry():
    class Raw:
        content = ""

    reply = {"summary": "no ops", "ops": []}

    class LLM:
        def with_structured_output(self, schema, **_):
            return RunnableLambda(lambda _: {"raw": Raw(), "parsed": reply, "parsing_error": None})

    with pytest.raises(OutputParserException) as e:
        await structured(LLM(), WorldPatch).ainvoke([])
    assert json.loads(e.value.reply) == reply


def test_a_number_read_as_null_takes_its_default():
    class Walk(BaseModel):
        speed: float = 1.4

    assert validate(Walk, {"speed": None}).speed == 1.4
