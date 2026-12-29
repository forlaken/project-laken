"""Semantic memory: locked creative rules per project and a shared library of reusable props."""

import json
import math
from importlib import resources
from typing import Protocol

from langchain_core.embeddings import Embeddings
from pydantic import BaseModel
from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from ..db import Tables
from ..world.schema import Rule


class Prop(BaseModel):
    id: str
    name: str
    description: str
    tags: list[str] = []
    asset_url: str | None = None
    triangle_count: int | None = None

    @property
    def search_text(self) -> str:
        return " ".join([self.name, self.description, *self.tags])


def load_seed_props() -> list[Prop]:
    raw = resources.files("laken_agent.seeds").joinpath("props.json").read_text(encoding="utf-8")
    return [Prop.model_validate(p) for p in json.loads(raw)]


class SemanticMemory(Protocol):
    async def index_rules(self, project_id: str, rules: list[Rule]) -> None: ...
    async def relevant_rules(self, project_id: str, query: str, k: int = 8) -> list[Rule]: ...
    async def upsert_props(self, props: list[Prop]) -> None: ...
    async def search_props(self, query: str, k: int = 8) -> list[Prop]: ...


def _always_included(rules: list[Rule]) -> list[Rule]:
    return [r for r in rules if r.category == "art_style"]


def _merge(first: list[Rule], second: list[Rule]) -> list[Rule]:
    seen: dict[str, Rule] = {r.id: r for r in first}
    for r in second:
        seen.setdefault(r.id, r)
    return list(seen.values())


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


class InMemorySemanticMemory:
    def __init__(self, embeddings: Embeddings):
        self.embeddings = embeddings
        self._rules: dict[str, dict[str, tuple[Rule, list[float]]]] = {}
        self._props: dict[str, tuple[Prop, list[float]]] = {}

    async def index_rules(self, project_id: str, rules: list[Rule]) -> None:
        existing = self._rules.get(project_id, {})
        stale = [r for r in rules if r.id not in existing or existing[r.id][0].text != r.text]
        vectors = await self.embeddings.aembed_documents([r.text for r in stale]) if stale else []
        fresh = {r.id: (r, v) for r, v in zip(stale, vectors)}
        self._rules[project_id] = {r.id: fresh.get(r.id) or existing[r.id] for r in rules}

    async def relevant_rules(self, project_id: str, query: str, k: int = 8) -> list[Rule]:
        entries = list(self._rules.get(project_id, {}).values())
        rules = [r for r, _ in entries]
        if len(rules) <= k:
            return rules
        q = await self.embeddings.aembed_query(query)
        ranked = sorted(entries, key=lambda e: -_cosine(q, e[1]))[:k]
        return _merge(_always_included(rules), [r for r, _ in ranked])

    async def upsert_props(self, props: list[Prop]) -> None:
        vectors = await self.embeddings.aembed_documents([p.search_text for p in props])
        self._props.update({p.id: (p, v) for p, v in zip(props, vectors)})

    async def search_props(self, query: str, k: int = 8) -> list[Prop]:
        if not self._props:
            return []
        q = await self.embeddings.aembed_query(query)
        words = set(query.lower().split())

        def score(entry: tuple[Prop, list[float]]) -> float:
            prop, vec = entry
            keyword = len(words & set(prop.search_text.lower().split())) / (len(words) or 1)
            return _cosine(q, vec) + keyword

        return [p for p, _ in sorted(self._props.values(), key=score, reverse=True)[:k]]


