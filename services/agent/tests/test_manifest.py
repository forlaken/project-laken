import math

import pytest
from fakes import HashEmbedding

from laken_agent.jobs import InMemoryJobStore, run_job
from laken_agent.manifest import (
    AREA_RADIUS,
    LANDMARK_GAP,
    MIN_GAP,
    NEAR_RADIUS,
    ManifestError,
    compile_manifest,
    match_assets,
    place_entities,
)
from laken_agent.memory.semantic import InMemorySemanticMemory, load_seed_props
from laken_agent.world.schema import Entity, WorldState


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
    assert all(abs(x) <= 32 and abs(z) <= 32 for x, _, z in points)  # zone size is 64


def test_areas_spread_across_the_zone_and_gather_their_contents():
    names = ("cabin", "heavenly", "squaw")
    world = WorldState.model_validate(
        {
            "zones": {"tahoe": {"id": "tahoe", "name": "Tahoe", "biome": "snow", "terrain": {"size": 400}}},
            "entities": {
                **{a: {"id": a, "zone_id": "tahoe", "type": "area", "name": a} for a in names},
                **{
                    p: {"id": p, "zone_id": "tahoe", "type": "prop", "name": p, "placement": {"near": "heavenly"}}
                    for p in ("lodge", "lift")
                },
            },
        }
    )
    positions = place_entities(world)
    areas = [positions[a] for a in names]
    assert all(math.dist(a, b) > 200 for i, a in enumerate(areas) for b in areas[i + 1 :])  # ring radius 120 m
    for prop in ("lodge", "lift"):
        assert NEAR_RADIUS - 0.01 <= math.dist(positions[prop], positions["heavenly"]) <= AREA_RADIUS + 0.01
    manifest = compile_manifest("proj_x", 1, world, {})
    assert manifest.zones[0].spawn == positions["cabin"]  # no hero in the zone: start at its first area
    assert {i.placeholder for i in manifest.instances if i.type == "area"} == {"none"}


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


class OneWorld:
    """A repo whose only saved version is `world`."""

    def __init__(self, world: WorldState):
        self.world = world

    async def get_version(self, project_id: str, version: int) -> WorldState:
        return self.world


async def test_job_store_allows_one_active_job_per_project():
    jobs = InMemoryJobStore()
    job, created = await jobs.create("proj_x", 1)
    assert created and await jobs.create("proj_x", 1) == (job, False)
    assert (await jobs.claim()).status == "running" and await jobs.claim() is None
    await run_job(job, OneWorld(village()), jobs, await search())
    assert (await jobs.latest("proj_x")).status == "done"
    assert (await jobs.manifest("proj_x", job.id))["world_version"] == 1
    assert await jobs.manifest("proj_other", job.id) is None
    failing, created = await jobs.create("proj_x", 2)
    assert created
    await run_job(failing, OneWorld(WorldState()), jobs, await search())
    assert (await jobs.latest("proj_x")).error == "the world has no zones yet"


async def test_worker_restart_fails_running_jobs():
    jobs = InMemoryJobStore()
    await jobs.create("proj_x", 1)
    await jobs.fail_interrupted()
    assert (await jobs.latest("proj_x")).status == "queued"  # still waiting for the worker
    await jobs.claim()
    await jobs.fail_interrupted()
    assert (await jobs.latest("proj_x")).status == "failed"
    assert (await jobs.create("proj_x", 1))[1]


def test_mechanics_carry_into_the_manifest():
    lift = {"id": "ski_lift", "name": "riding the ski lift", "description": "E at the base station boards a chair"}
    old = {"id": "snowboarding", "name": "snowboarding", "kind": "board", "speed": 1.5}  # saved before catalogs went
    zone = {"id": "slope", "name": "Slope", "biome": "snow"}
    world = WorldState.model_validate({"zones": {"slope": zone}, "mechanics": {"ski_lift": lift, "snowboarding": old}})
    mechanics = [m.model_dump() for m in compile_manifest("proj_x", 1, world, {}).mechanics]
    assert mechanics == [
        {**lift, "spec": ""},
        {"id": "snowboarding", "name": "snowboarding", "description": "", "spec": ""},
    ]


def test_computed_positions_keep_clear_of_landmarks():
    world = village()
    for i in range(6):
        world.entities[f"house_{i}"] = Entity.model_validate(entity(f"house_{i}", "landmark", f"House {i}"))
        world.entities[f"crate_{i}"] = Entity.model_validate(entity(f"crate_{i}", "prop", f"Crate {i}"))
    positions = place_entities(world)
    houses = [p for k, p in positions.items() if k.startswith("house_")]
    others = [p for k, p in positions.items() if world.entities[k].type not in ("landmark", "area")]
    assert all(math.dist(h, o) >= LANDMARK_GAP for h in houses for o in others)
    assert all(math.dist(a, b) >= 2 * LANDMARK_GAP - 1 for i, a in enumerate(houses) for b in houses[i + 1 :])


def test_travel_points_carry_into_the_manifest():
    zones = {z: {"id": z, "name": z, "biome": "forest"} for z in ("town", "cave")}
    door = {"id": "door", "zone_id": "town", "type": "landmark", "name": "Cave mouth", "leads_to": "cave"}
    world = WorldState.model_validate({"zones": zones, "entities": {"door": door}})
    [instance] = compile_manifest("proj_x", 1, world, {}).instances
    assert instance.leads_to == "cave"
