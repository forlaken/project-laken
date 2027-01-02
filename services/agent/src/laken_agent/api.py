import logging
import secrets
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from .art_api import add_art_routes
from .auth import LOCAL_USER, TokenVerifier, User, google_verifier
from .config import Settings
from .graph import progress
from .graph.runner import ChatHistory, TurnResult
from .jobs import GameVersion, Job, publish_live
from .manifest import GameModule, match_assets, restore_manifest
from .modules import part_changes, parts
from .runtime import Runtime, build_pg_runtime
from .usage import counting
from .world.apply import PatchError
from .world.brief import CreativeBrief
from .world.index import storyboard
from .world.repo import ChatInfo, ProjectNotFound, VersionNotFound, WorldVersion
from .world.schema import Chapter, WorldPatch, WorldState
from .world.topics import members, topic_of

log = logging.getLogger(__name__)


class CreateProject(BaseModel):
    name: str
    skip_planning: bool = False


class ChatRequest(BaseModel):
    message: str
    thread_id: str | None = None


class ResumeRequest(BaseModel):
    value: Any


class RemovePart(BaseModel):
    topic: str


class SetChapters(BaseModel):
    chapters: list[Chapter]
    summary: str = "Organized the main story's chapters"


class RollbackRequest(BaseModel):
    version: int


class GoogleLogin(BaseModel):
    credential: str


