"""The Art phase: how each world object looks, kept apart from the world so art never changes gameplay.

The art style comes from the user's plan (the brief's art style and locked art_style rules); nothing has a look
until the user describes it or approves a director draft. Gemini draws concepts in that style, the user approves
one, and a 3D generator turns it into a model that the viewer scales to the object's placeholder, so size,
position and collision stay the world's.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field
from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncEngine

from .db import Tables
from .graph.structured import structured
from .world.brief import CreativeBrief
from .world.schema import Entity, WorldState

log = logging.getLogger(__name__)

# Placeholder sizes (metres) from apps/viewer/src/look.ts; a model is scaled to these.
SIZES: dict[str, tuple[float, float]] = {
    "hero": (1.8, 0.7),
    "npc": (1.8, 0.7),
    "creature": (1.2, 0.9),
    "landmark": (4, 3),
    "item": (0.5, 0.5),
    "prop": (1, 1),
}
CHARACTERS = {"hero", "npc", "creature"}


class StyleGuide(BaseModel):
    style: str = Field(description="The art style, in the user's words")
    palette: list[str] = Field(description="5-7 hex colours, e.g. #2f4858")
    shader: Literal["toon", "painterly", "flat", "realistic", "pixel"] = Field(description="How surfaces are lit")
    notes: str = Field(description="3-5 sentences: shape language, proportions, materials, lighting and detail level")
    approved: bool = False


class Message(BaseModel):
    role: Literal["user", "director", "system"]
    text: str
    images: list[str] = []
    library: list[str] = []  # shared library looks offered here


class Model3D(BaseModel):
    status: Literal["waiting_key", "running", "done", "failed"]
    provider: str | None = None
    file: str | None = None
    error: str | None = None
    cost: float | None = None  # USD the provider charged
    source: str | None = None  # the shared library look it came from


class Look(BaseModel):
    entity_id: str
    description: str = ""
    by: Literal["user", "director"] = "user"
    concepts: list[str] = []
    approved: str | None = None
    fit: str | None = None  # the entity type when the concept was approved; a change flags the look for review
    model: Model3D | None = None
    chat: list[Message] = []
    suggested: list[str] = []  # shared library looks matching the description, offered instead of drawing


class ArtState(BaseModel):
    guide: StyleGuide | None = None
    guide_chat: list[Message] = []
    looks: dict[str, Look] = {}
    batch: dict[str, int] | None = None  # a running batch of director drafts: total and done
    version: int = 0


class ArtVersion(BaseModel):
    version: int
    summary: str
    created_at: datetime


class ArtStore(Protocol):
    async def get(self, project_id: str) -> ArtState: ...
    async def save(self, project_id: str, state: ArtState, summary: str = "") -> int: ...
    async def versions(self, project_id: str) -> list[ArtVersion]: ...
    async def at(self, project_id: str, version: int) -> ArtState | None: ...
    async def put_file(self, project_id: str, data: bytes, mime: str) -> str: ...
    async def file(self, project_id: str, file_id: str) -> tuple[bytes, str] | None: ...


class InMemoryArtStore:
    def __init__(self) -> None:
        self.rows: dict[str, list[tuple[ArtVersion, str]]] = {}
        self.files: dict[tuple[str, str], tuple[bytes, str]] = {}

    async def get(self, project_id: str) -> ArtState:
        rows = self.rows.get(project_id)
        return ArtState.model_validate_json(rows[-1][1]) if rows else ArtState()

    async def save(self, project_id: str, state: ArtState, summary: str = "") -> int:
        rows = self.rows.setdefault(project_id, [])
        state.version = len(rows) + 1
        rows.append(
            (ArtVersion(version=state.version, summary=summary, created_at=datetime.now(UTC)), state.model_dump_json())
        )
        return state.version

    async def versions(self, project_id: str) -> list[ArtVersion]:
        return [v for v, _ in self.rows.get(project_id, []) if v.summary]

    async def at(self, project_id: str, version: int) -> ArtState | None:
        found = [s for v, s in self.rows.get(project_id, []) if v.version == version]
        return ArtState.model_validate_json(found[0]) if found else None

    async def put_file(self, project_id: str, data: bytes, mime: str) -> str:
        fid = uuid.uuid4().hex
        self.files[(project_id, fid)] = (data, mime)
        return fid

    async def file(self, project_id: str, file_id: str) -> tuple[bytes, str] | None:
        return self.files.get((project_id, file_id))


class PgArtStore:
    def __init__(self, engine: AsyncEngine, tables: Tables):
        self.engine, self.t = engine, tables

    async def get(self, project_id: str) -> ArtState:
        a = self.t.art_versions
        query = select(a.c.snapshot).where(a.c.project_id == project_id).order_by(a.c.version.desc()).limit(1)
        async with self.engine.connect() as conn:
            row = (await conn.execute(query)).first()
        return ArtState.model_validate(row[0]) if row else ArtState()

    async def save(self, project_id: str, state: ArtState, summary: str = "") -> int:
        a = self.t.art_versions
        async with self.engine.begin() as conn:
            last = (await conn.execute(select(func.max(a.c.version)).where(a.c.project_id == project_id))).scalar()
            state.version = (last or 0) + 1
            await conn.execute(
                insert(a).values(
                    project_id=project_id,
                    version=state.version,
                    summary=summary,
                    snapshot=state.model_dump(mode="json"),
                )
            )
        return state.version

    async def versions(self, project_id: str) -> list[ArtVersion]:
        a = self.t.art_versions
        query = (
            select(a.c.version, a.c.summary, a.c.created_at)
            .where(a.c.project_id == project_id, a.c.summary != "")
            .order_by(a.c.version)
        )
        async with self.engine.connect() as conn:
            return [ArtVersion(**r._mapping) for r in await conn.execute(query)]

    async def at(self, project_id: str, version: int) -> ArtState | None:
        a = self.t.art_versions
        query = select(a.c.snapshot).where(a.c.project_id == project_id, a.c.version == version)
        async with self.engine.connect() as conn:
            row = (await conn.execute(query)).first()
        return ArtState.model_validate(row[0]) if row else None

    async def put_file(self, project_id: str, data: bytes, mime: str) -> str:
        fid = uuid.uuid4().hex
        async with self.engine.begin() as conn:
            await conn.execute(insert(self.t.art_files).values(id=fid, project_id=project_id, mime=mime, data=data))
        return fid

    async def file(self, project_id: str, file_id: str) -> tuple[bytes, str] | None:
        f = self.t.art_files
        query = select(f.c.data, f.c.mime).where(f.c.project_id == project_id, f.c.id == file_id)
        async with self.engine.connect() as conn:
            row = (await conn.execute(query)).first()
        return (bytes(row[0]), row[1]) if row else None


class Drawer(Protocol):
    """Draws an image from a prompt and optional reference images; returns the image bytes and MIME type."""

    async def __call__(self, prompt: str, images: list[tuple[bytes, str]]) -> tuple[bytes, str]: ...


class ModelMaker(Protocol):
    """A 3D generator: an approved concept image in; a GLB (rigged and animated for characters) and its USD cost out."""

    name: str

    async def __call__(self, image: bytes, mime: str, character: bool, height: float) -> tuple[bytes, float]: ...


def gemini_drawer(api_key: str, model: str) -> Drawer:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    config = types.GenerateContentConfig(
        response_modalities=["IMAGE"], image_config=types.ImageConfig(aspect_ratio="1:1", image_size="1K")
    )

    async def draw(prompt: str, images: list[tuple[bytes, str]]) -> tuple[bytes, str]:
        parts: list[Any] = [types.Part.from_bytes(data=d, mime_type=m) for d, m in images]
        res = await client.aio.models.generate_content(model=model, contents=parts + [prompt], config=config)
        for cand in res.candidates or []:
            for part in (cand.content.parts if cand.content else None) or []:
                if part.inline_data and part.inline_data.data:
                    return part.inline_data.data, part.inline_data.mime_type or "image/png"
        raise RuntimeError("Gemini returned no image (it may have refused the prompt)")

    return draw


# --- what the director decides with text models ---


class ArtTurn(BaseModel):
    """How to handle a message in an object's Art chat."""

    look: str | None = Field(
        None,
        description="The object's full visual description after this message (the earlier one merged with the "
        "change), or null if the message doesn't change how it looks",
    )
    revise: bool = Field(
        False,
        description="True for a small change to the concept the user picked or the latest one (e.g. 'add a "
        "scarf'); false to draw fresh concepts",
    )
    build: str | None = Field(
        None,
        description="The part of the message that changes gameplay (size, position, behaviour, dialogue, "
        "stats), rewritten as a request for the Build chat; null if none",
    )
    reply: str = Field(description="One or two sentences back to the user")


