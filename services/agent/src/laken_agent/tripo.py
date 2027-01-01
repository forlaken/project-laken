"""Tripo, the Art phase's 3D generator: an approved concept image becomes a low-poly textured GLB; characters are
then rigged on a standard skeleton and given its preset idle, walk and run animations."""

import asyncio
import logging

import httpx

log = logging.getLogger(__name__)

API = "https://openapi.tripo3d.ai/v3"
MODEL = "P2-20260801"  # low-poly, game-ready topology
RIG = "v3.0-20260909"
# Preset motions per skeleton; a kind missing here is rigged but not animated.
MOTIONS = {
    "biped": ["preset:idle", "preset:walk", "preset:run"],
    "quadruped": ["preset:quadruped:walk"],
    "hexapod": ["preset:hexapod:walk"],
    "octopod": ["preset:octopod:walk"],
    "serpentine": ["preset:serpentine:march"],
    "aquatic": ["preset:aquatic:march"],
}
BROKE = 2010


class TripoError(RuntimeError):
    pass


class Tripo:
    name = "tripo"

    def __init__(self, key: str, base: str = API, poll: float = 3.0, limit: float = 900, transport=None):
        self.key, self.base, self.poll, self.limit, self.transport = key, base, poll, limit, transport

    async def __call__(self, image: bytes, mime: str, character: bool, height: float) -> tuple[bytes, float]:
        spent: list[float] = []
        async with httpx.AsyncClient(
            base_url=self.base, headers={"Authorization": f"Bearer {self.key}"}, timeout=60, transport=self.transport
        ) as c:
            ext = "jpg" if "jpeg" in mime else "png"
            token = (await self._ok(await c.post("/files", files={"file": (f"concept.{ext}", image, mime)})))[
                "file_token"
            ]
            made = await self._run(
                spent,
                c,
                "/generation/image-to-model",
                {
                    "input": token,
                    "model": MODEL,
                    "face_limit": 20000 if character else 12000,
                    "texture": True,
                    "pbr": True,
                },
            )
            last = made
            if character:
                check = await self._run(spent, c, "/animations/rig-check", {"input": made["task_id"]})
                if check["output"].get("riggable"):
                    kind = check["output"].get("rig_type") or "biped"
                    rig = {"input": made["task_id"], "model": RIG, "rig_type": kind, "out_format": "glb"}
                    if kind == "biped":
                        rig["spec"] = "mixamo"
                    last = await self._run(spent, c, "/animations/rig", rig)
                    if kind in MOTIONS:
                        last = await self._run(
                            spent,
                            c,
                            "/animations/retarget",
                            {
                                "input": last["task_id"],
                                "animations": MOTIONS[kind],
                                "animate_in_place": True,
                                "out_format": "glb",
                            },
                        )
                else:
                    log.info("Tripo can't rig %s; keeping it static", made["task_id"])
        async with httpx.AsyncClient(timeout=120, transport=self.transport) as dl:  # signed URL, no API key
            got = await dl.get(last["output"]["model_url"])
            got.raise_for_status()
        return got.content, round(sum(spent), 2)

    async def _run(self, spent: list[float], c: httpx.AsyncClient, path: str, body: dict) -> dict:
        task = (await self._ok(await c.post(path, json=body)))["task_id"]
        waited = 0.0
        while waited < self.limit:
            t = await self._ok(await c.get(f"/tasks/{task}"))
            if t["status"] == "success":
                spent.append(float(t.get("cost_amount") or 0) or float(t.get("credits_consumed") or 0) / 100)
                return t
            if t["status"] not in ("queued", "running"):
                raise TripoError(
                    f"{path} {t['status']}: {t.get('error_message') or t.get('error_code') or 'no reason given'}"
                )
            await asyncio.sleep(self.poll)
            waited += self.poll
        raise TripoError(f"{path} took over {self.limit:g} s")

    @staticmethod
    async def _ok(res: httpx.Response) -> dict:
        try:
            body = res.json()
        except ValueError:
            body = {}
        if res.status_code == 200 and body.get("code") == 0:
            return body["data"]
        if body.get("code") == BROKE:
            raise TripoError("The Tripo account has no credit left. Top it up at platform.tripo3d.ai")
        raise TripoError(f"Tripo {res.status_code}: {body.get('message') or res.text[:200]}")
