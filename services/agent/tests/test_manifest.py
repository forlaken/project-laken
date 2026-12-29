import math

import pytest
from fakes import HashEmbedding

from laken_agent.jobs import InMemoryJobStore, run_job
from laken_agent.manifest import (
    EDGE_MARGIN,
    MIN_GAP,
    NEAR_RADIUS,
    ManifestError,
    compile_manifest,
    match_assets,
    place_entities,
)
from laken_agent.memory.semantic import InMemorySemanticMemory, load_seed_props
from laken_agent.world.schema import WorldState


def entity(id, type, name, **extra):
    return {"id": id, "zone_id": "village", "type": type, "name": name, **extra}


def village() -> WorldState:
    mushrooms = {f"mushroom_{i}": entity(f"mushroom_{i}", "prop", "Glowing mushroom") for i in range(10)}
    # Lamps sort before their anchor at the zone edge: they must stay inside and keep clear of it.
    lamps = {f"lamp_{i}": entity(f"lamp_{i}", "prop", "Lamp", placement={"near": "well"}) for i in range(8)}
    return WorldState.model_validate(
        {
            "zones": {"village": {"id": "village", "name": "Village", "biome": "village", "terrain": {"size": 64}}},
            "entities": {
                "hero": entity("hero", "hero", "Mira", placement={"position": [1, 0, 2]}),
                "baker": entity("baker", "npc", "Baker", placement={"near": "hero"}),
                "barrel": entity("barrel", "prop", "Barrel", asset_query="wooden barrel"),
                "well": entity("well", "landmark", "Obelisk", placement={"position": [25, 0, 25]}),
                **mushrooms,
                **lamps,
            },
            "quests": {
                "quest_bread": {"id": "quest_bread", "title": "Bread", "giver": "baker", "target_entity": "barrel"}
            },
        }
    )


async def search():
    memory = InMemorySemanticMemory(HashEmbedding(size=16))
    await memory.upsert_props(load_seed_props())
    return memory.search_props


def test_layout_is_stable_spaced_and_inside_the_zone():
    positions = place_entities(village())
    assert positions == place_entities(village())
    assert positions["hero"] == (1.0, 0.0, 2.0)
    assert NEAR_RADIUS - 0.01 <= math.dist(positions["baker"], positions["hero"]) <= NEAR_RADIUS + 8 * MIN_GAP
    points = list(positions.values())
    assert all(math.dist(a, b) >= MIN_GAP for i, a in enumerate(points) for b in points[i + 1 :])
    limit = 64 / 2 * EDGE_MARGIN
    assert all(abs(x) <= limit and abs(z) <= limit for x, _, z in points)


async def test_manifest_matches_props_and_uses_placeholders():
    world = village()
    assets = await match_assets(world, await search())
    assert assets == {"barrel": "barrel_wood"}  # characters and unmatched props get placeholders
    manifest = compile_manifest("proj_x", 3, world, assets)
    assert manifest.world_version == 3 and manifest.zones[0].spawn == (1.0, 0.0, 2.0)
    by_id = {i.id: i for i in manifest.instances}
    assert (by_id["barrel"].asset, by_id["barrel"].placeholder) == ("barrel_wood", "box")
    assert (by_id["baker"].asset, by_id["baker"].placeholder) == (None, "capsule")
    assert by_id["mushroom_0"].asset_query == "Glowing mushroom"


def test_inconsistent_or_empty_world_is_rejected():
    broken = WorldState.model_validate({"entities": {"rock": {**entity("rock", "prop", "Rock"), "zone_id": "nowhere"}}})
    with pytest.raises(ManifestError, match="unknown zone"):
        compile_manifest("proj_x", 1, broken, {})
    with pytest.raises(ManifestError, match="no zones"):
        compile_manifest("proj_x", 1, WorldState(), {})


async def test_job_store_allows_one_active_job_per_project():
    jobs = InMemoryJobStore()
    job, created = await jobs.create("proj_x", 1)
    assert created and await jobs.create("proj_x", 1) == (job, False)
    await run_job(job, village(), jobs, await search())
    assert (await jobs.latest("proj_x")).status == "done"
    assert (await jobs.manifest("proj_x", job.id))["world_version"] == 1
    assert await jobs.manifest("proj_other", job.id) is None
    failing, created = await jobs.create("proj_x", 2)
    assert created
    await run_job(failing, WorldState(), jobs, await search())
    assert (await jobs.latest("proj_x")).error == "the world has no zones yet"


async def test_restart_fails_interrupted_jobs():
    jobs = InMemoryJobStore()
    await jobs.create("proj_x", 1)
    await jobs.fail_interrupted()
    assert (await jobs.latest("proj_x")).status == "failed"
    assert (await jobs.create("proj_x", 1))[1]
