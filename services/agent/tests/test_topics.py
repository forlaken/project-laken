from fakes import HashEmbedding, ScriptedLLM

from laken_agent.graph.build import EditDraft, RouteDecision
from laken_agent.runtime import build_memory_runtime
from laken_agent.world.apply import apply_patch
from laken_agent.world.brief import CreativeBrief
from laken_agent.world.repo import InMemoryWorldRepo
from laken_agent.world.schema import WorldPatch, WorldState
from laken_agent.world.topics import Topic, members, scope_errors, topic_of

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


def errors(topic: Topic, *ops: dict) -> list[str]:
    patch = WorldPatch.model_validate({"summary": "s", "ops": list(ops)})
    return scope_errors(topic, WORLD, apply_patch(WORLD, patch), patch)


def rename(entity_id: str) -> dict:
    return {"op": "UPDATE_ENTITY", "entity_id": entity_id, "name": "New"}


def test_thread_ids_name_topics():
    assert topic_of("entity-area_squaw") == Topic(kind="entity", id="area_squaw")
    assert topic_of("mechanic-snowboarding") == Topic(kind="mechanic", id="snowboarding")
    assert topic_of("3f9a0c12bd45") is None
    assert topic_of("entity-area_squaw~a1b2c3") == Topic(kind="entity", id="area_squaw")


def test_an_area_owns_what_is_placed_near_it():
    assert members(WORLD, "area_squaw") == {"area_squaw", "prop_lodge", "prop_sign"}


def test_area_chat_edits_only_its_area():
    squaw = Topic(kind="entity", id="area_squaw")
    lift = {"id": "prop_lift", "zone_id": "tahoe", "type": "prop", "name": "Lift", "placement": {"near": "prop_lodge"}}
    assert errors(squaw, rename("prop_sign"), {"op": "ADD_ENTITY", "entity": lift}) == []
    assert len(errors(squaw, rename("area_cabin"))) == 1
    assert len(errors(squaw, {"op": "SET_MECHANIC", "mechanic": {"id": "ski", "name": "ski", "kind": "board"}})) == 1


def test_mechanic_chat_edits_only_its_mechanic():
    ride = Topic(kind="mechanic", id="snowboarding")
    board = {"op": "SET_MECHANIC", "mechanic": {"id": "snowboarding", "name": "snowboarding", "kind": "board"}}
    assert errors(ride, board) == []
    assert len(errors(ride, rename("prop_lodge"))) == 1


async def test_topic_chat_redrafts_out_of_scope_patches_and_keeps_its_history():
    stray = {"summary": "Renamed the cabin", "ops": [rename("area_cabin")]}
    fixed = {"summary": "Renamed the lodge", "ops": [rename("prop_lodge")]}
    llm = ScriptedLLM({RouteDecision: [RouteDecision(intent="edit")], EditDraft: [stray, fixed]})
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
    result = await rt.runner.send(pid, "rename the lodge", "entity-area_squaw")
    assert result.outcome["summary"] == "Renamed the lodge"
    drafts = [msgs for name, msgs in llm.calls if name == "EditDraft"]
    assert "This chat's topic" in drafts[0][0].content and "outside this chat's topic" in drafts[1][0].content
    history = await rt.runner.history(pid, "entity-area_squaw")
    assert [m.role for m in history.messages] == ["user", "director"] and history.interrupt is None


async def test_a_chat_keeps_its_first_title():
    repo = InMemoryWorldRepo()
    pid = await repo.create_project("t")
    await repo.save_chat(pid, "entity-area_squaw~a1", "tune the lodge")
    await repo.save_chat(pid, "entity-area_squaw~a1", "and the sign")
    assert [(c.thread_id, c.title) for c in await repo.list_chats(pid)] == [("entity-area_squaw~a1", "tune the lodge")]