def _vec_literal(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"


HYBRID_PROP_SEARCH = text("""
WITH vec AS (
    SELECT id, row_number() OVER (ORDER BY embedding <=> CAST(:qvec AS vector)) AS r
    FROM props ORDER BY embedding <=> CAST(:qvec AS vector) LIMIT :pool
), kw AS (
    SELECT id, row_number() OVER (ORDER BY ts_rank_cd(tsv, query.q) DESC) AS r
    FROM props, (
        -- OR the query's lexemes: a prop matching any word should rank, not only props matching all of them.
        SELECT string_agg(quote_literal(l), ' | ')::tsquery AS q
        FROM unnest(tsvector_to_array(to_tsvector('english', :qtext))) l
    ) query
    WHERE tsv @@ query.q LIMIT :pool
)
SELECT p.id, p.name, p.description, p.tags, p.asset_url, p.triangle_count,
       COALESCE(1.0 / (60 + vec.r), 0) + COALESCE(1.0 / (60 + kw.r), 0) AS score
FROM props p
LEFT JOIN vec ON vec.id = p.id
LEFT JOIN kw ON kw.id = p.id
WHERE vec.id IS NOT NULL OR kw.id IS NOT NULL
ORDER BY score DESC
LIMIT :k
""")


class PgSemanticMemory:
    """Rules: vector search; props: reciprocal-rank fusion of full-text and vector search."""

    def __init__(self, engine: AsyncEngine, tables: Tables, embeddings: Embeddings):
        self.engine = engine
        self.t = tables
        self.embeddings = embeddings

    async def index_rules(self, project_id: str, rules: list[Rule]) -> None:
        re = self.t.rule_embeddings
        async with self.engine.begin() as conn:
            existing = {
                r.rule_id: r.text
                for r in (
                    await conn.execute(select(re.c.rule_id, re.c.text).where(re.c.project_id == project_id))
                ).all()
            }
            keep = {r.id for r in rules}
            removed = [rid for rid in existing if rid not in keep]
            if removed:
                await conn.execute(delete(re).where(re.c.project_id == project_id, re.c.rule_id.in_(removed)))
            stale = [r for r in rules if existing.get(r.id) != r.text]
            if not stale:
                return
            vectors = await self.embeddings.aembed_documents([r.text for r in stale])
            stmt = pg_insert(re).values(
                [
                    {"project_id": project_id, "rule_id": r.id, "category": r.category, "text": r.text, "embedding": v}
                    for r, v in zip(stale, vectors)
                ]
            )
            await conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=[re.c.project_id, re.c.rule_id],
                    set_={
                        "category": stmt.excluded.category,
                        "text": stmt.excluded.text,
                        "embedding": stmt.excluded.embedding,
                    },
                )
            )

    async def relevant_rules(self, project_id: str, query: str, k: int = 8) -> list[Rule]:
        re = self.t.rule_embeddings
        async with self.engine.connect() as conn:
            rows = (
                await conn.execute(select(re.c.rule_id, re.c.category, re.c.text).where(re.c.project_id == project_id))
            ).all()
            rules = [Rule(id=r.rule_id, category=r.category, text=r.text) for r in rows]
            if len(rules) <= k:
                return rules
            q = await self.embeddings.aembed_query(query)
            ranked = (
                await conn.execute(
                    select(re.c.rule_id, re.c.category, re.c.text)
                    .where(re.c.project_id == project_id)
                    .order_by(re.c.embedding.cosine_distance(q))
                    .limit(k)
                )
            ).all()
        return _merge(_always_included(rules), [Rule(id=r.rule_id, category=r.category, text=r.text) for r in ranked])

    async def upsert_props(self, props: list[Prop]) -> None:
        vectors = await self.embeddings.aembed_documents([p.search_text for p in props])
        stmt = pg_insert(self.t.props).values(
            [{**p.model_dump(), "search_text": p.search_text, "embedding": v} for p, v in zip(props, vectors)]
        )
        cols = ("name", "description", "tags", "asset_url", "triangle_count", "search_text", "embedding")
        async with self.engine.begin() as conn:
            await conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=[self.t.props.c.id],
                    set_={c: stmt.excluded[c] for c in cols},
                )
            )

    async def search_props(self, query: str, k: int = 8) -> list[Prop]:
        q = await self.embeddings.aembed_query(query)
        async with self.engine.connect() as conn:
            rows = (
                await conn.execute(
                    HYBRID_PROP_SEARCH,
                    {
                        "qvec": _vec_literal(q),
                        "qtext": query,
                        "pool": max(20, k * 3),
                        "k": k,
                    },
                )
            ).all()
        return [
            Prop(
                id=r.id,
                name=r.name,
                description=r.description,
                tags=list(r.tags),
                asset_url=r.asset_url,
                triangle_count=r.triangle_count,
            )
            for r in rows
        ]
