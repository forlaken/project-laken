from sqlalchemy import delete, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from ..db import Tables
from .apply import apply_patch
from .brief import CreativeBrief
from .repo import ChatInfo, ProjectInfo, ProjectNotFound, VersionNotFound, WorldVersion, new_project_id
from .schema import WorldPatch, WorldState


class PgWorldRepo:
    def __init__(self, engine: AsyncEngine, tables: Tables):
        self.engine = engine
        self.t = tables

    async def _lock_current(self, conn: AsyncConnection, project_id: str) -> int:
        p = self.t.projects
        row = (await conn.execute(select(p.c.current_version).where(p.c.id == project_id).with_for_update())).first()
        if row is None:
            raise ProjectNotFound(project_id)
        return row.current_version

    async def _snapshot(self, conn: AsyncConnection, project_id: str, version: int) -> WorldState:
        wv = self.t.world_versions
        snap = (
            await conn.execute(select(wv.c.snapshot).where(wv.c.project_id == project_id, wv.c.version == version))
        ).scalar_one_or_none()
        if snap is None:
            raise VersionNotFound(version)
        return WorldState.model_validate(snap)

    async def _write(
        self, conn: AsyncConnection, project_id: str, version: int, state: WorldState, summary: str, patch: dict | None
    ) -> int:
        b = self.t.project_briefs
        brief = (await conn.execute(select(b.c.data).where(b.c.project_id == project_id))).scalar_one_or_none()
        await conn.execute(
            insert(self.t.world_versions).values(
                project_id=project_id,
                version=version,
                summary=summary,
                patch=patch,
                snapshot=state.model_dump(mode="json"),
                brief=brief,
            )
        )
        for name, table in self.t.projections.items():
            await conn.execute(delete(table).where(table.c.project_id == project_id))
            rows = [
                {"project_id": project_id, "id": k, "data": v.model_dump(mode="json")}
                for k, v in getattr(state, name).items()
            ]
            if rows:
                await conn.execute(insert(table), rows)
        await conn.execute(
            update(self.t.projects).where(self.t.projects.c.id == project_id).values(current_version=version)
        )
        return version

    async def create_project(self, name: str, owner_id: str | None = None) -> str:
        project_id = new_project_id()
        async with self.engine.begin() as conn:
            await conn.execute(
                insert(self.t.projects).values(id=project_id, name=name, current_version=0, owner_id=owner_id)
            )
            await conn.execute(
                insert(self.t.world_versions).values(
                    project_id=project_id,
                    version=0,
                    summary=f"Created project {name}",
                    patch=None,
                    snapshot=WorldState().model_dump(mode="json"),
                )
            )
        return project_id

    async def get_owner(self, project_id: str) -> str | None:
        p = self.t.projects
        async with self.engine.connect() as conn:
            row = (await conn.execute(select(p.c.owner_id).where(p.c.id == project_id))).first()
        if row is None:
            raise ProjectNotFound(project_id)
        return row.owner_id

    async def list_projects(self, owner_id: str | None) -> list[ProjectInfo]:
        p, b = self.t.projects, self.t.project_briefs
        title = b.c.data["title"].astext.label("title")
        query = (
            select(p.c.id, p.c.name, p.c.created_at, title)
            .outerjoin(b, b.c.project_id == p.c.id)
            .order_by(p.c.created_at.desc())
        )
        if owner_id is not None:
            query = query.where(p.c.owner_id == owner_id)
        async with self.engine.connect() as conn:
            return [ProjectInfo(**r._mapping) for r in (await conn.execute(query)).all()]

    async def save_user(self, user_id: str, email: str | None, name: str | None) -> None:
        u = self.t.users
        stmt = pg_insert(u).values(id=user_id, email=email, name=name)
        upsert = stmt.on_conflict_do_update(index_elements=[u.c.id], set_={"email": email, "name": name})
        async with self.engine.begin() as conn:
            await conn.execute(upsert)

    async def get_state(self, project_id: str) -> tuple[int, WorldState]:
        async with self.engine.connect() as conn:
            p = self.t.projects
            version = (await conn.execute(select(p.c.current_version).where(p.c.id == project_id))).scalar_one_or_none()
            if version is None:
                raise ProjectNotFound(project_id)
            return version, await self._snapshot(conn, project_id, version)

    async def get_version(self, project_id: str, version: int) -> WorldState:
        async with self.engine.connect() as conn:
            return await self._snapshot(conn, project_id, version)

    async def commit_patch(self, project_id: str, patch: WorldPatch) -> int:
        async with self.engine.begin() as conn:
            current = await self._lock_current(conn, project_id)
            state = apply_patch(await self._snapshot(conn, project_id, current), patch)
            return await self._write(conn, project_id, current + 1, state, patch.summary, patch.model_dump(mode="json"))

    async def rollback(self, project_id: str, version: int) -> int:
        async with self.engine.begin() as conn:
            current = await self._lock_current(conn, project_id)
            state = await self._snapshot(conn, project_id, version)
            wv = self.t.world_versions
            brief = (
                await conn.execute(select(wv.c.brief).where(wv.c.project_id == project_id, wv.c.version == version))
            ).scalar_one_or_none()
            if brief is not None:
                await conn.execute(self._upsert_brief(project_id, brief))
            return await self._write(conn, project_id, current + 1, state, f"Rollback to v{version}", None)

    async def history(self, project_id: str) -> list[WorldVersion]:
        wv = self.t.world_versions
        async with self.engine.connect() as conn:
            rows = (
                await conn.execute(
                    select(wv.c.version, wv.c.summary, wv.c.patch, wv.c.created_at)
                    .where(wv.c.project_id == project_id)
                    .order_by(wv.c.version)
                )
            ).all()
        if not rows:
            raise ProjectNotFound(project_id)
        return [WorldVersion(**r._mapping) for r in rows]

    async def get_brief(self, project_id: str) -> CreativeBrief | None:
        await self.get_state(project_id)
        b = self.t.project_briefs
        async with self.engine.connect() as conn:
            data = (await conn.execute(select(b.c.data).where(b.c.project_id == project_id))).scalar_one_or_none()
        return CreativeBrief.model_validate(data) if data is not None else None

    def _upsert_brief(self, project_id: str, data: dict):
        b = self.t.project_briefs
        stmt = pg_insert(b).values(project_id=project_id, data=data)
        return stmt.on_conflict_do_update(index_elements=[b.c.project_id], set_={"data": stmt.excluded.data})

    async def save_brief(self, project_id: str, brief: CreativeBrief) -> None:
        data = brief.model_dump(mode="json")
        wv = self.t.world_versions
        async with self.engine.begin() as conn:
            current = await self._lock_current(conn, project_id)
            await conn.execute(self._upsert_brief(project_id, data))
            await conn.execute(
                update(wv).where(wv.c.project_id == project_id, wv.c.version == current).values(brief=data)
            )

    async def save_chat(self, project_id: str, thread_id: str, title: str) -> None:
        stmt = pg_insert(self.t.chats).values(project_id=project_id, thread_id=thread_id, title=title)
        async with self.engine.begin() as conn:
            await conn.execute(stmt.on_conflict_do_nothing())

    async def list_chats(self, project_id: str) -> list[ChatInfo]:
        c = self.t.chats
        query = select(c.c.thread_id, c.c.title, c.c.created_at).where(c.c.project_id == project_id)
        async with self.engine.connect() as conn:
            rows = (await conn.execute(query.order_by(c.c.created_at))).all()
        return [ChatInfo(**r._mapping) for r in rows]
