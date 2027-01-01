from fakes import HashEmbedding, ScriptedLLM

from laken_agent.graph.build import EditDraft, RouteDecision
from laken_agent.runtime import build_memory_runtime
from laken_agent.world.brief import CreativeBrief
from laken_agent.world.repo import InMemoryWorldRepo
from laken_agent.world.schema import WorldPatch, WorldState
from laken_agent.world.topics import Topic, members, op_topics, topic_of

WORLD = WorldState.model_validate(
    {
        "zones": {"tahoe": {"id": "tahoe", "name": "Tahoe", "biome": "snow"}},
        "entities": {
            "area_cabin": {"id": "area_cabin", "zone_id": "tahoe", "type": "area", "name": "Cabin"},
            "area_squaw": {"id": "area_squaw", "zone_id": "tahoe", "type": "area", "name": "Squaw"},
            "prop_lodge": {
                "id": "prop_lodge",
                "zone_id": "tahoe",
                "type": "prop",
                "name": "Lodge",
                "placement": {"near": "area_squaw"},
            },
            "prop_sign": {
                "id": "prop_sign",
                "zone_id": "tahoe",
                "type": "prop",
                "name": "Sign",
                "placement": {"near": "prop_lodge"},
            },
        },
    }
)


def rename(entity_id: str) -> dict:
    return {"op": "UPDATE_ENTITY", "entity_id": entity_id, "name": "New"}


def test_thread_ids_name_topics():
    assert topic_of("entity-area_squaw") == Topic(kind="entity", id="area_squaw")
    assert topic_of("mechanic-snowboarding") == Topic(kind="mechanic", id="snowboarding")
    assert topic_of("3f9a0c12bd45") is None
    assert topic_of("entity-area_squaw~a1b2c3") == Topic(kind="entity", id="area_squaw")


def test_an_area_owns_what_is_placed_near_it():
    assert members(WORLD, "area_squaw") == {"area_squaw", "prop_lodge", "prop_sign"}


def test_ops_name_the_parts_they_change():
    assert op_topics(rename("prop_lodge")) == ["entity-prop_lodge"]
    assert op_topics({"op": "REMOVE_QUEST", "quest_id": "q1"}) == ["quest-q1"]
    assert op_topics({"op": "SET_MECHANIC", "mechanic": {"id": "ski", "name": "ski"}}) == ["mechanic-ski"]
    assert op_topics({"op": "ADD_REQUEST", "module": "walking", "text": "t"}) == ["game"]
    assert op_topics({"op": "LOCK_RULE", "rule": {"id": "r", "category": "tone", "text": "t"}}) == []
    assert topic_of("quest-q1") == Topic(kind="quest", id="q1")


async def test_a_topic_chat_can_change_other_parts_and_records_where_it_was_asked():
    other = {"summary": "Renamed the cabin", "ops": [rename("area_cabin")]}
    llm = ScriptedLLM({RouteDecision: [RouteDecision(intent="edit")], EditDraft: [other]})
    rt = build_memory_runtime(llm, HashEmbedding(size=16))
    pid = await rt.repo.create_project("t")
    await rt.repo.save_brief(pid, CreativeBrief(status="built"))
    seed = WorldPatch.model_validate(
        {
            "summary": "seed",
            "ops": [{"op": "ADD_ZONE", "zone": WORLD.zones["tahoe"].model_dump()}]
            + [{"op": "ADD_ENTITY", "entity": e.model_dump()} for e in WORLD.entities.values()],
        }
    )
    await rt.repo.commit_patch(pid, seed)
    result = await rt.runner.send(pid, "rename the cabin too", "entity-area_squaw")
    assert result.outcome["summary"] == "Renamed the cabin"
    assert (await rt.repo.history(pid))[-1].patch["source"] == "entity-area_squaw"
    history = await rt.runner.history(pid, "entity-area_squaw")
    assert [m.role for m in history.messages] == ["user", "director"] and history.interrupt is None


async def test_a_chat_keeps_its_first_title():
    repo = InMemoryWorldRepo()
    pid = await repo.create_project("t")
    await repo.save_chat(pid, "entity-area_squaw~a1", "tune the lodge")
    await repo.save_chat(pid, "entity-area_squaw~a1", "and the sign")
    assert [(c.thread_id, c.title) for c in await repo.list_chats(pid)] == [("entity-area_squaw~a1", "tune the lodge")]


def test_shops_goods_and_routines_have_their_own_chats():
    assert topic_of("shop-general") == Topic(kind="shop", id="general")
    assert topic_of("routine-jo~a1") == Topic(kind="routine", id="jo")
    assert op_topics({"op": "SET_GOOD", "good": {"id": "rod", "name": "Rod"}}) == ["good-rod"]
    assert op_topics({"op": "REMOVE_SHOP", "shop_id": "general"}) == ["shop-general"]
    walks = {"op": "UPDATE_ENTITY", "entity_id": "jo", "behavior": {"activity": "wander"}}
    assert op_topics(walks) == ["entity-jo", "routine-jo"]
    assert op_topics(rename("jo")) == ["entity-jo"]