class LookDraft(BaseModel):
    entity_id: str
    description: str = Field(description="2-3 sentences: silhouette, clothing or materials, colours, one detail")


class LookDrafts(BaseModel):
    looks: list[LookDraft]


def style_of(brief: CreativeBrief, world: WorldState) -> str | None:
    """The user's art style: the plan's plus any locked art-style rules. None when they never chose one."""
    found = ([brief.art_style] if brief.art_style else []) + [
        r.text for r in world.rules.values() if r.category == "art_style"
    ]
    return "; ".join(dict.fromkeys(found)) or None


def yours(brief: CreativeBrief, e: Entity) -> bool:
    """A story character from the user's plan, whose look the user describes instead of the director drafting it."""
    if e.type == "hero":
        return True
    if e.type not in CHARACTERS or not e.name:
        return False
    first = words(e.name)[:1]
    names = brief.key_characters + ([brief.player_character] if brief.player_character else [])
    return bool(first) and any(first[0] in words(n) for n in names)


def words(text: str) -> list[str]:
    spaced = "".join(c if c.isalnum() or c in "-'" else " " for c in text.lower())
    return [w for w in (w.strip("-'") for w in spaced.split()) if w]


def artable(world: WorldState) -> dict[str, Entity]:
    return {i: e for i, e in world.entities.items() if e.type in SIZES}


