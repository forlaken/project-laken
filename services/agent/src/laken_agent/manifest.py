"""Compile a saved world version into `world_manifest.json`, the file the 3D runtime loads.

Compilation is deterministic: the same world always yields the same manifest. The only
non-deterministic input is the prop-library match, which `match_assets` does up front.
"""

import asyncio
import hashlib
import math
import re
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field

from .memory.semantic import Prop
from .world.apply import validate_world
from .world.schema import DialogueGraph, Entity, EntityType, Mechanic, Quest, Rule, TerrainParams, WorldState

SCHEMA_VERSION = 1
MIN_GAP = 2.0  # metres kept between computed positions in a zone
NEAR_RADIUS = 3.0  # distance from the anchor for "near X" placements
EDGE_MARGIN = 0.8  # scattered entities stay inside this fraction of the zone's half-size
MAX_TRIES = 64
AREA_RING = 0.6  # areas sit on a ring at this fraction of the zone's half-size
AREA_RADIUS = 25.0  # metres around an area that its "near" entities spread over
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
    placeholder: Literal["capsule", "box", "none"]  # areas are invisible markers
    asset_query: str  # what a future 3D-generation stage should create
    dialogue_graph_id: str | None


def _hex(colour: str) -> str:
    """`colour` as #rrggbb in lower case. Models sometimes double or drop the '#', so any number is accepted."""
    colour = "#" + colour.strip().lstrip("#")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", colour):
        raise ValueError(f"{colour!r} is not a colour like #a1b2c3")
    return colour.lower()


Colour = Annotated[str, AfterValidator(_hex)]
FeatureKind = Literal["peak", "ridge", "valley", "plateau", "cliff", "lake", "river", "road"]


class XZ(BaseModel):
    """A spot on the ground in metres from the zone centre: +x is east, +z is south. The terrain sets the height."""

    x: float
    z: float


class TerrainFeature(BaseModel):
    """A landform added to a zone's base hills. apps/viewer/src/terrain.ts draws it."""

    kind: FeatureKind
    points: list[XZ] = Field(
        min_length=1, max_length=12, description="The centre of a peak, valley, plateau or lake; a line for the rest"
    )
    width: float = Field(gt=0, le=600, description="Radius, or for a line how far it reaches to each side, in metres")
    height: float = Field(
        ge=0, le=300, description="Metres raised (peak, ridge, cliff, plateau) or lowered (valley, lake, river)"
    )
    owner: str | None = None  # the zone or area whose settings these are, set by the translation stage


class Look(BaseModel):
    """How a zone is coloured and lit."""

    ground: Colour
    snow: Colour = "#f4f7fb"
    snow_line: float | None = Field(default=None, description="Ground higher than this many metres shows snow")
    water: Colour = "#3b7ea1"
    road: Colour = "#8b7355"
    sky: Colour
    sun: float = Field(default=1.2, ge=0.2, le=2.5, description="Sunlight strength")
    sun_azimuth: float = Field(default=135, ge=0, le=360, description="Compass degrees the sun shines from, 0 north")
    sun_elevation: float = Field(default=45, ge=5, le=90, description="Degrees above the horizon")
    fog: float = Field(default=0, ge=0, description="Metres at which fog hides everything; 0 for the zone's size")


class ZoneManifest(BaseModel):
    """A zone's terrain, sky and the point where the player starts.

    `features` and `look` come from the translation stage; without them the viewer draws base hills in biome colours.
    """

    id: str
    name: str
    biome: str
    description: str
    sky_preset: str
    terrain: TerrainParams
    spawn: Point
    features: list[TerrainFeature] = []
    look: Look | None = None


class Tested(BaseModel):
    """How the tuning stage's scripted rider did on the world's terrain, in metres per second."""

    avg_speed: float
    top_speed: float


Gear = Literal["none", "board", "skis", "sled", "wings"]


class Check(BaseModel):
    """A scripted test of one request: hold `keys` for `seconds`, starting at `start_speed`, and expect `expect`."""

    name: str = Field(description="What it shows, e.g. 'S brakes on the heel edge'")
    keys: list[Literal["forward", "back", "left", "right", "jump", "run"]]
    # Clamped rather than rejected: the model sees a schema without bounds (see graph/structured.py).
    seconds: Annotated[float, AfterValidator(lambda s: min(10.0, max(0.5, s)))] = 2.0
    start_speed: Annotated[float, AfterValidator(lambda s: min(40.0, max(0.0, s)))] = 0.0
    expect: Literal["faster", "slower", "turns", "rises"]


class Step(BaseModel):
    """Hold `keys` (browser key codes like KeyW, Space, ShiftLeft, ArrowLeft) for `seconds`, optionally clicking."""

    keys: list[str] = []
    seconds: Annotated[float, AfterValidator(lambda s: min(10.0, max(0.1, s)))] = 1.0
    click: bool = Field(default=False, description="Click the middle of the screen at the start of the step")


class Scenario(BaseModel):
    """A play test of a generated game: steps from the start, then what the screenshot and state should show."""

    name: str
    steps: list[Step]
    expect: str = Field(description="What the screen and the game's state() should show afterwards")


