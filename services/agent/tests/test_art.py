import time

from fakes import HashEmbedding, ScriptedLLM
from fastapi.testclient import TestClient

from laken_agent.api import create_app
from laken_agent.art import Artist, ArtTurn, LookDraft, LookDrafts, StyleGuide
from laken_agent.config import Settings
from laken_agent.runtime import build_memory_runtime
from laken_agent.world.brief import CreativeBrief
from laken_agent.world.schema import WorldPatch

GUIDE = StyleGuide(style="x", palette=["#2f4858", "#f4e3b1"], shader="painterly", notes="Soft edges.")
OPS = [
    {"op": "ADD_ZONE", "zone": {"id": "town", "name": "Town", "biome": "coast"}},
    {"op": "ADD_ENTITY", "entity": {"id": "wren", "zone_id": "town", "type": "hero", "name": "Wren"}},
    {"op": "ADD_ENTITY", "entity": {"id": "tobias", "zone_id": "town", "type": "npc", "name": "Tobias"}},
    {"op": "ADD_ENTITY", "entity": {"id": "baker", "zone_id": "town", "type": "npc", "name": "Baker"}},
    {"op": "ADD_ENTITY", "entity": {"id": "inn", "zone_id": "town", "type": "landmark", "name": "Harbour Inn"}},
    {"op": "ADD_ENTITY", "entity": {"id": "square", "zone_id": "town", "type": "area", "name": "Square"}},
]


def make(llm: ScriptedLLM, style: str | None = "watercolor", maker=None):
    drawn: list[tuple[str, int]] = []

    async def draw(prompt, images):
        drawn.append((prompt, len(images)))
        return b"img%d" % len(drawn), "image/png"

    async def factory():
        rt = build_memory_runtime(llm, HashEmbedding(size=16))
        rt.artist = Artist(llm, llm, draw, maker)
        return rt

    client = TestClient(create_app(factory, Settings(google_client_id=None)))
    client.__enter__()
    rt = client.app.state.rt
    pid = client.post("/projects", json={"name": "demo"}).json()["project_id"]
    brief = CreativeBrief(status="built", art_style=style, key_characters=["Tobias, the old ferryman"])
    client.portal.call(rt.repo.save_brief, pid, brief)
    client.portal.call(rt.repo.commit_patch, pid, WorldPatch.model_validate({"summary": "town", "ops": OPS}))
    return client, pid, drawn


def test_no_default_style_and_guide_follows_the_plan():
    llm = ScriptedLLM({StyleGuide: [GUIDE]})
    client, pid, _ = make(llm, style=None)
    art = client.get(f"/projects/{pid}/art").json()
    assert art["style"] is None and art["guide"] is None
    assert {o["id"]: o["status"] for o in art["objects"]} == dict.fromkeys(["wren", "tobias", "baker", "inn"], "empty")
    assert client.post(f"/projects/{pid}/art/style", json={}).status_code == 409  # nothing to follow yet
    assert client.post(f"/projects/{pid}/art/style", json={"style": "ink and wash"}).status_code == 200
    art = client.get(f"/projects/{pid}/art").json()
    assert art["style"] == "ink and wash" and art["guide"]["style"] == "ink and wash" and not art["guide"]["approved"]
    assert client.get(f"/projects/{pid}/brief").json()["art_style"] == "ink and wash"
    assert client.post(f"/projects/{pid}/art/looks/baker/chat", json={"text": "flour"}).status_code == 409
    client.post(f"/projects/{pid}/art/style", json={"approve": True})
    assert client.get(f"/projects/{pid}/art").json()["versions"][-1]["summary"] == "Style guide approved"
    client.__exit__(None, None, None)


def test_describe_revise_approve_and_model_waits_for_key():
    turns = [
        ArtTurn(look="tall, grey beard, oilskin", reply="Three takes."),
        ArtTurn(look="tall, grey beard, oilskin, red scarf", revise=True, reply="Added a scarf."),
        ArtTurn(look=None, build="Make Tobias walk slower", reply="Speed is gameplay."),
    ]
    llm = ScriptedLLM({StyleGuide: [GUIDE], ArtTurn: turns})
    client, pid, drawn = make(llm)
    client.post(f"/projects/{pid}/art/style", json={})
    client.post(f"/projects/{pid}/art/style", json={"approve": True})
    first = client.post(f"/projects/{pid}/art/looks/tobias/chat", json={"text": "tall with a beard"}).json()
    assert len(first["images"]) == 3 and "Art style (follow exactly): watercolor" in drawn[0][0]
    assert "A-pose" in drawn[0][0] and drawn[0][1] == 0
    rev = client.post(
        f"/projects/{pid}/art/looks/tobias/chat", json={"text": "add a red scarf", "pick": first["images"][1]}
    ).json()
    assert len(rev["images"]) == 1 and drawn[-1][1] == 1 and drawn[-1][0].startswith("Revise this concept")
    gameplay = client.post(f"/projects/{pid}/art/looks/tobias/chat", json={"text": "and slower"}).json()
    assert gameplay["build"] == "Make Tobias walk slower" and gameplay["topic"] == "entity-tobias"
    assert client.post(f"/projects/{pid}/art/looks/tobias/approve", json={"file": "nope"}).status_code == 400
    client.post(f"/projects/{pid}/art/looks/tobias/approve", json={"file": rev["images"][0]})
    made = client.post(f"/projects/{pid}/art/models", json={}).json()
    assert made == {"queued": 1, "waiting_key": True}
    art = client.get(f"/projects/{pid}/art").json()
    tobias = next(o for o in art["objects"] if o["id"] == "tobias")
    assert tobias["yours"] and tobias["status"] == "approved" and tobias["look"]["model"]["status"] == "waiting_key"
    assert client.get(f"/projects/{pid}/art/files/{rev['images'][0]}").content == b"img4"
    assert client.get(f"/projects/{pid}/art/play").json()["models"] == {}
    client.__exit__(None, None, None)


