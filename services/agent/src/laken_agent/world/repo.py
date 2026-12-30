"""World Graph persistence: every version stores a full world snapshot and the plan, so any version can be restored."""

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


class ProjectInfo(BaseModel):
    id: str
    name: str
    created_at: datetime
    title: str | None = None  # the plan's working title, once the director has one


class ChatInfo(BaseModel):
    """A chat in a project; the thread id says which topic it's about (see topics.py)."""

    thread_id: str
    title: str  # the chat's first message, shortened
    created_at: datetime


class WorldVersion(BaseModel):
    version: int
    summary: str
    patch: dict | None
    created_at: datetime


def new_project_id() -> str:
    return f"proj_{uuid.uuid4().hex[:8]}"


class WorldRepo(Protocol):
    async def create_project(self, name: str, owner_id: str | None = None) -> str: ...
    async def get_owner(self, project_id: str) -> str | None: ...
    async def list_projects(self, owner_id: str | None) -> list[ProjectInfo]: ...  # None: every project
    async def save_user(self, user_id: str, email: str | None, name: str | None) -> None: ...
    async def get_state(self, project_id: str) -> tuple[int, WorldState]: ...
    async def get_version(self, project_id: str, version: int) -> WorldState: ...
    async def commit_patch(self, project_id: str, patch: WorldPatch) -> int: ...
    async def rollback(self, project_id: str, version: int) -> int: ...
    async def history(self, project_id: str) -> list[WorldVersion]: ...
    async def get_brief(self, project_id: str) -> CreativeBrief | None: ...
    async def save_brief(self, project_id: str, brief: CreativeBrief) -> None: ...
    async def save_chat(self, project_id: str, thread_id: str, title: str) -> None: ...  # keeps the first title
    async def list_chats(self, project_id: str) -> list[ChatInfo]: ...  # oldest first


class InMemoryWorldRepo:
    def __init__(self) -> None:
        self._projects: dict[str, list[tuple[WorldVersion, WorldState]]] = {}
        self._briefs: dict[str, CreativeBrief] = {}
        self._version_briefs: dict[tuple[str, int], CreativeBrief] = {}
        self._info: dict[str, tuple[ProjectInfo, str | None]] = {}
        self._users: dict[str, tuple[str | None, str | None]] = {}
        self._chats: dict[str, dict[str, ChatInfo]] = {}

    def _versions(self, project_id: str):
        if project_id not in self._projects:
            raise ProjectNotFound(project_id)
        return self._projects[project_id]

    def _append(self, project_id: str, state: WorldState, summary: str, patch: dict | None) -> int:
        versions = self._versions(project_id)
        version = len(versions)
        meta = WorldVersion(version=version, summary=summary, patch=patch, created_at=datetime.now(UTC))
        versions.append((meta, state))
        if project_id in self._briefs:
            self._version_briefs[project_id, version] = self._briefs[project_id]
        return version

    async def create_project(self, name: str, owner_id: str | None = None) -> str:
        project_id = new_project_id()
        self._projects[project_id] = []
        self._info[project_id] = (ProjectInfo(id=project_id, name=name, created_at=datetime.now(UTC)), owner_id)
        self._append(project_id, WorldState(), f"Created project {name}", None)
        return project_id

    async def get_owner(self, project_id: str) -> str | None:
        self._versions(project_id)
        return self._info[project_id][1]

    async def list_projects(self, owner_id: str | None) -> list[ProjectInfo]:
        mine = [
            info.model_copy(update={"title": getattr(self._briefs.get(info.id), "title", None)})
            for info, owner in self._info.values()
            if owner_id is None or owner == owner_id
        ]
        return sorted(mine, key=lambda p: p.created_at, reverse=True)

    async def save_user(self, user_id: str, email: str | None, name: str | None) -> None:
        self._users[user_id] = (email, name)

    async def get_state(self, project_id: str) -> tuple[int, WorldState]:
        meta, state = self._versions(project_id)[-1]
        return meta.version, state.model_copy(deep=True)

    async def get_version(self, project_id: str, version: int) -> WorldState:
        versions = self._versions(project_id)
        if not 0 <= version < len(versions):
            raise VersionNotFound(version)
        return versions[version][1].model_copy(deep=True)

    async def commit_patch(self, project_id: str, patch: WorldPatch) -> int:
        _, state = await self.get_state(project_id)
        new = apply_patch(state, patch)
        return self._append(project_id, new, patch.summary, patch.model_dump(mode="json"))

    async def rollback(self, project_id: str, version: int) -> int:
        versions = self._versions(project_id)
        if not 0 <= version < len(versions):
            raise VersionNotFound(version)
        if (project_id, version) in self._version_briefs:
            self._briefs[project_id] = self._version_briefs[project_id, version]
        return self._append(project_id, versions[version][1].model_copy(deep=True), f"Rollback to v{version}", None)

    async def history(self, project_id: str) -> list[WorldVersion]:
        return [meta for meta, _ in self._versions(project_id)]

    async def get_brief(self, project_id: str) -> CreativeBrief | None:
        self._versions(project_id)
        brief = self._briefs.get(project_id)
        return brief.model_copy(deep=True) if brief else None

    async def save_brief(self, project_id: str, brief: CreativeBrief) -> None:
        current = self._versions(project_id)[-1][0].version
        self._briefs[project_id] = self._version_briefs[project_id, current] = brief.model_copy(deep=True)

    async def save_chat(self, project_id: str, thread_id: str, title: str) -> None:
        chats = self._chats.setdefault(project_id, {})
        chats.setdefault(thread_id, ChatInfo(thread_id=thread_id, title=title, created_at=datetime.now(UTC)))

    async def list_chats(self, project_id: str) -> list[ChatInfo]:
        return list(self._chats.get(project_id, {}).values())
