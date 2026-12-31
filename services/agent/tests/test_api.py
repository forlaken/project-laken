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
        assert found["entity-jo"]["activity"][-1] == {"version": 2, "from": "entity-dock", "summary": "Jo waves"}
        assert found["entity-dock"]["activity"] == [{"version": 1, "from": "abc123", "summary": "seed"}]
        assert found["game"]["group"] == "game" and found["dialogue-hi"]["of"] == "entity-jo"
        assert client.post(f"/projects/{pid}/parts/remove", json={"topic": "entity-dock"}).json() == {"version": 3}
        assert {p["topic"] for p in client.get(f"/projects/{pid}/parts").json()} == {"game"}
        assert client.post(f"/projects/{pid}/parts/remove", json={"topic": "game"}).status_code == 400
        assert client.get("/projects").json()[0]["status"] == "not generated"
