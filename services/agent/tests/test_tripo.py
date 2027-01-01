import asyncio
import json

import httpx
import pytest

from laken_agent.tripo import Tripo, TripoError

CDN = "https://cdn.example/out.glb"


def fake(rig_type: str | None = "biped", balance: bool = True):
    calls: list[tuple[str, dict]] = []
    outputs = {
        "/v3/generation/image-to-model": {"model_url": CDN},
        "/v3/animations/rig-check": {"riggable": rig_type is not None, "rig_type": rig_type},
        "/v3/animations/rig": {"model_url": CDN},
        "/v3/animations/retarget": {"model_url": CDN},
    }
    tasks: dict[str, dict] = {}

    def handle(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if req.url.host == "cdn.example":
            assert "authorization" not in req.headers
            return httpx.Response(200, content=b"glb:" + str(len(calls)).encode())
        assert req.headers["authorization"] == "Bearer k"
        if path == "/v3/files":
            return httpx.Response(200, json={"code": 0, "data": {"file_token": "file_1"}})
        if path.startswith("/v3/tasks/"):
            t = tasks[path.rsplit("/", 1)[1]]
            t["polls"] += 1
            if t["polls"] < 2:
                return httpx.Response(200, json={"code": 0, "data": {"status": "running"}})
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {"task_id": t["id"], "status": "success", "output": t["output"], "cost_amount": "0.25"},
                },
            )
        if not balance:
            return httpx.Response(403, json={"code": 2010, "message": "Insufficient balance"})
        body = json.loads(req.content)
        calls.append((path, body))
        tid = f"t{len(calls)}"
        tasks[tid] = {"id": tid, "polls": 0, "output": outputs[path]}
        return httpx.Response(200, json={"code": 0, "data": {"task_id": tid}})

    return Tripo("k", poll=0, transport=httpx.MockTransport(handle)), calls


def test_character_is_rigged_on_a_mixamo_skeleton_and_animated():
    tripo, calls = fake()
    glb, cost = asyncio.run(tripo(b"png", "image/png", True, 1.8))
    assert [p for p, _ in calls] == [
        "/v3/generation/image-to-model",
        "/v3/animations/rig-check",
        "/v3/animations/rig",
        "/v3/animations/retarget",
    ]
    assert calls[0][1]["input"] == "file_1" and calls[0][1]["model"].startswith("P2")
    assert calls[2][1] == {
        "input": "t1",
        "model": "v3.0-20260909",
        "rig_type": "biped",
        "out_format": "glb",
        "spec": "mixamo",
    }
    assert calls[3][1]["input"] == "t3" and calls[3][1]["animations"] == ["preset:idle", "preset:walk", "preset:run"]
    assert calls[3][1]["animate_in_place"] is True
    assert glb.startswith(b"glb") and cost == 1.0


def test_creatures_get_their_own_skeleton_and_unriggable_ones_stay_static():
    tripo, calls = fake("quadruped")
    asyncio.run(tripo(b"png", "image/png", True, 1.2))
    assert "spec" not in calls[2][1] and calls[3][1]["animations"] == ["preset:quadruped:walk"]
    tripo, calls = fake(None)
    _, cost = asyncio.run(tripo(b"png", "image/png", True, 1.2))
    assert [p for p, _ in calls] == ["/v3/generation/image-to-model", "/v3/animations/rig-check"] and cost == 0.5


def test_buildings_are_not_rigged_and_an_empty_balance_says_so():
    tripo, calls = fake()
    asyncio.run(tripo(b"png", "image/png", False, 4))
    assert [p for p, _ in calls] == ["/v3/generation/image-to-model"]
    tripo, _ = fake(balance=False)
    with pytest.raises(TripoError, match="no credit"):
        asyncio.run(tripo(b"png", "image/png", False, 4))
