from fakes import HashEmbedding, ScriptedLLM
from fastapi.testclient import TestClient

from laken_agent.api import create_app
from laken_agent.config import Settings
from laken_agent.graph.build import EditDraft, RouteDecision
from laken_agent.jobs import run_job
from laken_agent.memory.semantic import load_seed_props
from laken_agent.runtime import build_memory_runtime

ZONE = {"op": "ADD_ZONE", "zone": {"id": "cove", "name": "Cove", "biome": "coast"}}


def make_client():
    llm = ScriptedLLM({RouteDecision: [RouteDecision(intent="edit")], EditDraft: [{"summary": "cove", "ops": [ZONE]}]})

    async def factory():
        rt = build_memory_runtime(llm, HashEmbedding(size=16))
        await rt.memory.upsert_props(load_seed_props())
        return rt

    return TestClient(create_app(factory, Settings(google_client_id=None)))


def test_chat_history_rollback_and_props():
    with make_client() as client:
        pid = client.post("/projects", json={"name": "demo", "skip_planning": True}).json()["project_id"]
        turn = client.post(f"/projects/{pid}/chat", json={"message": "make a cove"}).json()
        assert turn["outcome"]["version"] == 1
        assert client.get(f"/projects/{pid}/world").json()["world"]["zones"]["cove"]["biome"] == "coast"
        assert client.post(f"/projects/{pid}/rollback", json={"version": 0}).json() == {"version": 2, "game": None}
        assert client.get(f"/projects/{pid}/world").json()["world"]["zones"] == {}
        assert [v["version"] for v in client.get(f"/projects/{pid}/history").json()] == [0, 1, 2]
        assert client.get("/props/search", params={"q": "wooden barrel"}).json()[0]["id"] == "barrel_wood"


def test_unknown_project_is_404():
    with make_client() as client:
        assert client.post("/projects/proj_missing/chat", json={"message": "hi"}).status_code == 404


def test_new_project_starts_with_empty_brief():
    with make_client() as client:
        pid = client.post("/projects", json={"name": "demo"}).json()["project_id"]
        assert client.get(f"/projects/{pid}/brief").json()["status"] == "interviewing"


def test_chat_page_is_served():
    with make_client() as client:
        res = client.get("/")
        assert res.status_code == 200 and "Creative Director" in res.text


def test_generate_game_compiles_a_manifest():
    with make_client() as client:
        pid = client.post("/projects", json={"name": "demo", "skip_planning": True}).json()["project_id"]
        assert client.post(f"/projects/{pid}/generate").status_code == 409  # nothing built yet
        assert client.get(f"/projects/{pid}/jobs/latest").json() is None
        client.post(f"/projects/{pid}/chat", json={"message": "make a cove"})
        job = client.post(f"/projects/{pid}/generate").json()
        assert (job["world_version"], job["status"]) == (1, "queued")
        rt = client.app.state.rt  # stand in for the worker process
        client.portal.call(run_job, client.portal.call(rt.jobs.claim), rt.repo, rt.jobs, rt.memory.search_props)
        assert client.get(f"/projects/{pid}/jobs/latest").json()["status"] == "done"
        manifest = client.get(f"/projects/{pid}/jobs/{job['id']}/manifest").json()
        assert manifest["world_version"] == 1 and manifest["zones"][0]["id"] == "cove"
        assert client.get(f"/projects/{pid}/jobs/job_missing/manifest").status_code == 404


def test_chat_history_is_served_per_thread():
    with make_client() as client:
        pid = client.post("/projects", json={"name": "demo", "skip_planning": True}).json()["project_id"]
        thread = client.post(f"/projects/{pid}/chat", json={"message": "make a cove"}).json()["thread_id"]
        said = client.get(f"/projects/{pid}/chat/{thread}").json()
        assert [m["role"] for m in said["messages"]] == ["user", "director"] and said["interrupt"] is None
        assert client.get(f"/projects/{pid}/chat/entity-area_cove").json() == {"messages": [], "interrupt": None}
        assert [c["thread_id"] for c in client.get(f"/projects/{pid}/chats").json()] == [thread]
        assert [c["title"] for c in client.get(f"/projects/{pid}/chats").json()] == ["make a cove"]


def test_rollback_brings_back_the_game_built_from_that_version():
    with make_client() as client:
        pid = client.post("/projects", json={"name": "demo", "skip_planning": True}).json()["project_id"]
        client.post(f"/projects/{pid}/chat", json={"message": "make a cove"})
        rt = client.app.state.rt
        game = {"contract": 3, "version": 4, "modules": [{"name": "core", "code": "x"}], "changes": ["faster"]}
        manifest = {"project_id": pid, "world_version": 1, "zones": [], "instances": [], "quests": []}
        manifest |= {"dialogues": [], "rules": [], "game": game}
        client.portal.call(rt.jobs.publish, pid, 1, manifest)
        assert client.post(f"/projects/{pid}/rollback", json={"version": 0}).json() == {"version": 2, "game": None}
        assert client.post(f"/projects/{pid}/rollback", json={"version": 1}).json() == {"version": 3, "game": 4}
        games = client.get(f"/projects/{pid}/games").json()
        assert [(g["world_version"], g["version"]) for g in games] == [(1, 4), (3, 4)]
        status = client.get(f"/projects/{pid}/game").json()
        assert status["version"] == 4 and status["modules"] == [{"name": "core", "summary": "", "params": []}]


