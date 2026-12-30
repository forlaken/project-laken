"""Generation jobs: compile a saved world version into a manifest, translate it into viewer settings, then build
and tune its mechanics and check its quests.

The API queues jobs in the `generation_jobs` table and a separate `laken-agent worker` process runs them,
so the table is the queue. A project has at most one active (queued or running) job, so repeated clicks
don't start duplicates.
Finished jobs keep their manifest and are never changed again.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel
from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from .building import build_mechanics
from .db import Tables
from .game import build_game
from .manifest import PropSearch, compile_manifest, match_assets
from .quests import check_quests
from .translation import translate
from .tuning import tune_mechanics
from .world.repo import ProjectNotFound, WorldRepo

log = logging.getLogger(__name__)

JobStatus = Literal["queued", "running", "done", "failed"]
ACTIVE: tuple[JobStatus, ...] = ("queued", "running")


class Job(BaseModel):
    id: str
    project_id: str
    world_version: int
    status: JobStatus = "queued"
    error: str | None = None
    created_at: datetime
    finished_at: datetime | None = None


class JobStore(Protocol):
    async def create(self, project_id: str, world_version: int) -> tuple[Job, bool]:
        """Queue a job; if one is already active, return it instead. The bool is True when a job was created."""

    async def latest(self, project_id: str) -> Job | None: ...
    async def claim(self) -> Job | None:
        """Mark the oldest queued job running and return it; None when nothing is queued."""

    async def set_status(
        self, job_id: str, status: JobStatus, *, error: str | None = None, manifest: dict | None = None
    ) -> None: ...
    async def manifest(self, project_id: str, job_id: str) -> dict | None: ...
    async def last_manifest(self, project_id: str) -> dict | None:
        """The manifest of the project's newest finished job, if any."""

    async def fail_interrupted(self) -> None:
        """Mark running jobs as failed; call once when the worker starts, as they died with the previous one."""


def _new_job(project_id: str, world_version: int) -> Job:
    return Job(
        id=f"job_{uuid.uuid4().hex[:8]}",
        project_id=project_id,
        world_version=world_version,
        created_at=datetime.now(UTC),
    )


async def run_job(
    job: Job,
    repo: WorldRepo,
    jobs: JobStore,
    search: PropSearch,
    llm: Any = None,
    rules_llm: Any = None,
    game: bool = False,
) -> None:
    """Compile the world at `job.world_version`, translate it into viewer settings (with `rules_llm`), build (with
    `llm`) and tune its mechanics, check its quests, with `game` have `rules_llm` write the whole game (reviewed by
    `llm`), and record the result on the job. Never raises."""
    try:
        world = await repo.get_version(job.project_id, job.world_version)
        manifest = compile_manifest(job.project_id, job.world_version, world, await match_assets(world, search))
        previous = await jobs.last_manifest(job.project_id)
        if rules_llm is not None:
            manifest = await translate(manifest, world, previous, rules_llm)
        if builder := rules_llm or llm:
            manifest = await build_mechanics(manifest, previous, builder)
        manifest = await asyncio.to_thread(tune_mechanics, manifest)
        manifest = await asyncio.to_thread(check_quests, manifest)
        if game and rules_llm is not None and llm is not None:
            brief = await repo.get_brief(job.project_id)
            manifest = await build_game(manifest, previous, brief.render() if brief else "", rules_llm, llm)
    except Exception as e:
        log.warning("generation job %s failed", job.id, exc_info=True)
        await jobs.set_status(job.id, "failed", error=str(e))
    else:
        await jobs.set_status(job.id, "done", manifest=manifest.model_dump(mode="json"))


async def run_worker(
    repo: WorldRepo,
    jobs: JobStore,
    search: PropSearch,
    llm: Any = None,
    rules_llm: Any = None,
    poll_seconds: float = 1.0,
    game: bool = False,
) -> None:
    """Run queued jobs one at a time, forever. Run a single worker: starting one fails running jobs."""
    await jobs.fail_interrupted()
    while True:
        try:
            job = await jobs.claim()
        except Exception:  # e.g. Postgres restarting: keep the worker alive and retry
            log.warning("claiming a job failed", exc_info=True)
            job = None
        if job is None:
            await asyncio.sleep(poll_seconds)
            continue
        log.info("running job %s (%s v%d)", job.id, job.project_id, job.world_version)
        await run_job(job, repo, jobs, search, llm, rules_llm, game)


