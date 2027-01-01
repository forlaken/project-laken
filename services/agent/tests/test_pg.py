"""Integration tests against the docker-compose Postgres; skipped when it isn't running."""

import socket

import pytest
from fakes import HashEmbedding, ScriptedLLM

from laken_agent.config import Settings
from laken_agent.memory.semantic import load_seed_props
from laken_agent.runtime import build_pg_runtime
from laken_agent.world.apply import PatchError
from laken_agent.world.schema import Rule, WorldPatch


def _pg_up() -> bool:
    try:
        socket.create_connection(("localhost", 5432), timeout=0.5).close()
        return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not _pg_up(), reason="Postgres not running (docker compose up -d)")


TEST_DB = "postgresql://laken:laken@localhost:5432/laken_test"


@pytest.fixture(scope="session", autouse=True)
def test_database():
    import psycopg

    with psycopg.connect("postgresql://laken:laken@localhost:5432/laken", autocommit=True) as conn:
        conn.execute("DROP DATABASE IF EXISTS laken_test WITH (FORCE)")
        conn.execute("CREATE DATABASE laken_test")


@pytest.fixture
async def rt():
    runtime = await build_pg_runtime(
        Settings(database_url=TEST_DB), llm=ScriptedLLM(), embeddings=HashEmbedding(size=768)
    )
    yield runtime
    await runtime.aclose()


ZONE = {"op": "ADD_ZONE", "zone": {"id": "cove", "name": "Cove", "biome": "coast"}}


async def test_commit_rollback_history(rt):
    pid = await rt.repo.create_project("pg")
    assert await rt.repo.commit_patch(pid, WorldPatch.model_validate({"summary": "cove", "ops": [ZONE]})) == 1
    with pytest.raises(PatchError):
        await rt.repo.commit_patch(pid, WorldPatch.model_validate({"summary": "dup", "ops": [ZONE]}))
    assert await rt.repo.rollback(pid, 0) == 2
    version, world = await rt.repo.get_state(pid)
    assert version == 2 and world.zones == {}
    assert [v.summary for v in await rt.repo.history(pid)] == ["Created project pg", "cove", "Rollback to v0"]


async def test_rules_and_hybrid_prop_search(rt):
    pid = await rt.repo.create_project("pg")
    rules = [Rule(id=f"lore_{i}", category="lore", text=f"lore fact {i}") for i in range(10)]
    rules.append(Rule(id="style_cel", category="art_style", text="Cel-shaded"))
    await rt.memory.index_rules(pid, rules)
    found = await rt.memory.relevant_rules(pid, "lore fact 3", k=3)
    assert "style_cel" in {r.id for r in found}
    await rt.memory.index_rules(pid, rules[:1])
    assert [r.id for r in await rt.memory.relevant_rules(pid, "x")] == ["lore_0"]

    await rt.memory.upsert_props(load_seed_props())
    assert (await rt.memory.search_props("wooden barrel", k=3))[0].id == "barrel_wood"
    assert (await rt.memory.search_props("a brass lantern", k=3))[0].id == "lantern_iron"


async def test_brief_persists(rt):
    from laken_agent.world.brief import CreativeBrief

    pid = await rt.repo.create_project("pg")
    assert await rt.repo.get_brief(pid) is None
    await rt.repo.save_brief(pid, CreativeBrief(premise="a lost lighthouse", key_characters=["Keeper"]))
    await rt.repo.save_brief(pid, CreativeBrief(premise="a found lighthouse", status="review"))
    brief = await rt.repo.get_brief(pid)
    assert brief.premise == "a found lighthouse" and brief.status == "review" and brief.key_characters == []


async def test_projects_are_listed_by_their_plan_title(rt):
    from laken_agent.world.brief import CreativeBrief

    pid = await rt.repo.create_project("Untitled game")
    untitled = next(p for p in await rt.repo.list_projects(None) if p.id == pid)
    await rt.repo.save_brief(pid, CreativeBrief(title="Tahoe Shred"))
    titled = next(p for p in await rt.repo.list_projects(None) if p.id == pid)
    assert untitled.title is None and titled.title == "Tahoe Shred" and titled.name == "Untitled game"


async def test_rollback_restores_plan(rt):
    from laken_agent.world.brief import CreativeBrief

    pid = await rt.repo.create_project("pg")
    await rt.repo.save_brief(pid, CreativeBrief(premise="planning"))
    await rt.repo.commit_patch(pid, WorldPatch.model_validate({"summary": "cove", "ops": [ZONE]}))
    await rt.repo.save_brief(pid, CreativeBrief(premise="built", status="built"))
    await rt.repo.rollback(pid, 0)
    assert (await rt.repo.get_brief(pid)).premise == "planning"
    await rt.repo.rollback(pid, 1)
    assert (await rt.repo.get_brief(pid)).status == "built"


async def test_generation_jobs(rt):
    pid = await rt.repo.create_project("jobs")
    job, created = await rt.jobs.create(pid, 0)
    again, created_again = await rt.jobs.create(pid, 0)
    assert created and not created_again and again.id == job.id
    assert (await rt.jobs.claim()).id == job.id and await rt.jobs.claim() is None
    await rt.jobs.set_status(job.id, "done", manifest={"world_version": 0})
    assert (await rt.jobs.latest(pid)).status == "done"
    assert await rt.jobs.manifest(pid, job.id) == {"world_version": 0}
    assert await rt.jobs.manifest("proj_other", job.id) is None
    second, created = await rt.jobs.create(pid, 0)
    assert created
    await rt.jobs.claim()
    await rt.jobs.fail_interrupted()
    latest = await rt.jobs.latest(pid)
    assert (latest.id, latest.status) == (second.id, "failed")


async def test_library_keeps_assets_and_finds_them_by_kind_and_style(rt):
    lib = rt.library
    aid = await lib.add("person", "watercolor", "flour apron, round cheeks", (b"png", "image/png"), b"glb", 1.65)
    found = await lib.search("person", "watercolor", "flour apron, round cheeks")
    assert [(a.id, a.cost) for a in found] == [(aid, 1.65)] and found[0].score > 0.99
    assert await lib.search("landmark", "watercolor", "flour apron, round cheeks") == []
    assert await lib.concept(aid) == (b"png", "image/png") and await lib.model(aid) == b"glb"
    assert await lib.model("missing") is None
