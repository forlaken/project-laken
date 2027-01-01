import time

from fakes import ScriptedLLM
from test_art import GUIDE, OPS, make

from fakes import HashEmbedding
from laken_agent.art import ArtTurn, StyleGuide, yours
from laken_agent.library import InMemoryAssetLibrary
from laken_agent.world.brief import CreativeBrief
from laken_agent.world.schema import Entity, WorldPatch


class Maker:
    name = "tripo"

    async def __call__(self, image, mime, character, height):
        return b"glb:" + image, 1.65


def new_game(client, style: str) -> str:
    rt = client.app.state.rt
    pid = client.post("/projects", json={"name": "second"}).json()["project_id"]
    brief = CreativeBrief(status="built", art_style=style, key_characters=["Tobias, the old ferryman"])
    client.portal.call(rt.repo.save_brief, pid, brief)
    client.portal.call(rt.repo.commit_patch, pid, WorldPatch.model_validate({"summary": "town", "ops": OPS}))
    client.post(f"/projects/{pid}/art/style", json={})
    client.post(f"/projects/{pid}/art/style", json={"approve": True})
    return pid


def model_for(client, pid: str, eid: str, file: str) -> dict:
    client.post(f"/projects/{pid}/art/looks/{eid}/approve", json={"file": file})
    client.post(f"/projects/{pid}/art/models", json={"ids": [eid]})
    for _ in range(100):
        o = next(o for o in client.get(f"/projects/{pid}/art").json()["objects"] if o["id"] == eid)
        if o["status"] == "ok":
            return o
        time.sleep(0.02)
    raise AssertionError(o)


def test_finished_looks_join_the_library_and_another_game_reuses_or_changes_them():
    turns = [
        ArtTurn(look="flour apron, round cheeks", reply="Three takes."),
        ArtTurn(look="tall, grey beard", reply="Three takes."),
        ArtTurn(look="flour apron, round cheeks", reply="Three takes."),
        ArtTurn(look="flour apron, round cheeks, red scarf", revise=True, reply="Added a scarf."),
    ]
    llm = ScriptedLLM({StyleGuide: [GUIDE] * 3, ArtTurn: turns})
    client, first, drawn = make(llm, maker=Maker())
    client.post(f"/projects/{first}/art/style", json={})
    client.post(f"/projects/{first}/art/style", json={"approve": True})
    baker = client.post(f"/projects/{first}/art/looks/baker/chat", json={"text": "flour apron"}).json()
    model_for(client, first, "baker", baker["images"][0])
    tobias = client.post(f"/projects/{first}/art/looks/tobias/chat", json={"text": "tall, grey beard"}).json()
    model_for(client, first, "tobias", tobias["images"][0])
    rows = client.app.state.rt.library.rows
    assert [row[0].description for row in rows.values()] == ["flour apron, round cheeks"]  # not story character

    second = new_game(client, "watercolor")
    found = client.get(f"/projects/{second}/art/looks/baker/library").json()
    assert [a["description"] for a in found] == ["flour apron, round cheeks"] and found[0]["cost"] == 1.65
    assert client.get(f"/projects/{second}/art/looks/tobias/library").json() == []  # a ferryman isn't a baker
    assert client.get(f"/projects/{second}/art/looks/inn/library").json() == []  # a building isn't a person
    asset = found[0]["id"]
    assert client.get(f"/projects/{second}/art/library/{asset}").content.startswith(b"img")

    n = len(drawn)
    offered = client.post(f"/projects/{second}/art/looks/baker/chat", json={"text": "flour apron"}).json()
    assert offered["library"] == [asset] and offered["images"] == [] and len(drawn) == n
    client.post(f"/projects/{second}/art/looks/baker/library", json={"asset": asset})
    used = next(o for o in client.get(f"/projects/{second}/art").json()["objects"] if o["id"] == "baker")
    assert used["status"] == "ok" and used["look"]["model"]["provider"] == "library"
    assert used["look"]["model"]["cost"] == 0 and used["look"]["description"] == "flour apron, round cheeks"
    played = client.get(f"/projects/{second}/art/play").json()["models"]["baker"]
    assert client.get(played).content.startswith(b"glb:img")
    client.post(f"/projects/{second}/art/looks/wren/library", json={"asset": asset})
    assert client.get(f"/projects/{second}/art/play").json()["variants"] == {"wren": 1}  # a tinted copy

    changed = client.post(
        f"/projects/{second}/art/looks/tobias/chat", json={"text": "add a red scarf", "library": asset}
    ).json()
    assert len(changed["images"]) == 1 and drawn[-1][1] == 1 and drawn[-1][0].startswith("Revise this concept")

    other = new_game(client, "pixel art")
    assert client.get(f"/projects/{other}/art/looks/baker/library").json() == []
    client.__exit__(None, None, None)


def test_story_characters_are_found_across_punctuation():
    brief = CreativeBrief(key_characters=["Tobias: the old ferryman", "Mara, the baker"])
    assert yours(brief, Entity(id="tobias", zone_id="town", type="npc", name="Tobias"))
    assert yours(brief, Entity(id="mara", zone_id="town", type="npc", name="Mara."))
    assert not yours(brief, Entity(id="jo", zone_id="town", type="npc", name="Jo"))
    hyphen = CreativeBrief(key_characters=["Anne-Marie, the keeper"])
    assert yours(hyphen, Entity(id="anne_marie", zone_id="town", type="npc", name="Anne-Marie"))
    assert not yours(hyphen, Entity(id="anne_sophie", zone_id="town", type="npc", name="Anne-Sophie"))
    quoted = CreativeBrief(key_characters=["'Tobias' the ferryman"])
    assert yours(quoted, Entity(id="tobias", zone_id="town", type="npc", name="Tobias"))


def test_an_older_concept_is_not_added_under_a_newer_description():
    turns = [ArtTurn(look="flour apron", reply="Three."), ArtTurn(look="green hat", reply="Three.")]
    client, pid, _ = make(ScriptedLLM({StyleGuide: [GUIDE], ArtTurn: turns}), maker=Maker())
    client.post(f"/projects/{pid}/art/style", json={})
    client.post(f"/projects/{pid}/art/style", json={"approve": True})
    first = client.post(f"/projects/{pid}/art/looks/baker/chat", json={"text": "flour apron"}).json()
    client.post(f"/projects/{pid}/art/looks/baker/chat", json={"text": "green hat"})
    model_for(client, pid, "baker", first["images"][0])
    assert len(client.app.state.rt.library.rows) == 0
    client.__exit__(None, None, None)


async def test_search_needs_the_same_style_family_and_a_similar_item():
    lib = InMemoryAssetLibrary(HashEmbedding())
    look = (b"png", "image/png")
    await lib.add("prop", "soft watercolor", "a tall pine tree", look, b"glb", 1.1, "painterly", "pine tree")
    await lib.add("prop", "soft watercolor", "a split-rail fence", look, b"glb", 1.1, "painterly", "wooden fence")

    found = await lib.search("prop", "soft watercolor", "a pine", family="painterly", item="pine tree")
    assert [a.item for a in found] == ["pine tree"]
    assert await lib.search("prop", "soft watercolor", "a pine", family="toon", item="pine tree") == []
    assert [a.item for a in await lib.search("prop", "soft watercolor", "tree")] == ["pine tree", "wooden fence"]