def test_director_drafts_only_non_story_objects_then_batch_approve_and_rollback():
    drafts = LookDrafts(
        looks=[
            LookDraft(entity_id="baker", description="flour apron"),
            LookDraft(entity_id="inn", description="two storeys"),
        ]
    )
    llm = ScriptedLLM({StyleGuide: [GUIDE], LookDrafts: [drafts]})
    client, pid, drawn = make(llm)
    client.post(f"/projects/{pid}/art/style", json={})
    client.post(f"/projects/{pid}/art/style", json={"approve": True})
    assert client.post(f"/projects/{pid}/art/drafts").json() == {"total": 2}  # not Wren (hero) or Tobias (story)
    for _ in range(50):
        art = client.get(f"/projects/{pid}/art").json()
        if not art["batch"]:
            break
        time.sleep(0.05)
    status = {o["id"]: o["status"] for o in art["objects"]}
    assert status == {"wren": "empty", "tobias": "empty", "baker": "concept", "inn": "concept"}
    assert any("three-quarter view from slightly above" in p for p, _ in drawn)
    assert client.post(f"/projects/{pid}/art/drafts/approve").json() == {"approved": 2}
    versions = client.get(f"/projects/{pid}/art").json()["versions"]
    assert [v["summary"] for v in versions][-2:] == ["Drafted looks for 2 objects", "Approved 2 drafted looks"]
    client.post(f"/projects/{pid}/art/rollback", json={"version": versions[-2]["version"]})
    art = client.get(f"/projects/{pid}/art").json()
    assert {o["id"]: o["status"] for o in art["objects"]}["inn"] == "concept"
    assert next(o for o in art["objects"] if o["id"] == "inn")["look"]["chat"][-1]["text"] == "Draft approved."
    client.__exit__(None, None, None)


def test_a_batch_cut_off_by_a_restart_does_not_block_drafts_or_rollback():
    llm = ScriptedLLM({StyleGuide: [GUIDE]})
    client, pid, _ = make(llm)
    client.post(f"/projects/{pid}/art/style", json={})
    client.post(f"/projects/{pid}/art/style", json={"approve": True})
    rt = client.app.state.rt
    art = client.portal.call(rt.art.get, pid)
    art.batch = {"total": 3, "done": 1}
    client.portal.call(rt.art.save, pid, art)
    assert client.get(f"/projects/{pid}/art").json()["batch"] is None
    assert client.post(f"/projects/{pid}/art/rollback", json={"version": 1}).status_code == 200
    client.__exit__(None, None, None)


def test_approved_looks_become_models_and_an_interrupted_one_can_be_remade():
    made: list[tuple[bool, float]] = []

    class Maker:
        name = "tripo"

        async def __call__(self, image, mime, character, height):
            made.append((character, height))
            return b"glb", 0.85

    llm = ScriptedLLM({StyleGuide: [GUIDE], ArtTurn: [ArtTurn(look="stout, grey beard", reply="Three takes.")]})
    client, pid, _ = make(llm, maker=Maker())
    client.post(f"/projects/{pid}/art/style", json={})
    client.post(f"/projects/{pid}/art/style", json={"approve": True})
    turn = client.post(f"/projects/{pid}/art/looks/tobias/chat", json={"text": "stout, grey beard"}).json()
    client.post(f"/projects/{pid}/art/looks/tobias/approve", json={"file": turn["images"][0]})
    assert client.post(f"/projects/{pid}/art/models", json={}).json() == {"queued": 1, "waiting_key": False}
    for _ in range(50):
        tobias = next(o for o in client.get(f"/projects/{pid}/art").json()["objects"] if o["id"] == "tobias")
        if tobias["status"] == "ok":
            break
        time.sleep(0.02)
    assert tobias["look"]["model"] == {
        "status": "done",
        "provider": "tripo",
        "file": tobias["look"]["model"]["file"],
        "error": None,
        "cost": 0.85,
        "source": None,
    }
    assert made == [(True, 1.8)]
    played = client.get(f"/projects/{pid}/art/play").json()["models"]
    assert client.get(played["tobias"]).content == b"glb"

    rt = client.app.state.rt
    art = client.portal.call(rt.art.get, pid)
    art.looks["tobias"].model.status = "running"  # saved mid-model by a server that then stopped
    client.portal.call(rt.art.save, pid, art)
    tobias = next(o for o in client.get(f"/projects/{pid}/art").json()["objects"] if o["id"] == "tobias")
    assert tobias["look"]["model"]["status"] == "failed" and tobias["look"]["model"]["error"] == "interrupted"
    assert client.post(f"/projects/{pid}/art/models", json={}).json()["queued"] == 1
    client.__exit__(None, None, None)
