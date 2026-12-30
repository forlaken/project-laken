"""Translation stage of a generation job: a model (Gemini 4 Neon by default) turns world data into viewer settings.

The compiler's fixed layout is the starting point. The model reads the descriptions and returns, for each unit, the
terrain features and positions that match them, plus the zone's colours and light. A unit is a zone, holding what no
area claims, or an area with everything placed near it. Each unit's settings are saved with a fingerprint of the world
data they came from, and the next job reuses them unchanged while it matches, so a world only changes where its data
did. A unit the model can't translate keeps the fixed layout and is noted in `translation_problems`.
"""

import hashlib
import json
import logging
from typing import Any

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field, ValidationError

from .graph import prompts
from .graph.structured import structured
from .manifest import XZ, Look, TerrainFeature, WorldManifest, spawn_point
from .world.schema import WorldState

MAX_ATTEMPTS = 2
EDGE = 0.98  # positions stay inside this fraction of the zone's half-size
SOURCE_FIELDS = {"id", "zone_id", "type", "name", "description", "asset_query", "placement"}
log = logging.getLogger(__name__)

Units = dict[str, tuple[str, list[str]]]  # unit id -> (zone id, ids of the entities the unit places)


class Placed(BaseModel):
    id: str
    x: float
    z: float
    rotation_y: float = Field(default=0, description="Facing, in degrees")


class UnitSettings(BaseModel):
    """Viewer settings for one unit."""

    id: str = Field(description="The unit's id")
    features: list[TerrainFeature] = Field(default=[], max_length=12)
    placements: list[Placed] = Field(default=[], description="A spot for every entity the unit places")
    look: Look | None = Field(default=None, description="The zone's colours and light; only for the zone unit")


class ZoneSettings(BaseModel):
    units: list[UnitSettings]


def units(world: WorldState) -> Units:
    """Every unit. An entity belongs to the area it is placed near, directly or through others, else to its zone."""

    def area_of(entity, seen: frozenset[str] = frozenset()) -> str | None:
        if entity.type == "area":
            return entity.id
        near = world.entities.get(entity.placement.near or "")
        if near is None or near.zone_id != entity.zone_id or near.id in seen:
            return None
        return area_of(near, seen | {entity.id})

    found: Units = {zone_id: (zone_id, []) for zone_id in world.zones}
    for entity in sorted(world.entities.values(), key=lambda e: e.id):
        found.setdefault(area_of(entity) or entity.zone_id, (entity.zone_id, []))[1].append(entity.id)
    return found


def fingerprint(world: WorldState, unit: str, zone_id: str, members: list[str]) -> str:
    """A short hash of the world data a unit is translated from."""
    zone = world.zones[zone_id]
    data = {
        "zone": zone.model_dump(mode="json") if unit == zone_id else zone.terrain.size,
        "style": [r.model_dump(mode="json") for r in world.rules.values() if unit == zone_id],
        "entities": [world.entities[i].model_dump(mode="json", include=SOURCE_FIELDS) for i in members],
    }
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


async def translate(manifest: WorldManifest, world: WorldState, previous: dict | None, llm: Any) -> WorldManifest:
    """`manifest` with each unit's settings reused from `previous` while its data is unchanged, else made by `llm`."""
    prev = WorldManifest.model_validate(previous) if previous else None
    found = units(world)
    sources = {unit: fingerprint(world, unit, zone_id, members) for unit, (zone_id, members) in found.items()}
    settings: dict[str, UnitSettings] = {}
    problems: list[str] = []
    for zone_id, zone in world.zones.items():
        mine = {unit: members for unit, (z, members) in found.items() if z == zone_id}
        kept = {
            unit: s
            for unit in mine
            if prev and prev.sources.get(unit) == sources[unit] and (s := _previous(prev, zone_id, unit, mine[unit]))
        }
        stale = [unit for unit in mine if unit not in kept]
        fresh: dict[str, UnitSettings] = {}
        if stale:
            try:
                fresh = await _ask(llm, manifest, world, zone_id, {u: mine[u] for u in stale}, kept)
            except Exception as e:  # the job still finishes, on the fixed layout
                log.warning("translating zone %s failed", zone_id, exc_info=True)
                problems.append(
                    f"{zone.name}: couldn't be translated ({e.__class__.__name__}), so it uses the fixed layout"
                )
            else:
                if missing := [_name(world, u) for u in stale if u not in fresh]:
                    problems.append(f"{', '.join(missing)}: not translated, so the fixed layout is used")
        settings |= kept | fresh
    return _apply(manifest, world, found, settings, {u: sources[u] for u in settings}, problems)