def create_app(
    runtime_factory: Callable[[], Awaitable[Runtime]] | None = None,
    settings: Settings | None = None,
    verify_token: TokenVerifier | None = None,
) -> FastAPI:
    settings = settings or Settings()
    client_id = settings.google_client_id
    if client_id and verify_token is None:
        verify_token = google_verifier(client_id)
    if not client_id:
        log.warning("LAKEN_GOOGLE_CLIENT_ID is not set: the API is unauthenticated; keep it on localhost")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        factory = runtime_factory or (lambda: build_pg_runtime(settings))
        app.state.rt = await factory()
        try:
            yield
        finally:
            await app.state.rt.aclose()

    app = FastAPI(title="Laken Creative Director", lifespan=lifespan)
    app.add_middleware(
        SessionMiddleware, secret_key=settings.session_secret or secrets.token_urlsafe(32), https_only=True
    )

    @app.exception_handler(ProjectNotFound)
    async def _project_missing(_: Request, exc: ProjectNotFound):
        return JSONResponse(status_code=404, content={"detail": f"project {exc.args[0]} not found"})

    def rt(request: Request) -> Runtime:
        return request.app.state.rt

    async def shown_live(r: Runtime, project_id: str) -> bool:
        """Publishes the saved world to the view right away; False when only a Generate can show it."""
        try:
            return await publish_live(r.repo, r.jobs, r.memory.search_props, project_id) is not None
        except Exception:  # the edit is saved either way, and the next Generate shows it
            log.warning("live publish failed for %s", project_id, exc_info=True)
            return False

    async def live(project_id: str, result: TurnResult, r: Runtime) -> None:
        if result.outcome and result.outcome.get("status") == "committed":
            result.outcome["live"] = await shown_live(r, project_id)

    def current_user(request: Request) -> User:
        if not client_id:
            return LOCAL_USER
        if "user" not in request.session:
            raise HTTPException(401, "sign in required")
        return User.model_validate(request.session["user"])

    CurrentUser = Annotated[User, Depends(current_user)]

    async def owned_project(project_id: str, request: Request, user: CurrentUser) -> str:
        owner = await rt(request).repo.get_owner(project_id)
        if client_id and owner != user.id:
            raise ProjectNotFound(project_id)  # don't reveal that someone else's project exists
        return project_id

    Project = Annotated[str, Depends(owned_project)]

    @app.get("/auth/config")
    async def auth_config() -> dict:
        return {"google_client_id": client_id}

    @app.post("/auth/google")
    async def google_login(body: GoogleLogin, request: Request) -> User:
        if not client_id:
            raise HTTPException(400, "Google sign-in is not configured")
        try:
            user = await run_in_threadpool(verify_token, body.credential)
        except ValueError:
            raise HTTPException(401, "invalid Google credential")
        await rt(request).repo.save_user(user.id, user.email, user.name)
        request.session["user"] = user.model_dump()
        return user

    @app.post("/auth/logout")
    async def logout(request: Request) -> dict:
        request.session.clear()
        return {}

    @app.get("/auth/me")
    async def me(user: CurrentUser) -> dict:
        return {**user.model_dump(), "auth": bool(client_id)}

    @app.get("/", include_in_schema=False)
    async def chat_page() -> FileResponse:
        return FileResponse(Path(__file__).parent / "static" / "index.html")

    @app.get("/projects")
    async def list_projects(request: Request, user: CurrentUser) -> list[dict]:
        """Each game with its status: planning, generating, failed, ready, or not generated yet."""
        r = rt(request)
        found = []
        for p in await r.repo.list_projects(user.id if client_id else None):
            brief, job = await r.repo.get_brief(p.id), await r.jobs.latest(p.id)
            if job and job.status in ("queued", "running"):
                status = "generating"
            elif brief is None or brief.status != "built":
                status = "planning"
            else:
                status = {"done": "ready", "failed": "failed"}.get(job.status, "") if job else "not generated"
            changed = job.finished_at or job.created_at if job else p.created_at
            found.append(p.model_dump(mode="json") | {"status": status, "changed_at": changed.isoformat()})
        return found

    @app.post("/projects")
    async def create_project(body: CreateProject, request: Request, user: CurrentUser) -> dict:
        repo = rt(request).repo
        project_id = await repo.create_project(body.name, user.id)
        if body.skip_planning:
            await repo.save_brief(project_id, CreativeBrief(status="built"))
        return {"project_id": project_id}

    @app.get("/projects/{project_id}/brief")
    async def get_brief(project_id: Project, request: Request) -> CreativeBrief:
        return await rt(request).repo.get_brief(project_id) or CreativeBrief()

    @app.get("/projects/{project_id}/world")
    async def get_world(project_id: Project, request: Request) -> dict:
        version, state = await rt(request).repo.get_state(project_id)
        return {"version": version, "world": state.model_dump(mode="json")}

    @app.get("/projects/{project_id}/history")
    async def history(project_id: Project, request: Request) -> list[WorldVersion]:
        return await rt(request).repo.history(project_id)

    @app.post("/projects/{project_id}/rollback")
    async def rollback(project_id: Project, body: RollbackRequest, request: Request) -> dict:
        try:
            version = await rt(request).repo.rollback(project_id, body.version)
        except VersionNotFound:
            raise HTTPException(404, f"version {body.version} not found")
        r = rt(request)
        await r.reindex_rules(project_id)
        # the game built from that version comes back with it, or no game when none was built by then
        world = await r.repo.get_version(project_id, version)
        older = await r.jobs.manifest_at(project_id, body.version)
        if world.zones and (older is not None or await r.jobs.last_manifest(project_id) is not None):
            assets = await match_assets(world, r.memory.search_props)
            restored = restore_manifest(world, project_id, version, assets, older)
            if restored.game and "tokens" in restored.game.last_build:  # a rollback calls no model
                last = {k: v for k, v in restored.game.last_build.items() if k != "tokens"}
                restored = restored.model_copy(update={"game": restored.game.model_copy(update={"last_build": last})})
            await r.jobs.publish(project_id, version, restored.model_dump(mode="json"))
        return {"version": version, "game": ((older or {}).get("game") or {}).get("version")}

    @app.post("/projects/{project_id}/chat")
    async def chat(project_id: Project, body: ChatRequest, request: Request) -> TurnResult:
        r = rt(request)
        with counting() as tokens:
            result = await r.runner.send(project_id, body.message, body.thread_id)
        result.tokens = tokens
        log.info("director turn on %s used %s", project_id, tokens)
        await live(project_id, result, r)
        title = " ".join(body.message.split())
        await r.repo.save_chat(project_id, result.thread_id, title[:60] + ("…" if len(title) > 60 else ""))
        return result

    @app.get("/projects/{project_id}/chats")
    async def list_chats(project_id: Project, request: Request) -> list[ChatInfo]:
        return await rt(request).repo.list_chats(project_id)

    @app.get("/projects/{project_id}/chat/{thread_id}")
    async def chat_history(project_id: Project, thread_id: str, request: Request) -> ChatHistory:
        return await rt(request).runner.history(project_id, thread_id)

    @app.get("/projects/{project_id}/build")
    async def build_progress(project_id: Project) -> list[dict[str, str]]:
        """How far the running world build has got, each step with its status; empty when none runs."""
        return progress.of(project_id)

    @app.post("/projects/{project_id}/chat/{thread_id}/resume")
    async def resume(project_id: Project, thread_id: str, body: ResumeRequest, request: Request) -> TurnResult:
        with counting() as tokens:
            result = await rt(request).runner.resume(project_id, thread_id, body.value)
        result.tokens = tokens
        await live(project_id, result, rt(request))
        log.info("director turn on %s used %s", project_id, tokens)
        return result

    @app.post("/projects/{project_id}/generate", status_code=202)
    async def generate(project_id: Project, request: Request) -> Job:
        """Queue the current world version for the worker; returns the already active job if any."""
        r = rt(request)
        version, world = await r.repo.get_state(project_id)
        if not world.zones:
            raise HTTPException(409, "build the world before generating the game")
        return (await r.jobs.create(project_id, version))[0]

    @app.get("/projects/{project_id}/game")
    async def game_status(project_id: Project, request: Request) -> dict:
        """The current game's modules and settings, and each change request with its kind and status."""
        r = rt(request)
        _, world = await r.repo.get_state(project_id)
        game = await r.jobs.current_game(project_id) or GameModule()
        built, failed = set(game.built), game.failed
        requests = [
            q.model_dump(mode="json")
            | {
                "status": "built" if q.key in built else "failed" if q.key in failed else "pending",
                "reason": failed.get(q.key),
            }
            for q in world.requests
        ]
        modules = [m.model_dump(mode="json", exclude={"code", "exposes"}) for m in game.modules]
        info = game.model_dump(mode="json", include={"version", "controls", "changes", "last_build", "problem"})
        return info | {"modules": modules, "requests": requests}

    @app.get("/projects/{project_id}/parts")
    async def list_parts(project_id: Project, request: Request) -> list[dict]:
        """The game's parts for the sidebar: what each is, its status, requests and changes from other chats."""
        r = rt(request)
        _, world = await r.repo.get_state(project_id)
        game = await r.jobs.current_game(project_id) or GameModule()
        builds = await r.jobs.game_history(project_id)
        generated = max(builds, key=lambda b: b.created_at).world_version if builds else None
        manifest = await r.jobs.last_manifest(project_id) or {}
        positions = {i["id"]: i["position"] for i in manifest.get("instances", []) if i.get("position")}
        history = await r.repo.history(project_id)
        return parts(world, game, history, generated, positions, await changes_of(r, project_id, history))

    @app.get("/projects/{project_id}/parts/{topic}/changes")
    async def part_changes_of(project_id: Project, topic: str, request: Request) -> list[dict]:
        """A part's changes from other chats, also once it's removed (its removal is the last one)."""
        r = rt(request)
        return (await changes_of(r, project_id, await r.repo.history(project_id))).get(topic, [])

    # versions are only ever appended, so each game's replayed worlds and changes stay valid as it grows
    worlds: dict[str, list[WorldState]] = {}
    changes: dict[str, tuple[int, dict]] = {}

    async def changes_of(r: Runtime, project_id: str, history: list[WorldVersion]) -> dict:
        if changes.get(project_id, (None,))[0] == len(history):
            return changes[project_id][1]
        done = worlds.get(project_id, [])[: len(history)]
        for v in history[len(done) :]:  # each saved world is read once, then kept
            done.append(await r.repo.get_version(project_id, v.version))
        worlds[project_id] = done
        found = await run_in_threadpool(part_changes, history, done)
        changes[project_id] = (len(history), found)
        return found

    @app.post("/projects/{project_id}/parts/remove")
    async def remove_part(project_id: Project, body: RemovePart, request: Request) -> dict:
        """Removes a part (an entity with what's placed near it) as a new world version."""
        r = rt(request)
        _, world = await r.repo.get_state(project_id)
        topic = topic_of(body.topic)
        if topic is None or topic.kind in ("game", "routine"):
            raise HTTPException(400, f"{body.topic} can't be removed")
        if topic.kind == "entity":
            gone, order = members(world, topic.id), [topic.id]
            for eid in order:
                order += [e.id for e in world.entities.values() if e.placement.near == eid and e.id in gone]
            ops = [
                {"op": "REMOVE_DIALOGUE", "dialogue_id": d.id} for d in world.dialogues.values() if d.entity_id in gone
            ]
            ops += [{"op": "REMOVE_ENTITY", "entity_id": eid} for eid in reversed(order)]
            name = world.entities[topic.id].name if topic.id in world.entities else topic.id
        else:
            ops = [{"op": f"REMOVE_{topic.kind.upper()}", f"{topic.kind}_id": topic.id}]
            name = topic.id
        patch = WorldPatch.model_validate({"summary": f"Removed {name}", "ops": ops, "source": "ui"})
        try:
            version = await r.repo.commit_patch(project_id, patch)
        except PatchError as e:
            raise HTTPException(409, "; ".join(e.errors))
        return {"version": version, "live": await shown_live(r, project_id)}

    @app.get("/projects/{project_id}/story")
    async def story(project_id: Project, request: Request) -> dict:
        """The main story's storyboard: chapters with their quests in story order, and quests in no chapter."""
        _, world = await rt(request).repo.get_state(project_id)
        return storyboard(world)

    @app.post("/projects/{project_id}/story/chapters")
    async def set_chapters(project_id: Project, body: SetChapters, request: Request) -> dict:
        """Saves the user's chapters (made, renamed, removed or with quests dragged in) as a new world version."""
        op = {"op": "SET_CHAPTERS", "chapters": [c.model_dump() for c in body.chapters]}
        patch = WorldPatch.model_validate({"summary": body.summary, "ops": [op], "source": "ui"})
        try:
            version = await rt(request).repo.commit_patch(project_id, patch)
        except PatchError as e:
            raise HTTPException(409, "; ".join(e.errors))
        return {"version": version}

    @app.get("/projects/{project_id}/games")
    async def game_history(project_id: Project, request: Request) -> list[GameVersion]:
        return await rt(request).jobs.game_history(project_id)

    @app.get("/projects/{project_id}/jobs/latest")
    async def latest_job(project_id: Project, request: Request) -> Job | None:
        return await rt(request).jobs.latest(project_id)

    @app.get("/projects/{project_id}/jobs/{job_id}/manifest")
    async def job_manifest(project_id: Project, job_id: str, request: Request) -> dict:
        """The world_manifest.json produced by a finished job."""
        manifest = await rt(request).jobs.manifest(project_id, job_id)
        if manifest is None:
            raise HTTPException(404, f"no manifest for job {job_id}")
        return manifest

    add_art_routes(app, Project, settings)

    @app.get("/props/search")
    async def search_props(q: str, request: Request, _: CurrentUser, k: int = 8) -> list[dict]:
        return [p.model_dump() for p in await rt(request).memory.search_props(q, k)]

    viewer = Path(__file__).parent / "static" / "play"
    if viewer.is_dir():  # the 3D viewer, built from apps/viewer with `npm run build`
        app.mount("/play", StaticFiles(directory=viewer, html=True), name="play")

    return app