def test_parts_list_changes_from_other_chats_and_can_be_removed():
    from laken_agent.world.schema import WorldPatch

    with make_client() as client:
        pid = client.post("/projects", json={"name": "demo", "skip_planning": True}).json()["project_id"]
        rt = client.app.state.rt
        place = lambda eid, near=None: {
            "op": "ADD_ENTITY",
            "entity": {"id": eid, "zone_id": "cove", "type": "area" if near is None else "npc", "name": eid}
            | ({"placement": {"near": near}} if near else {}),
        }
        hello = {
            "id": "hi",
            "entity_id": "jo",
            "start_node": "aa",
            "nodes": [{"id": "aa", "speaker": "Jo", "text": "Hi"}],
        }
        seed = {
            "summary": "seed",
            "ops": [ZONE, place("dock"), place("jo", "dock"), {"op": "SET_DIALOGUE", "dialogue": hello}],
            "source": "abc123",
        }
        client.portal.call(rt.repo.commit_patch, pid, WorldPatch.model_validate(seed))
        jo = {"summary": "Jo waves", "ops": [{"op": "UPDATE_ENTITY", "entity_id": "jo", "description": "waves"}]}
        client.portal.call(rt.repo.commit_patch, pid, WorldPatch.model_validate(jo | {"source": "entity-dock~x1"}))
        found = {p["topic"]: p for p in client.get(f"/projects/{pid}/parts").json()}
        assert found["entity-jo"]["parent"] == "entity-dock" and found["entity-jo"]["status"] == "none"
        jo_v2 = found["entity-jo"]["activity"][-1]
        assert {k: jo_v2[k] for k in ("version", "from", "summary", "lines")} == {
            "version": 2,
            "from": "entity-dock",
            "summary": "Jo waves",
            "lines": ["New description: waves"],
        }
        assert [(a["version"], a["from"], a["lines"]) for a in found["entity-dock"]["activity"]] == [
            (1, "abc123", ["Added"])
        ]
        assert found["game"]["group"] == "game" and found["dialogue-hi"]["of"] == "entity-jo"
        shop = {
            "op": "SET_SHOP",
            "shop": {"id": "bait", "name": "Bait shop", "keeper": "jo", "stock": [{"good": "worm"}]},
        }
        walks = {"op": "UPDATE_ENTITY", "entity_id": "jo", "behavior": {"activity": "patrol", "route": ["dock", "jo"]}}
        stock = {
            "summary": "Jo sells bait",
            "source": "entity-jo",
            "ops": [
                {"op": "SET_ECONOMY", "economy": {}},
                {"op": "SET_GOOD", "good": {"id": "worm", "name": "Worm", "price": 2}},
                shop,
                walks,
            ],
        }
        client.portal.call(rt.repo.commit_patch, pid, WorldPatch.model_validate(stock))
        found = {p["topic"]: p for p in client.get(f"/projects/{pid}/parts").json()}
        assert found["shop-bait"]["parent"] == "entity-jo" and found["shop-bait"]["sells"] == ["good-worm"]
        assert found["good-worm"]["kind"] == "Good" and found["good-worm"]["sub"] == "gear · 2 coins"
        assert found["routine-jo"]["of"] == "entity-jo" and found["routine-jo"]["activity"][-1]["version"] == 3
        assert found["entity-jo"]["sub"] == "walks dock → jo"
        assert client.post(f"/projects/{pid}/parts/remove", json={"topic": "routine-jo"}).status_code == 400
        assert client.post(f"/projects/{pid}/parts/remove", json={"topic": "shop-bait"}).json()["version"] == 4
        gone = client.get(f"/projects/{pid}/parts/shop-bait/changes").json()
        assert [(a["version"], a["lines"]) for a in gone] == [(3, ["Added"]), (4, ["Removed"])]
        assert client.post(f"/projects/{pid}/parts/remove", json={"topic": "good-worm"}).json()["version"] == 5
        assert client.post(f"/projects/{pid}/parts/remove", json={"topic": "entity-dock"}).json() == {
            "version": 6,
            "live": False,
        }
        assert {p["topic"] for p in client.get(f"/projects/{pid}/parts").json()} == {"game"}
        assert client.post(f"/projects/{pid}/parts/remove", json={"topic": "game"}).status_code == 400
        assert client.get("/projects").json()[0]["status"] == "not generated"


