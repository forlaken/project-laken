"""The shared asset library: every finished look (concept and 3D model) that isn't from a user's own story, kept
across all games so a later game in a similar style can reuse it for free instead of paying to generate it again.

It has no seed and no size limit; it grows as looks are made. A match needs the same kind of object and a similar
art style (by meaning, so "soft watercolors" matches "hand-painted watercolor"), ranked by how close the look is.
"""

import uuid
from typing import Protocol

from langchain_core.embeddings import Embeddings
from pydantic import BaseModel
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncEngine

from .db import Tables
from .memory.semantic import _cosine

STYLE_MATCH = 0.85  # gemini-embedding-001: watercolor wordings score 0.86-0.92 together, other styles <= 0.82
LOOK_MATCH = 0.88  # the same thing reworded scores 0.94-0.97; a pine against an oak 0.84


def kind_of(entity_type: str) -> str:
    """Looks are shared between objects that get the same placeholder size (heroes and NPCs are both people)."""
    return "person" if entity_type in ("hero", "npc") else entity_type


class Asset(BaseModel):
    id: str
    kind: str
    style: str
    description: str
    cost: float | None = None  # what generating it cost, so what reusing it saves
    score: float = 0.0  # how close it is to what was asked for


class AssetLibrary(Protocol):
    async def add(
        self, kind: str, style: str, description: str, concept: tuple[bytes, str], model: bytes, cost: float | None
    ) -> str: ...

    async def search(self, kind: str, style: str, text: str, k: int = 12, least: float = 0.0) -> list[Asset]: ...

    async def concept(self, asset_id: str) -> tuple[bytes, str] | None: ...

    async def model(self, asset_id: str) -> bytes | None: ...
    async def asset(self, asset_id: str) -> Asset | None: ...


class _Embedded:
    def __init__(self, embeddings: Embeddings):
        self.embeddings = embeddings

    async def _vectors(self, kind: str, style: str, description: str) -> tuple[list[float], list[float]]:
        s, d = await self.embeddings.aembed_documents([style, f"{kind}: {description}"])
        return s, d


class InMemoryAssetLibrary(_Embedded):
    def __init__(self, embeddings: Embeddings):
        super().__init__(embeddings)
        self.rows: dict[str, tuple[Asset, list[float], list[float], tuple[bytes, str], bytes]] = {}

    async def add(self, kind, style, description, concept, model, cost) -> str:
        s, d = await self._vectors(kind, style, description)
        a = Asset(id=uuid.uuid4().hex, kind=kind, style=style, description=description, cost=cost)
        self.rows[a.id] = (a, s, d, concept, model)
        return a.id

    async def search(self, kind, style, text, k=12, least=0.0) -> list[Asset]:
        s, d = await self._vectors(kind, style, text)
        found = [
            a.model_copy(update={"score": _cosine(d, dv)})
            for a, sv, dv, _, _ in self.rows.values()
            if a.kind == kind and _cosine(s, sv) >= STYLE_MATCH
        ]
        return sorted((a for a in found if a.score >= least), key=lambda a: -a.score)[:k]

    async def concept(self, asset_id: str) -> tuple[bytes, str] | None:
        row = self.rows.get(asset_id)
        return row[3] if row else None

    async def model(self, asset_id: str) -> bytes | None:
        row = self.rows.get(asset_id)
        return row[4] if row else None

    async def asset(self, asset_id: str) -> Asset | None:
        row = self.rows.get(asset_id)
        return row[0] if row else None


class PgAssetLibrary(_Embedded):
    def __init__(self, engine: AsyncEngine, tables: Tables, embeddings: Embeddings):
        super().__init__(embeddings)
        self.engine, self.t = engine, tables.library_assets

    async def add(self, kind, style, description, concept, model, cost) -> str:
        s, d = await self._vectors(kind, style, description)
        aid = uuid.uuid4().hex
        values = {"id": aid, "kind": kind, "style": style, "description": description, "cost": cost}
        values |= {
            "style_embedding": s,
            "embedding": d,
            "concept": concept[0],
            "concept_mime": concept[1],
            "model": model,
        }
        async with self.engine.begin() as conn:
            await conn.execute(insert(self.t).values(**values))
        return aid

    async def search(self, kind, style, text, k=12, least=0.0) -> list[Asset]:
        s, d = await self._vectors(kind, style, text)
        t = self.t
        score = (1 - t.c.embedding.cosine_distance(d)).label("score")
        query = (
            select(t.c.id, t.c.kind, t.c.style, t.c.description, t.c.cost, score)
            .where(t.c.kind == kind, 1 - t.c.style_embedding.cosine_distance(s) >= STYLE_MATCH, score >= least)
            .order_by(t.c.embedding.cosine_distance(d))
            .limit(k)
        )
        async with self.engine.connect() as conn:
            return [Asset(**r._mapping) for r in await conn.execute(query)]

    async def asset(self, asset_id: str) -> Asset | None:
        t = self.t
        query = select(t.c.id, t.c.kind, t.c.style, t.c.description, t.c.cost).where(t.c.id == asset_id)
        async with self.engine.connect() as conn:
            row = (await conn.execute(query)).first()
        return Asset(**row._mapping) if row else None

    async def concept(self, asset_id: str) -> tuple[bytes, str] | None:
        query = select(self.t.c.concept, self.t.c.concept_mime).where(self.t.c.id == asset_id)
        async with self.engine.connect() as conn:
            row = (await conn.execute(query)).first()
        return (bytes(row[0]), row[1]) if row else None

    async def model(self, asset_id: str) -> bytes | None:
        query = select(self.t.c.model).where(self.t.c.id == asset_id)
        async with self.engine.connect() as conn:
            row = (await conn.execute(query)).first()
        return bytes(row[0]) if row else None
