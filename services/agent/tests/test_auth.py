from fakes import HashEmbedding, ScriptedLLM
from fastapi.testclient import TestClient

from laken_agent.api import create_app
from laken_agent.auth import User
from laken_agent.config import Settings
from laken_agent.runtime import build_memory_runtime

USERS = {"alice-token": User(id="google:alice", email="alice@example.com"), "bob-token": User(id="google:bob")}

HTTPS = "https://testserver"  # the session cookie is Secure-only


def verify(credential: str) -> User:
    if credential not in USERS:
        raise ValueError("bad token")
    return USERS[credential]


def make_client():
    async def factory():
        return build_memory_runtime(ScriptedLLM(), HashEmbedding(size=16))

    settings = Settings(google_client_id="test.apps.googleusercontent.com", session_secret="s")
    return TestClient(create_app(factory, settings, verify), base_url=HTTPS)


def login(client, token):
    return client.post("/auth/google", json={"credential": token})


def test_requests_need_sign_in():
    with make_client() as client:
        assert client.get("/auth/me").status_code == 401
        assert client.post("/projects", json={"name": "x"}).status_code == 401
        assert client.get("/auth/config").json() == {"google_client_id": "test.apps.googleusercontent.com"}


def test_invalid_credential_is_rejected():
    with make_client() as client:
        assert login(client, "forged").status_code == 401
        assert client.get("/auth/me").status_code == 401


def test_projects_are_private_to_their_owner():
    with make_client() as alice:
        assert login(alice, "alice-token").json()["email"] == "alice@example.com"
        assert alice.get("/auth/me").json()["id"] == "google:alice"
        pid = alice.post("/projects", json={"name": "mine"}).json()["project_id"]
        assert alice.get(f"/projects/{pid}/brief").status_code == 200
        assert [p["id"] for p in alice.get("/projects").json()] == [pid]

        bob = TestClient(alice.app, base_url=HTTPS)
        login(bob, "bob-token")
        assert bob.get(f"/projects/{pid}/brief").status_code == 404
        assert bob.get(f"/projects/{pid}/world").status_code == 404
        assert bob.post(f"/projects/{pid}/chat", json={"message": "hi"}).status_code == 404
        assert bob.post(f"/projects/{pid}/rollback", json={"version": 0}).status_code == 404
        assert bob.get("/projects").json() == []

        alice.post("/auth/logout")
        assert alice.get(f"/projects/{pid}/brief").status_code == 401


def test_without_client_id_runs_as_local_user():
    async def factory():
        return build_memory_runtime(ScriptedLLM(), HashEmbedding(size=16))

    with TestClient(create_app(factory, Settings(google_client_id=None))) as client:
        assert client.get("/auth/me").json() == {"id": "local", "email": None, "name": "Local user", "auth": False}
        pid = client.post("/projects", json={"name": "x"}).json()["project_id"]
        assert client.get(f"/projects/{pid}/brief").status_code == 200
        older = client.portal.call(client.app.state.rt.repo.create_project, "from the CLI")
        assert {p["id"] for p in client.get("/projects").json()} == {pid, older}
