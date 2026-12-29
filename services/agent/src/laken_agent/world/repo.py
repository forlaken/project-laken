"""World Graph persistence: every commit stores a full snapshot so any version can be restored."""

import uuid
from datetime import UTC, datetime
from typing import Protocol

from pydantic import BaseModel

from .apply import apply_patch
from .brief import CreativeBrief
from .schema import WorldPatch, WorldState


class ProjectNotFound(KeyError):
    pass


class VersionNotFound(KeyError):
    pass


class WorldVersion(BaseModel):
    version: int
    summary: str
    patch: dict | None
    created_at: datetime


def new_project_id() -> str:
    return f"proj_{uuid.uuid4().hex[:8]}"


class WorldRepo(Protocol):
    async def create_project(self, name: str) -> str: ...
    async def get_state(self, project_id: str) -> tuple[int, WorldState]: ...
    async def commit_patch(self, project_id: str, patch: WorldPatch) -> int: ...
    async def rollback(self, project_id: str, version: int) -> int: ...
    async def history(self, project_id: str) -> list[WorldVersion]: ...
    async def get_brief(self, project_id: str) -> CreativeBrief | None: ...
    async def save_brief(self, project_id: str, brief: CreativeBrief) -> None: ...


class InMemoryWorldRepo:
    def __init__(self) -> None:
        self._projects: dict[str, list[tuple[WorldVersion, WorldState]]] = {}
        self._briefs: dict[str, CreativeBrief] = {}

    def _versions(self, project_id: str):
        if project_id not in self._projects:
            raise ProjectNotFound(project_id)
        return self._projects[project_id]

    def _append(self, project_id: str, state: WorldState, summary: str, patch: dict | None) -> int:
        versions = self._versions(project_id)
        version = len(versions)
        meta = WorldVersion(version=version, summary=summary, patch=patch, created_at=datetime.now(UTC))
        versions.append((meta, state))
        return version

    async def create_project(self, name: str) -> str:
        project_id = new_project_id()
        self._projects[project_id] = []
        self._append(project_id, WorldState(), f"Created project {name}", None)
        return project_id

    async def get_state(self, project_id: str) -> tuple[int, WorldState]:
        meta, state = self._versions(project_id)[-1]
        return meta.version, state.model_copy(deep=True)

    async def commit_patch(self, project_id: str, patch: WorldPatch) -> int:
        _, state = await self.get_state(project_id)
        new = apply_patch(state, patch)
        return self._append(project_id, new, patch.summary, patch.model_dump(mode="json"))

    async def rollback(self, project_id: str, version: int) -> int:
        versions = self._versions(project_id)
        if not 0 <= version < len(versions):
            raise VersionNotFound(version)
        return self._append(project_id, versions[version][1].model_copy(deep=True), f"Rollback to v{version}", None)

    async def history(self, project_id: str) -> list[WorldVersion]:
        return [meta for meta, _ in self._versions(project_id)]

    async def get_brief(self, project_id: str) -> CreativeBrief | None:
        self._versions(project_id)
        brief = self._briefs.get(project_id)
        return brief.model_copy(deep=True) if brief else None

    async def save_brief(self, project_id: str, brief: CreativeBrief) -> None:
        self._versions(project_id)
        self._briefs[project_id] = brief.model_copy(deep=True)
