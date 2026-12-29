"""Compile a saved world version into `world_manifest.json`, the file the 3D runtime loads.

Compilation is deterministic: the same world always yields the same manifest. The only
non-deterministic input is the prop-library match, which `match_assets` does up front.
"""

import asyncio
import hashlib
import math
import re
from collections.abc import Awaitable, Callable
from typing import Literal

from pydantic import BaseModel

from .memory.semantic import Prop
from .world.apply import validate_world
from .world.schema import DialogueGraph, Entity, EntityType, Quest, Rule, TerrainParams, WorldState

SCHEMA_VERSION = 1
MIN_GAP = 2.0  # metres kept between computed positions in a zone
NEAR_RADIUS = 3.0  # distance from the anchor for "near X" placements
EDGE_MARGIN = 0.8  # scattered entities stay inside this fraction of the zone's half-size
MAX_TRIES = 64
CHARACTER_TYPES = {"hero", "npc", "creature"}

Point = tuple[float, float, float]
PropSearch = Callable[[str, int], Awaitable[list[Prop]]]


class Instance(BaseModel):
    """One entity placed in its zone, with the model the runtime should load."""

    id: str
    zone_id: str
    type: EntityType
    name: str
    position: Point  # y is grounded on the terrain by the runtime
    rotation_y: float
    asset: str | None  # prop-library id; None means show `placeholder` until a model is generated
    placeholder: Literal["capsule", "box"]
    asset_query: str  # what a future 3D-generation stage should create
    dialogue_graph_id: str | None


class ZoneManifest(BaseModel):
    """A zone's terrain, sky and the point where the player starts."""

    id: str
    name: str
    biome: str
    description: str
    sky_preset: str
    terrain: TerrainParams
    spawn: Point


class WorldManifest(BaseModel):
    """Everything the runtime needs to load one immutable world version."""

    schema_version: int = SCHEMA_VERSION
    project_id: str
    world_version: int
    zones: list[ZoneManifest]
    instances: list[Instance]
    quests: list[Quest]
    dialogues: list[DialogueGraph]
    rules: list[Rule]


class ManifestError(Exception):
    """The world can't be compiled; `errors` lists every problem."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def _unit(key: str) -> float:
    """A stable pseudo-random number in [0, 1) derived from `key`."""
    return int(hashlib.sha256(key.encode()).hexdigest()[:12], 16) / 16**12


def _words(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z]{3,}", text.lower())}


def _query(entity: Entity) -> str:
    return entity.asset_query or entity.name


def place_entities(world: WorldState) -> dict[str, Point]:
    """Give every entity an exact position.

    Positions written in the world are kept as is. "Near X" entities are put on a ring around X,
    and the rest are scattered inside their zone. Computed positions stay inside the zone and keep
    MIN_GAP from everything else in it. Fixed positions go first, then the rest in id order, so the
    layout is stable.
    """
    placed: dict[str, Point] = {}
    resolving: set[str] = set()

    def free(zone_id: str, x: float, z: float) -> bool:
        return all(
            math.dist((x, z), (p[0], p[2])) >= MIN_GAP
            for eid, p in placed.items()
            if world.entities[eid].zone_id == zone_id
        )

    def anchor_of(entity: Entity) -> Point | None:
        near = world.entities.get(entity.placement.near or "")
        if near is None or near.zone_id != entity.zone_id or near.id in resolving:
            return None  # cross-zone or circular "near": scatter instead
        return place(near)

    def place(entity: Entity) -> Point:
        if entity.id in placed:
            return placed[entity.id]
        if entity.placement.position:
            placed[entity.id] = tuple(entity.placement.position)
            return placed[entity.id]
        resolving.add(entity.id)
        anchor = anchor_of(entity)
        half = world.zones[entity.zone_id].terrain.size / 2
        limit = half if anchor else half * EDGE_MARGIN  # spots near an anchor may use the whole zone
        for attempt in range(MAX_TRIES):
            key = f"{entity.id}:{attempt}"
            if anchor:
                angle, radius = 2 * math.pi * _unit(key), NEAR_RADIUS + MIN_GAP * (attempt // 8)
                x, z = anchor[0] + radius * math.cos(angle), anchor[2] + radius * math.sin(angle)
            else:
                x, z = (2 * _unit(key + ":x") - 1) * limit, (2 * _unit(key + ":z") - 1) * limit
            if abs(x) <= limit and abs(z) <= limit and free(entity.zone_id, x, z):
                break
        resolving.discard(entity.id)
        x, z = min(max(x, -limit), limit), min(max(z, -limit), limit)
        placed[entity.id] = (round(x, 2), 0.0, round(z, 2))
        return placed[entity.id]

    for entity in sorted(world.entities.values(), key=lambda e: (e.placement.position is None, e.id)):
        place(entity)
    return placed


async def match_assets(world: WorldState, search: PropSearch) -> dict[str, str]:
    """Map entity id to a prop-library id for non-characters whose best hit shares a word with the query.

    Characters always get a placeholder: the library holds props, not character models.
    """
    candidates = [e for e in world.entities.values() if e.type not in CHARACTER_TYPES]
    hits = await asyncio.gather(*(search(_query(e), 1) for e in candidates))
    return {
        e.id: top[0].id for e, top in zip(candidates, hits) if top and _words(_query(e)) & _words(top[0].search_text)
    }


def compile_manifest(project_id: str, version: int, world: WorldState, assets: dict[str, str]) -> WorldManifest:
    """Build the manifest for `world`, or raise ManifestError if the world is inconsistent or empty."""
    errors = validate_world(world) or ([] if world.zones else ["the world has no zones yet"])
    if errors:
        raise ManifestError(errors)
    positions = place_entities(world)
    hero = next((e for e in world.entities.values() if e.type == "hero"), None)
    zones = [
        ZoneManifest(
            **z.model_dump(include={"id", "name", "biome", "description", "sky_preset", "terrain"}),
            spawn=positions[hero.id] if hero and hero.zone_id == z.id else (0.0, 0.0, 0.0),
        )
        for z in world.zones.values()
    ]
    instances = [
        Instance(
            id=e.id,
            zone_id=e.zone_id,
            type=e.type,
            name=e.name,
            position=positions[e.id],
            rotation_y=e.placement.rotation_y,
            asset=assets.get(e.id),
            placeholder="capsule" if e.type in CHARACTER_TYPES else "box",
            asset_query=_query(e),
            dialogue_graph_id=e.dialogue_graph_id,
        )
        for e in sorted(world.entities.values(), key=lambda e: e.id)
    ]
    return WorldManifest(
        project_id=project_id,
        world_version=version,
        zones=zones,
        instances=instances,
        quests=list(world.quests.values()),
        dialogues=list(world.dialogues.values()),
        rules=list(world.rules.values()),
    )
