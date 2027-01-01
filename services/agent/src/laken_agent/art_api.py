"""HTTP routes of the Art phase (see art.py): style guide, per-object looks and concepts, drafts, models, versions."""

import asyncio
import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from .art import (
    CHARACTERS,
    SIZES,
    Artist,
    ArtState,
    Look,
    Message,
    Model3D,
    artable,
    concept_prompt,
    draw_concepts,
    gemini_drawer,
    status,
    style_of,
    yours,
)
from .config import Settings
from .library import LOOK_MATCH, Asset, item_of, kind_of
from .tripo import Tripo
from .world.brief import CreativeBrief

log = logging.getLogger(__name__)


class StyleRequest(BaseModel):
    style: str | None = None
    feedback: str | None = None
    approve: bool = False


class LookChat(BaseModel):
    text: str
    pick: str | None = None
    library: str | None = None  # a shared library look to change instead of drawing from scratch


class UseAsset(BaseModel):
    asset: str


class Approve(BaseModel):
    file: str


class MakeModels(BaseModel):
    ids: list[str] | None = None


class ArtRollback(BaseModel):
    version: int


def add_art_routes(app: FastAPI, Project: Any, settings: Settings) -> None:
    locks: dict[str, asyncio.Lock] = {}
    tasks: set[asyncio.Task] = set()

    def rt(request: Request):
        return request.app.state.rt

    def artist(request: Request) -> Artist:
        r = rt(request)
        if r.artist is None:
            from .runtime import gemini_chat

            key = settings.resolved_gemini_key()
            if not key:
                raise HTTPException(503, "Set GEMINI_API_KEY to draw concepts")
            r.artist = Artist(
                gemini_chat(settings, settings.chat_model),
                gemini_chat(settings, settings.fast_model),
                gemini_drawer(key, settings.image_model),
                Tripo(tk) if (tk := settings.resolved_tripo_key()) else None,
            )
        return r.artist

    drafting: set[str] = set()  # projects with a draft batch running here; a saved batch without one was cut off
    # (project, object) -> concept being modelled here; a saved "running" without one was cut off
    modelling: dict[tuple[str, str], str] = {}

    def cut_off(pid: str, eid: str, look) -> bool:
        return bool(look and look.model and look.model.status == "running" and (pid, eid) not in modelling)

    def lock(pid: str) -> asyncio.Lock:
        return locks.setdefault(pid, asyncio.Lock())

    def spawn(coro) -> None:
        t = asyncio.create_task(coro)
        tasks.add(t)
        t.add_done_callback(tasks.discard)

    async def context(request: Request, pid: str):
        r = rt(request)
        brief = await r.repo.get_brief(pid) or CreativeBrief()
        _, world = await r.repo.get_state(pid)
        return r, brief, world

    def url(pid: str, fid: str | None) -> str | None:
        return f"/projects/{pid}/art/files/{fid}" if fid else None

    async def matches(r, guide, e, text: str, least: float = 0.0) -> list[Asset]:
        """Shared library looks of this kind and item in the guide's style family, closest to the text first."""
        if r.library is None:
            return []
        try:
            return await r.library.search(
                kind_of(e.type), guide.style, text, least=least, family=guide.shader, item=item_of(e)
            )
        except Exception:  # the library only saves money; a failed search must not stop a drawing
            log.warning("library search failed", exc_info=True)
            return []

    async def adopt(r, pid: str, look: Look, e, aid: str) -> None:
        """Gives the look a shared library look as its approved concept and finished model, at no cost."""
        a, concept, glb = await r.library.asset(aid), await r.library.concept(aid), await r.library.model(aid)
        if a is None or concept is None or glb is None:
            raise HTTPException(404, "no such library look")
        look.description = a.description
        cf = await r.art.put_file(pid, concept[0], concept[1])
        mf = await r.art.put_file(pid, glb, "model/gltf-binary")
        look.concepts.append(cf)
        look.approved, look.fit, look.suggested = cf, e.type, []
        look.model = Model3D(status="done", provider="library", file=mf, cost=0.0, source=aid)
        text = "Using a look from the shared library, with its 3D model, at no cost."
        look.chat.append(Message(role="system", text=text, images=[cf]))

    def offer(n: int) -> str:
        looks = "1 look" if n == 1 else f"{n} looks"
        return (
            f"The shared library already has {looks} like this in your style, each with a finished 3D model. "
            "Use one as is for free, pick one and tell me what to change, or draw new concepts."
        )

    @app.get("/projects/{project_id}/art")
    async def get_art(project_id: Project, request: Request) -> dict:
        r, brief, world = await context(request, project_id)
        art = await r.art.get(project_id)
        objects = []
        for e in artable(world).values():
            look = art.looks.get(e.id)
            if cut_off(project_id, e.id, look):
                look = look.model_copy(
                    update={"model": look.model.model_copy(update={"status": "failed", "error": "interrupted"})}
                )
            objects.append(
                {
                    "id": e.id,
                    "topic": f"entity-{e.id}",
                    "name": e.name,
                    "type": e.type,
                    "yours": yours(brief, e),
                    "status": status(look, e),
                    "look": look.model_dump(mode="json") if look else None,
                }
            )
        versions = [v.model_dump(mode="json") for v in await r.art.versions(project_id)]
        data = art.model_dump(mode="json", include={"guide", "guide_chat", "batch", "version"})
        if project_id not in drafting:
            data["batch"] = None
        return data | {"style": style_of(brief, world), "objects": objects, "versions": versions}

    @app.get("/projects/{project_id}/art/files/{file_id}")
    async def art_file(project_id: Project, file_id: str, request: Request) -> Response:
        found = await rt(request).art.file(project_id, file_id)
        if not found:
            raise HTTPException(404, "no such file")
        # Revalidated on every use, so a signed-out browser can't reuse it; the ETag makes that cheap.
        headers = {"Cache-Control": "private, no-cache", "ETag": f'"{file_id}"'}
        if request.headers.get("if-none-match") == headers["ETag"]:
            return Response(status_code=304, headers=headers)
        return Response(found[0], media_type=found[1], headers=headers)

    @app.get("/projects/{project_id}/art/play")
    async def art_for_play(project_id: Project, request: Request) -> dict:
        """What the textured view draws: the style guide and each object's model; anything else stays grey."""
        r, _, world = await context(request, project_id)
        art = await r.art.get(project_id)
        ents = artable(world)
        models = {
            i: url(project_id, look.model.file)
            for i, look in art.looks.items()
            if i in ents and status(look, ents[i]) == "ok" and look.model and look.model.file
        }
        # Objects sharing a library look get a variant number, so the view tints and sizes each copy differently.
        sharing: dict[str, int] = {}
        variants = {}
        for i, look in art.looks.items():
            if i in models and look.model.source:
                n = sharing[look.model.source] = sharing.get(look.model.source, -1) + 1
                if n:
                    variants[i] = n
        guide = art.guide.model_dump(mode="json") if art.guide else None
        return {"guide": guide, "models": models, "variants": variants}

    @app.post("/projects/{project_id}/art/style")
    async def art_style(project_id: Project, body: StyleRequest, request: Request) -> dict:
        r, brief, world = await context(request, project_id)
        async with lock(project_id):
            art = await r.art.get(project_id)
            if body.approve:
                if not art.guide:
                    raise HTTPException(409, "draft the style guide first")
                art.guide.approved = True
                art.guide_chat.append(Message(role="system", text="Style guide approved."))
                await r.art.save(project_id, art, "Style guide approved")
                return {"version": art.version}
            if body.style and body.style.strip():
                brief.art_style = body.style.strip()  # the user's choice becomes the plan's art style
                await r.repo.save_brief(project_id, brief)
            style = style_of(brief, world)
            if not style:
                raise HTTPException(409, "choose an art style first")
        said = body.feedback or (f"Art style: {body.style}" if body.style else None)
        guide = await artist(request).guide(style, brief, art.guide, body.feedback)
        async with lock(project_id):
            art = await r.art.get(project_id)
            if said:
                art.guide_chat.append(Message(role="user", text=said))
            art.guide = guide
            art.guide_chat.append(
                Message(
                    role="director",
                    text=f"Here's the style guide from your art style: {guide.notes} Approve it, or tell me what to change.",
                )
            )
            await r.art.save(project_id, art)
        return {"version": art.version}

    def entity(world, eid: str):
        e = artable(world).get(eid)
        if e is None:
            raise HTTPException(404, f"{eid} has no look to make (it isn't a world object)")
        return e

    def approved_guide(art: ArtState):
        if not art.guide or not art.guide.approved:
            raise HTTPException(409, "approve the style guide first")
        return art.guide

    @app.post("/projects/{project_id}/art/looks/{entity_id}/chat")
    async def look_chat(project_id: Project, entity_id: str, body: LookChat, request: Request) -> dict:
        r, brief, world = await context(request, project_id)
        e = entity(world, entity_id)
        art = await r.art.get(project_id)
        guide = approved_guide(art)
        painter = artist(request)
        look = art.looks.get(entity_id)
        chosen = await r.library.asset(body.library) if body.library and r.library else None
        if body.library and chosen is None:
            raise HTTPException(404, "no such library look")
        if chosen:  # changes are to the library look, so the director reads its description
            look = (look or Look(entity_id=entity_id)).model_copy(update={"description": chosen.description})
        turn = await painter.turn(e, look, body.text)
        files: list[str] = []
        offered: list[Asset] = []
        if turn.look:
            if chosen:
                base = await r.library.concept(chosen.id)
            else:
                base_id = body.pick or (look.concepts[-1] if turn.revise and look and look.concepts else None)
                base = await r.art.file(project_id, base_id) if turn.revise and base_id else None
            if not base:
                offered = await matches(r, guide, e, turn.look, LOOK_MATCH)
            prompt = concept_prompt(guide, e, turn.look, brief.setting)
            if base:
                prompt = f"Revise this concept: {body.text}. Keep the subject, style, pose and framing otherwise.\n\n{prompt}"
            if not offered:
                files = await draw_concepts(r.art, painter, project_id, prompt, 1 if base else 3, base)
        async with lock(project_id):
            art = await r.art.get(project_id)
            look = art.looks.setdefault(entity_id, Look(entity_id=entity_id))
            look.chat.append(Message(role="user", text=body.text))
            if turn.look:
                look.description, look.by = turn.look, "user"
                look.concepts += files
                look.suggested = [a.id for a in offered]
            if offered:
                reply = offer(len(offered))
            else:
                reply = turn.reply if files or not turn.look else turn.reply + " (The drawing failed; try again.)"
            look.chat.append(Message(role="director", text=reply, images=files, library=[a.id for a in offered]))
            if turn.build:
                look.chat.append(Message(role="system", text=f"Sent to the Build chat: {turn.build}"))
            await r.art.save(project_id, art)
        return {
            "reply": reply,
            "images": files,
            "library": [a.id for a in offered],
            "build": turn.build,
            "topic": f"entity-{entity_id}",
        }

    @app.get("/projects/{project_id}/art/looks/{entity_id}/library")
    async def library_for(project_id: Project, entity_id: str, request: Request) -> list[dict]:
        """The shared library's looks for this object in the game's style, closest to its description first."""
        r, _, world = await context(request, project_id)
        e = entity(world, entity_id)
        art = await r.art.get(project_id)
        if not art.guide or not art.guide.approved:
            return []
        look = art.looks.get(entity_id)
        text = (look.description if look else "") or f"{e.name}. {e.description}"
        found = await matches(r, art.guide, e, text)
        return [a.model_dump(include={"id", "description", "cost", "score"}) for a in found]

    @app.get("/projects/{project_id}/art/library/{asset_id}")
    async def library_image(project_id: Project, asset_id: str, request: Request) -> Response:
        r = rt(request)
        found = await r.library.concept(asset_id) if r.library else None
        if not found:
            raise HTTPException(404, "no such library look")
        tag = '"' + asset_id + '"'
        headers = {"Cache-Control": "private, no-cache", "ETag": tag}
        if request.headers.get("if-none-match") == tag:
            return Response(status_code=304, headers=headers)
        return Response(found[0], media_type=found[1], headers=headers)

    @app.post("/projects/{project_id}/art/looks/{entity_id}/library")
    async def use_library(project_id: Project, entity_id: str, body: UseAsset, request: Request) -> dict:
        r, _, world = await context(request, project_id)
        e = entity(world, entity_id)
        if r.library is None:
            raise HTTPException(404, "no such library look")
        async with lock(project_id):
            art = await r.art.get(project_id)
            approved_guide(art)
            look = art.looks.setdefault(entity_id, Look(entity_id=entity_id))
            await adopt(r, project_id, look, e, body.asset)
            await r.art.save(project_id, art, f"{e.name}: look from the library")
        return {"version": art.version}

    @app.post("/projects/{project_id}/art/looks/{entity_id}/draw")
    async def draw_new(project_id: Project, entity_id: str, request: Request) -> dict:
        """Draws new concepts from the look's description instead of using the library looks offered for it."""
        r, brief, world = await context(request, project_id)
        e = entity(world, entity_id)
        art = await r.art.get(project_id)
        guide = approved_guide(art)
        look = art.looks.get(entity_id)
        if not look or not look.description:
            raise HTTPException(409, "describe it first")
        prompt = concept_prompt(guide, e, look.description, brief.setting)
        files = await draw_concepts(r.art, artist(request), project_id, prompt, 3)
        async with lock(project_id):
            art = await r.art.get(project_id)
            look = art.looks.setdefault(entity_id, Look(entity_id=entity_id))
            look.concepts += files
            look.suggested = []
            said = "New concepts." if files else "The drawing failed; try again."
            look.chat.append(Message(role="director", text=said, images=files))
            await r.art.save(project_id, art)
        return {"images": files}

    @app.post("/projects/{project_id}/art/looks/{entity_id}/approve")
    async def approve_look(project_id: Project, entity_id: str, body: Approve, request: Request) -> dict:
        r, _, world = await context(request, project_id)
        e = entity(world, entity_id)
        async with lock(project_id):
            art = await r.art.get(project_id)
            look = art.looks.get(entity_id)
            if not look or body.file not in look.concepts:
                raise HTTPException(400, "approve one of this object's concepts")
            if (look.approved, look.fit) != (body.file, e.type):
                look.approved, look.fit, look.model = body.file, e.type, None
            look.chat.append(Message(role="system", text="Concept approved.", images=[body.file]))
            await r.art.save(project_id, art, f"{e.name}: concept approved")
        return {"version": art.version}

    @app.post("/projects/{project_id}/art/drafts")
    async def draft_looks(project_id: Project, request: Request) -> dict:
        """The director drafts looks for every object without one, except the user's story characters."""
        r, brief, world = await context(request, project_id)
        painter = artist(request)
        async with lock(project_id):
            art = await r.art.get(project_id)
            guide = approved_guide(art)
            if project_id in drafting:
                raise HTTPException(409, "drafts are already being made")
            todo = [
                e for e in artable(world).values() if not yours(brief, e) and status(art.looks.get(e.id), e) == "empty"
            ]
            if not todo:
                raise HTTPException(409, "every object already has a look or a draft")
            art.batch = {"total": len(todo), "done": 0}
            await r.art.save(project_id, art)
            drafting.add(project_id)
        spawn(run_drafts(r, painter, project_id, brief, guide, todo))
        return {"total": len(todo)}

    async def run_drafts(r, painter: Artist, pid: str, brief, guide, todo) -> None:
        made = 0
        try:
            texts: dict[str, str] = {}
            for i in range(0, len(todo), 25):
                texts |= await painter.drafts(guide, brief, todo[i : i + 25])
            gate = asyncio.Semaphore(6)

            async def one(e) -> None:
                nonlocal made
                text = texts.get(e.id)
                files: list[str] = []
                offered: list[Asset] = []
                if text:
                    async with gate:
                        offered = await matches(r, guide, e, text, LOOK_MATCH)
                        if not offered:
                            prompt = concept_prompt(guide, e, text, brief.setting)
                            files = await draw_concepts(r.art, painter, pid, prompt, 1)
                async with lock(pid):
                    art = await r.art.get(pid)
                    if text and status(art.looks.get(e.id), e) == "empty":
                        look = art.looks.setdefault(e.id, Look(entity_id=e.id))
                        look.description, look.by, look.concepts = text, "director", files
                        look.suggested = [a.id for a in offered]
                        said = f"Draft look: {text}" + (" " + offer(len(offered)) if offered else "")
                        look.chat.append(Message(role="director", text=said, images=files, library=look.suggested))
                        made += 1
                    if art.batch:
                        art.batch["done"] += 1
                    await r.art.save(pid, art)

            await asyncio.gather(*(one(e) for e in todo))
        except Exception:
            log.warning("drafting looks failed for %s", pid, exc_info=True)
        finally:
            async with lock(pid):
                drafting.discard(pid)
                art = await r.art.get(pid)
                art.batch = None
                await r.art.save(pid, art, f"Drafted looks for {made} objects" if made else "")

    @app.post("/projects/{project_id}/art/drafts/approve")
    async def approve_drafts(project_id: Project, request: Request) -> dict:
        r, _, world = await context(request, project_id)
        ents = artable(world)
        async with lock(project_id):
            art = await r.art.get(project_id)
            done = 0
            for i, look in art.looks.items():
                if i not in ents or look.by != "director" or look.approved:
                    continue
                if look.concepts:
                    look.approved, look.fit, look.model = look.concepts[-1], ents[i].type, None
                    look.chat.append(Message(role="system", text="Draft approved.", images=[look.approved]))
                    done += 1
                elif look.suggested and r.library:  # the closest library look, model included
                    await adopt(r, project_id, look, ents[i], look.suggested[0])
                    done += 1
            if done:
                await r.art.save(project_id, art, f"Approved {done} drafted looks")
        return {"approved": done}

    @app.post("/projects/{project_id}/art/models")
    async def make_models(project_id: Project, body: MakeModels, request: Request) -> dict:
        """Sends approved concepts without a model to the 3D generator."""
        r, brief, world = await context(request, project_id)
        ents = artable(world)
        maker = artist(request).maker
        async with lock(project_id):
            art = await r.art.get(project_id)
            todo = [
                i
                for i, look in art.looks.items()
                if i in ents
                and look.approved
                and (body.ids is None or i in body.ids)
                and status(look, ents[i]) in ("approved", "review")
                and not (look.model and look.model.status == "running" and (project_id, i) in modelling)
            ]
            for i in todo:
                art.looks[i].model = Model3D(
                    status="running" if maker else "waiting_key", provider=maker and maker.name
                )
                art.looks[i].chat.append(
                    Message(
                        role="system",
                        text=f"Making its 3D model with {maker.name} (usually 2–5 minutes). I'll post here when it's ready."
                        if maker
                        else "Its 3D model waits until a 3D generator key is set.",
                    )
                )
            await r.art.save(project_id, art)
        if maker:
            for i in todo:
                modelling[(project_id, i)] = art.looks[i].approved
                spawn(run_model(r, maker, project_id, i, ents[i], not yours(brief, ents[i])))
        return {"queued": len(todo), "waiting_key": maker is None}

    async def run_model(r, maker, pid: str, eid: str, e, share: bool) -> None:
        """Makes the approved concept's model; one not from the user's story then joins the shared library."""
        art = await r.art.get(pid)
        fid = art.looks[eid].approved
        try:
            data, mime = await r.art.file(pid, fid)
            glb, cost = await maker(data, mime, e.type in CHARACTERS, SIZES[e.type][0])
            file = await r.art.put_file(pid, glb, "model/gltf-binary")
            out = Model3D(status="done", provider=maker.name, file=file, cost=cost)
        except Exception as ex:
            log.warning("3D model failed for %s/%s", pid, eid, exc_info=True)
            out = Model3D(status="failed", provider=maker.name, error=str(ex)[:300])
        # only a concept drawn for the look's current description is indexed under it
        drawn = next(
            (m.images for m in reversed(art.looks[eid].chat) if m.role == "director" and (m.images or m.library)), []
        )
        if out.status == "done" and share and fid in drawn and r.library and art.guide:
            try:
                about = art.looks[eid].description or f"{e.name}. {e.description}"
                await r.library.add(
                    kind_of(e.type), art.guide.style, about, (data, mime), glb, cost, art.guide.shader, item_of(e)
                )
            except Exception:
                log.warning("adding %s/%s to the library failed", pid, eid, exc_info=True)
        try:
            await save_model(r, pid, eid, e, fid, out)
        finally:
            if modelling.get((pid, eid)) == fid:  # a newer concept's model may have taken the slot
                del modelling[(pid, eid)]

    async def save_model(r, pid: str, eid: str, e, fid: str, out: Model3D) -> None:
        async with lock(pid):
            art = await r.art.get(pid)
            look = art.looks.get(eid)
            if look and look.approved == fid:
                look.model = out
                done = out.status == "done"
                look.chat.append(
                    Message(
                        role="system",
                        text=f"3D model ready, made by {out.provider}"
                        + (f" for ${out.cost:.2f}" if out.cost is not None else "")
                        + ". It's in the textured view now."
                        if done
                        else f"3D model failed: {out.error}. Use Make 3D models in the Art panel to try again.",
                    )
                )
                await r.art.save(pid, art, f"{e.name}: 3D model" if done else "")

    @app.post("/projects/{project_id}/art/rollback")
    async def art_rollback(project_id: Project, body: ArtRollback, request: Request) -> dict:
        """Restores the looks of an earlier art version as a new version; chats keep their full history."""
        r = rt(request)
        async with lock(project_id):
            old, cur = await r.art.at(project_id, body.version), await r.art.get(project_id)
            if old is None:
                raise HTTPException(404, f"no art version {body.version}")
            if project_id in drafting:
                raise HTTPException(409, "The director is still drafting looks; roll back when it's done")
            for i, look in cur.looks.items():
                old.looks.setdefault(i, Look(entity_id=i)).chat = look.chat
            old.guide_chat, old.batch = cur.guide_chat, None
            await r.art.save(project_id, old, f"Rolled back to art version {body.version}")
        return {"version": old.version}