class InMemoryJobStore:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._manifests: dict[str, dict] = {}

    async def create(self, project_id: str, world_version: int) -> tuple[Job, bool]:
        active = await self.latest(project_id)
        if active and active.status in ACTIVE:
            return active, False
        job = _new_job(project_id, world_version)
        self._jobs[job.id] = job
        return job.model_copy(), True

    async def latest(self, project_id: str) -> Job | None:
        mine = [j for j in self._jobs.values() if j.project_id == project_id]
        return max(mine, key=lambda j: j.created_at).model_copy() if mine else None

    async def claim(self) -> Job | None:
        queued = [j for j in self._jobs.values() if j.status == "queued"]
        if not queued:
            return None
        job = min(queued, key=lambda j: j.created_at)
        await self.set_status(job.id, "running")
        return self._jobs[job.id].model_copy()

    async def set_status(
        self, job_id: str, status: JobStatus, *, error: str | None = None, manifest: dict | None = None
    ) -> None:
        finished = None if status in ACTIVE else datetime.now(UTC)
        self._jobs[job_id] = self._jobs[job_id].model_copy(
            update={"status": status, "error": error, "finished_at": finished}
        )
        if manifest is not None:
            self._manifests[job_id] = manifest

    async def manifest(self, project_id: str, job_id: str) -> dict | None:
        job = self._jobs.get(job_id)
        return self._manifests.get(job_id) if job and job.project_id == project_id else None

    async def last_manifest(self, project_id: str) -> dict | None:
        done = [j for j in self._jobs.values() if j.project_id == project_id and j.status == "done"]
        return self._manifests.get(max(done, key=lambda j: j.created_at).id) if done else None

    async def fail_interrupted(self) -> None:
        for job in [j for j in self._jobs.values() if j.status == "running"]:
            await self.set_status(job.id, "failed", error="interrupted by a worker restart")


class PgJobStore:
    def __init__(self, engine: AsyncEngine, tables: Tables):
        self.engine = engine
        self.t = tables

    @property
    def _job_columns(self):
        j = self.t.generation_jobs
        return [j.c[f] for f in Job.model_fields]

    async def create(self, project_id: str, world_version: int) -> tuple[Job, bool]:
        j, p = self.t.generation_jobs, self.t.projects
        async with self.engine.begin() as conn:
            # Lock the project row so two concurrent clicks can't both see "no active job".
            if (await conn.execute(select(p.c.id).where(p.c.id == project_id).with_for_update())).first() is None:
                raise ProjectNotFound(project_id)
            active = (
                await conn.execute(
                    select(*self._job_columns).where(j.c.project_id == project_id, j.c.status.in_(ACTIVE))
                )
            ).first()
            if active:
                return Job(**active._mapping), False
            job = _new_job(project_id, world_version)
            await conn.execute(insert(j).values(**job.model_dump()))
            return job, True

    async def latest(self, project_id: str) -> Job | None:
        j = self.t.generation_jobs
        query = select(*self._job_columns).where(j.c.project_id == project_id).order_by(j.c.created_at.desc()).limit(1)
        async with self.engine.connect() as conn:
            row = (await conn.execute(query)).first()
        return Job(**row._mapping) if row else None

    async def claim(self) -> Job | None:
        j = self.t.generation_jobs
        # SKIP LOCKED lets several workers poll at once without taking the same job.
        oldest = (
            select(j.c.id)
            .where(j.c.status == "queued")
            .order_by(j.c.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        claim = update(j).where(j.c.id == oldest).values(status="running").returning(*self._job_columns)
        async with self.engine.begin() as conn:
            row = (await conn.execute(claim)).first()
        return Job(**row._mapping) if row else None

    async def set_status(
        self, job_id: str, status: JobStatus, *, error: str | None = None, manifest: dict | None = None
    ) -> None:
        j = self.t.generation_jobs
        finished = None if status in ACTIVE else datetime.now(UTC)
        async with self.engine.begin() as conn:
            await conn.execute(
                update(j)
                .where(j.c.id == job_id)
                .values(status=status, error=error, manifest=manifest, finished_at=finished)
            )

    async def manifest(self, project_id: str, job_id: str) -> dict | None:
        j = self.t.generation_jobs
        async with self.engine.connect() as conn:
            return (
                await conn.execute(select(j.c.manifest).where(j.c.id == job_id, j.c.project_id == project_id))
            ).scalar_one_or_none()

    async def last_manifest(self, project_id: str) -> dict | None:
        j = self.t.generation_jobs
        query = (
            select(j.c.manifest)
            .where(j.c.project_id == project_id, j.c.status == "done")
            .order_by(j.c.created_at.desc())
            .limit(1)
        )
        async with self.engine.connect() as conn:
            return (await conn.execute(query)).scalar_one_or_none()

    async def fail_interrupted(self) -> None:
        j = self.t.generation_jobs
        async with self.engine.begin() as conn:
            await conn.execute(
                update(j)
                .where(j.c.status == "running")
                .values(status="failed", error="interrupted by a worker restart", finished_at=datetime.now(UTC))
            )