def status(look: Look | None, e: Entity) -> str:
    """empty, drafted (a description, no concept yet), concept, approved (no model yet), ok (has a model), review."""
    if look is None or (not look.description and not look.concepts):
        return "empty"
    if look.approved and look.fit and look.fit != e.type:
        return "review"
    if look.model and look.model.status == "done":
        return "ok"
    if look.approved:
        return "approved"
    return "concept" if look.concepts or look.suggested else "drafted"


def size_text(e: Entity) -> str:
    h, w = SIZES[e.type]
    return f"{h:g} m tall" if e.type in CHARACTERS else f"about {w:g} x {w:g} m and {h:g} m tall"


def concept_prompt(guide: StyleGuide, e: Entity, description: str, setting: str | None) -> str:
    if e.type in CHARACTERS:
        frame = (
            "Full-body character concept for a 3D game model: one character only, front view, neutral A-pose with "
            "arms slightly away from the body, the whole figure in frame, plain light grey background, no scenery"
        )
    elif e.type == "landmark":
        frame = (
            "Concept of one building or landmark for a 3D game model: exterior, three-quarter view from slightly "
            "above, the whole structure in frame, plain light grey background, no people, no surrounding scenery"
        )
    else:
        frame = (
            "Concept of one object for a 3D game model: three-quarter view, the whole object in frame, "
            "plain light grey background"
        )
    return (
        f"{frame}. No text, labels or borders.\n"
        f"Art style (follow exactly): {guide.style}. Rendering: {guide.shader}. Palette: {', '.join(guide.palette)}. "
        f"{guide.notes}\n" + (f"Setting: {setting}\n" if setting else "") + f"Subject: {e.name} ({e.type}, "
        f"{size_text(e)}). {description}"
    )


class Artist:
    """The Art phase's Gemini calls (style guide, chat turns, drafts, concept images) and an optional 3D maker."""

    def __init__(self, llm: Any, fast_llm: Any, draw: Drawer, maker: ModelMaker | None = None):
        self.llm, self.fast_llm, self.draw, self.maker = llm, fast_llm, draw, maker

    async def guide(self, style: str, brief: CreativeBrief, old: StyleGuide | None, feedback: str | None) -> StyleGuide:
        msg = (
            "You are the art director of a 3D game. Write its style guide from the user's chosen art style. Keep "
            "their style exactly; only make it concrete enough that every concept image and 3D model matches.\n"
            f"Art style: {style}\nGenre and tone: {brief.genre_tone or '-'}\nSetting: {brief.setting or '-'}\n"
            f"Mood: {brief.mood or '-'}\n"
            + (f"Current guide: {old.model_dump_json(exclude={'approved'})}\n" if old and feedback else "")
            + (f"User's feedback: {feedback}\n" if feedback else "")
        )
        g = await structured(self.llm, StyleGuide).ainvoke([("user", msg)])
        g.style, g.approved = style, False
        return g

    async def turn(self, e: Entity, look: Look | None, text: str) -> ArtTurn:
        msg = (
            "You are the art director in a game studio. The user is talking about how one object looks. Art only "
            "changes its look; size, position, behaviour and dialogue belong to the Build chat.\n"
            f"Object: {e.name} ({e.type}, {size_text(e)}). {e.description}\n"
            f"Current visual description: {(look.description if look else '') or '(none yet)'}\n"
            f"User: {text}"
        )
        return await structured(self.fast_llm, ArtTurn).ainvoke([("user", msg)])

    async def drafts(self, guide: StyleGuide, brief: CreativeBrief, todo: list[Entity]) -> dict[str, str]:
        lines = "\n".join(f"- {e.id}: {e.name} ({e.type}). {e.description}" for e in todo)
        msg = (
            "You are the art director of a 3D game. Draft how each of these world objects looks, in the game's art "
            "style, fitting the setting and each object's role. Don't give characters names or backstories; "
            "describe only what can be seen.\n"
            f"Art style: {guide.style}. {guide.notes}\nSetting: {brief.setting or '-'}\nObjects:\n{lines}"
        )
        out = await structured(self.llm, LookDrafts, loose=True).ainvoke([("user", msg)])
        ids = {e.id for e in todo}
        return {d.entity_id: d.description for d in out.looks if d.entity_id in ids}


async def draw_concepts(
    store: ArtStore,
    artist: Artist,
    project_id: str,
    prompt: str,
    count: int,
    base: tuple[bytes, str] | None = None,
) -> list[str]:
    """Draws `count` concepts from `prompt` (or one revision of `base`), stores them and returns their file ids."""

    async def one(i: int) -> str | None:
        try:
            extra = "" if base or i == 0 else f"\nVariation {i + 1}: a clearly different take."
            data, mime = await artist.draw(prompt + extra, [base] if base else [])
            return await store.put_file(project_id, data, mime)
        except Exception:
            log.warning("concept drawing failed", exc_info=True)
            return None

    return [f for f in await asyncio.gather(*(one(i) for i in range(count))) if f]