class GameModule(BaseModel):
    """A generated game (see game.py), carried into later manifests until a new request changes it."""

    contract: int = 1  # the runtime.ts contract the code was written for (1: it drew the whole world itself)
    code: str | None = None  # the module apps/viewer/src/runtime.ts runs; None until a first build passes
    controls: str = ""
    built: list[str] = []  # the requests the code includes
    scenarios: list[Scenario] = []  # play tests each edit must still pass
    failed: dict[str, str] = {}  # requests that couldn't be built, and why; the previous code stays
    review: str = ""  # the reviewer's note on the approved code
    problem: str | None = None  # why the last attempt failed


class ManifestMechanic(Mechanic):
    tested: Tested | None = None  # set by the tuning stage for catalog mechanics
    # Set by the building stage and carried into later manifests until a new request changes them:
    code: str | None = None  # a generated step(), see apps/viewer/src/sandbox.ts
    controls: str | None = None  # how to play the generated code
    gear: Gear = "none"  # what the rider visibly uses, drawn by apps/viewer/src/Player.tsx
    gear_colour: Colour = "#ef4444"
    built: list[str] = Field(default=[])  # the requests the code includes
    checks: list[Check] = Field(default=[])  # every built request's checks; each edit must still pass them
    failed: dict[str, str] = Field(default={})  # requests that couldn't be built, and why; the previous code stays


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
    mechanics: list[ManifestMechanic] = []
    quest_problems: list[str] = []  # set by the quest check: why a quest can't be played to the end
    sources: dict[str, str] = {}  # set by the translation stage: unit id -> fingerprint of the data it translated
    translation_problems: list[str] = []  # set by the translation stage: units left on the fixed layout, and why
    game: GameModule | None = None  # set by the game stage when generated games are on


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

    Positions written in the world are kept as is. Areas are spread evenly on a ring around the
    zone centre (one area sits at the centre). "Near X" entities go on a ring around X, or anywhere
    within AREA_RADIUS when X is an area, and the rest are scattered inside their zone. Computed positions stay inside the zone and keep
    MIN_GAP from everything else in it. Fixed positions go first, then the rest in id order, so the
    layout is stable.
    """
    placed: dict[str, Point] = {}
    resolving: set[str] = set()
    areas = {
        zone_id: sorted(
            e.id
            for e in world.entities.values()
            if e.zone_id == zone_id and e.type == "area" and not e.placement.position
        )
        for zone_id in world.zones
    }

    def area_spot(entity: Entity, half: float) -> Point:
        ring = areas[entity.zone_id]
        radius = 0.0 if len(ring) == 1 else half * AREA_RING
        angle = 2 * math.pi * (ring.index(entity.id) / len(ring) + _unit(entity.zone_id))
        return (round(radius * math.cos(angle), 2), 0.0, round(radius * math.sin(angle), 2))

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
        half = world.zones[entity.zone_id].terrain.size / 2
        if entity.type == "area":
            placed[entity.id] = area_spot(entity, half)
            return placed[entity.id]
        resolving.add(entity.id)
        anchor = anchor_of(entity)
        in_area = world.entities[entity.placement.near].type == "area" if anchor else False
        limit = half if anchor else half * EDGE_MARGIN  # spots near an anchor may use the whole zone
        for attempt in range(MAX_TRIES):
            key = f"{entity.id}:{attempt}"
            if anchor:
                angle = 2 * math.pi * _unit(key)
                if in_area:
                    radius = NEAR_RADIUS + (AREA_RADIUS - NEAR_RADIUS) * _unit(key + ":r")
                else:
                    radius = NEAR_RADIUS + MIN_GAP * (attempt // 8)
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

    Characters always get a placeholder: the library holds props, not character models. Areas have no model.
    """
    candidates = [e for e in world.entities.values() if e.type not in CHARACTER_TYPES and e.type != "area"]
    hits = await asyncio.gather(*(search(_query(e), 1) for e in candidates))
    return {
        e.id: top[0].id for e, top in zip(candidates, hits) if top and _words(_query(e)) & _words(top[0].search_text)
    }


def spawn_point(zone_id: str, world: WorldState, positions: dict[str, Point]) -> Point:
    """Where the player starts in a zone: at the hero, else at the zone's first area, else at the centre."""
    for kind in ("hero", "area"):
        ids = sorted(e.id for e in world.entities.values() if e.zone_id == zone_id and e.type == kind)
        if ids:
            return positions[ids[0]]
    return (0.0, 0.0, 0.0)


def compile_manifest(project_id: str, version: int, world: WorldState, assets: dict[str, str]) -> WorldManifest:
    """Build the manifest for `world`, or raise ManifestError if the world is inconsistent or empty."""
    errors = validate_world(world) or ([] if world.zones else ["the world has no zones yet"])
    if errors:
        raise ManifestError(errors)
    positions = place_entities(world)
    zones = [
        ZoneManifest(
            **z.model_dump(include={"id", "name", "biome", "description", "sky_preset", "terrain"}),
            spawn=spawn_point(z.id, world, positions),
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
            placeholder="capsule" if e.type in CHARACTER_TYPES else "none" if e.type == "area" else "box",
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
        mechanics=[ManifestMechanic(**m.model_dump()) for m in world.mechanics.values()],
    )