def test_a_world_edit_after_a_build_is_published_live_with_that_build():
    from laken_agent.jobs import publish_live
    from laken_agent.manifest import compile_manifest
    from laken_agent.world.schema import WorldPatch

    with make_client() as client:
        pid = client.post("/projects", json={"name": "demo", "skip_planning": True}).json()["project_id"]
        client.post(f"/projects/{pid}/chat", json={"message": "make a cove"})
        rt = client.app.state.rt
        add = lambda eid, kind: {
            "op": "ADD_ENTITY",
            "entity": {"id": eid, "zone_id": "cove", "type": kind, "name": eid},
        }
        commit = lambda *ops: client.portal.call(rt.repo.commit_patch, pid, WorldPatch(summary="x", ops=list(ops)))
        assert client.portal.call(publish_live, rt.repo, rt.jobs, rt.memory.search_props, pid) is None  # no build yet
        commit(add("well", "landmark"))
        _, world = client.portal.call(rt.repo.get_state, pid)
        built = compile_manifest(pid, 2, world, {}).model_dump(mode="json")
        built["instances"] = [i | {"position": [9.0, 0.0, 9.0]} for i in built["instances"]]  # as translated
        built["game"] = {"contract": 3, "version": 4, "modules": [{"name": "core", "code": "x"}]}
        client.portal.call(rt.jobs.publish, pid, 2, built)
        commit(
            add("fence", "prop"),
            add("crate", "prop") | {"entity": add("crate", "prop")["entity"] | {"placement": {"near": "well"}}},
        )
        _, world = client.portal.call(rt.repo.get_state, pid)
        fixed = {i.id: i.position for i in compile_manifest(pid, 3, world, {}).instances}
        job = client.portal.call(publish_live, rt.repo, rt.jobs, rt.memory.search_props, pid)
        live = client.get(f"/projects/{pid}/jobs/{job.id}/manifest").json()
        spots = {i["id"]: i["position"] for i in live["instances"]}
        assert live["live"] and live["world_version"] == 3 and live["game"]["version"] == 4
        assert spots["well"] == [9.0, 0.0, 9.0] and "fence" in spots and spots["fence"] != [9.0, 0.0, 9.0]
        assert [spots["crate"][k] - 9.0 for k in (0, 2)] == [fixed["crate"][k] - fixed["well"][k] for k in (0, 2)]
        commit({"op": "UPDATE_ENTITY", "entity_id": "crate", "placement": {"position": [3.0, 0.0, 3.0]}})
        again = client.portal.call(publish_live, rt.repo, rt.jobs, rt.memory.search_props, pid)
        again = client.get(f"/projects/{pid}/jobs/{again.id}/manifest").json()["instances"]
        assert next(i["position"] for i in again if i["id"] == "crate") == [3.0, 0.0, 3.0]
        games = client.get(f"/projects/{pid}/games").json()
        assert [(g["world_version"], g["version"], g["live"]) for g in games] == [
            (2, 4, False),
            (3, 4, True),
            (4, 4, True),
        ]
        client.portal.call(rt.jobs.create, pid, 3)
        assert client.portal.call(rt.jobs.publish, pid, 3, live, True) is None  # not while a Generate runs


def test_build_progress_is_empty_when_no_build_runs():
    with make_client() as client:
        pid = client.post("/projects", json={"name": "demo"}).json()["project_id"]
        assert client.get(f"/projects/{pid}/build").json() == []


def test_a_quest_added_in_another_chat_shows_in_its_giver_chat():
    from datetime import UTC, datetime

    from laken_agent.modules import part_changes
    from laken_agent.world.apply import apply_patch
    from laken_agent.world.repo import WorldVersion
    from laken_agent.world.schema import WorldPatch, WorldState

    thing = lambda eid, kind: {"op": "ADD_ENTITY", "entity": {"id": eid, "zone_id": "cove", "type": kind, "name": eid}}
    seed = {"summary": "seed", "source": "abc123", "ops": [ZONE, thing("jo", "npc"), thing("lure", "item")]}
    find = {"id": "find", "title": "Find the lure", "giver": "jo", "target_entity": "lure"}
    quest = {"summary": "Jo asks for the lure", "source": "abc123~x1", "ops": [{"op": "ADD_QUEST", "quest": find}]}
    states = [WorldState()]
    history = [WorldVersion(version=0, summary="new", patch=None, created_at=datetime.now(UTC))]
    moved = {"op": "UPDATE_ENTITY", "entity_id": "lure", "placement": {"position": [12, 0, -40]}}
    move = {"summary": "Move the lure", "source": "abc123", "ops": [moved]}
    for i, raw in enumerate((seed, quest, move), 1):
        patch = WorldPatch.model_validate(raw)
        states.append(apply_patch(states[-1], patch))
        history.append(WorldVersion(version=i, summary=raw["summary"], patch=raw, created_at=datetime.now(UTC)))
    found = part_changes(history, states)
    assert found["entity-lure"][-1]["lines"] == ["Placed at: x 12, z -40"]
    jo = found["entity-jo"][-1]
    assert jo["version"] == 2 and jo["from"] == "abc123" and jo["summary"] == "Jo asks for the lure"
    assert "In “Find the lure”: Gives this quest: the player gets it by talking to them" in jo["lines"]
    assert "Says (quest offer): Find the lure" in jo["lines"]