def _name(world: WorldState, unit: str) -> str:
    return world.zones[unit].name if unit in world.zones else world.entities[unit].name


def _previous(prev: WorldManifest, zone_id: str, unit: str, members: list[str]) -> UnitSettings | None:
    """A unit's settings as saved in the previous manifest, or None if they're incomplete."""
    zone = next((z for z in prev.zones if z.id == zone_id), None)
    placed = {i.id: i for i in prev.instances}
    if zone is None or any(m not in placed for m in members):
        return None
    return UnitSettings(
        id=unit,
        features=[f for f in zone.features if f.owner == unit],
        placements=[
            Placed(id=m, x=placed[m].position[0], z=placed[m].position[2], rotation_y=placed[m].rotation_y)
            for m in members
        ],
        look=zone.look if unit == zone_id else None,
    )


async def _ask(
    llm: Any, manifest: WorldManifest, world: WorldState, zone_id: str, stale: dict[str, list[str]], kept: dict
) -> dict[str, UnitSettings]:
    """The model's settings for the `stale` units of one zone, working around the `kept` ones."""
    zone = world.zones[zone_id]
    spot = {i.id: [i.position[0], i.position[2]] for i in manifest.instances}
    request = {
        "zone": {**zone.model_dump(mode="json"), "half_size": zone.terrain.size / 2},
        "rules": [r.model_dump(mode="json", include={"category", "text"}) for r in world.rules.values()],
        "translate": [
            {
                "id": unit,
                "kind": "zone" if unit == zone_id else "area",
                "entities": [
                    {**world.entities[i].model_dump(mode="json", include=SOURCE_FIELDS - {"zone_id"}), "spot": spot[i]}
                    for i in members
                ],
            }
            for unit, members in stale.items()
        ],
        "fixed": [s.model_dump(mode="json", exclude={"look"}) for s in kept.values()],
    }
    messages = [SystemMessage(prompts.VIEWER_SETTINGS), HumanMessage(json.dumps(request))]
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            answer: ZoneSettings = await structured(llm, ZoneSettings, loose=True).ainvoke(messages)
            return {u.id: u for u in answer.units if u.id in stale and _complete(world, u, zone_id, stale[u.id])}
        except (OutputParserException, ValidationError):
            if attempt == MAX_ATTEMPTS:
                raise
            log.warning("invalid settings for zone %s, retrying", zone_id, exc_info=True)
    return {}


def _complete(world: WorldState, s: UnitSettings, zone_id: str, members: list[str]) -> bool:
    """Whether `s` places every entity it should move, and gives a zone its look; else it isn't kept."""
    placed = {p.id for p in s.placements}
    return all(m in placed for m in _movable(world, members)) and (s.id != zone_id or s.look is not None)


def _movable(world: WorldState, members: list[str]) -> list[str]:
    """The `members` without a position written in the world data."""
    return [m for m in members if world.entities[m].placement.position is None]


def _apply(
    manifest: WorldManifest,
    world: WorldState,
    found: Units,
    settings: dict[str, UnitSettings],
    sources: dict[str, str],
    problems: list[str],
) -> WorldManifest:
    """`manifest` with the settings' features, looks and positions, kept inside each zone."""
    instances = {i.id: i for i in manifest.instances}
    features: dict[str, list[TerrainFeature]] = {z: [] for z in world.zones}
    looks: dict[str, Look] = {}
    for unit, s in settings.items():
        zone_id, members = found[unit]
        limit = EDGE * world.zones[zone_id].terrain.size / 2

        def inside(v: float, limit: float = limit) -> float:
            return round(min(max(v, -limit), limit), 2)

        features[zone_id] += [
            f.model_copy(update={"owner": unit, "points": [XZ(x=inside(p.x), z=inside(p.z)) for p in f.points]})
            for f in s.features
        ]
        if unit == zone_id and s.look:
            looks[zone_id] = s.look
        movable = _movable(world, members)
        for p in s.placements:
            if p.id in movable:
                position = (inside(p.x), 0.0, inside(p.z))
                instances[p.id] = instances[p.id].model_copy(update={"position": position, "rotation_y": p.rotation_y})
    positions = {i.id: i.position for i in instances.values()}
    zones = [
        z.model_copy(
            update={"features": features[z.id], "look": looks.get(z.id), "spawn": spawn_point(z.id, world, positions)}
        )
        for z in manifest.zones
    ]
    return manifest.model_copy(
        update={
            "zones": zones,
            "instances": [instances[i.id] for i in manifest.instances],
            "sources": sources,
            "translation_problems": problems,
        }
    )
