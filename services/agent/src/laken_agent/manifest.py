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

from pydantic import AfterValidator, BaseModel, Field, model_validator

from .memory.semantic import Prop
from .world.apply import validate_world
from .world.schema import (
    Behavior,
    DialogueGraph,
    Economy,
    Entity,
    EntityType,
    Good,
    Mechanic,
    Quest,
    Request,
    Rule,
    Shop,
    TerrainParams,
    WorldState,
)

SCHEMA_VERSION = 1
MIN_GAP = 2.0  # metres kept between computed positions in a zone
# a landmark's placeholder is 3 m square (apps/viewer/src/look.ts) and solid: keep others clear of its corners
LANDMARK_GAP = 3.0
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
    behavior: Behavior | None = None  # run by the viewer's NPC system (apps/viewer/src/npcs.ts)
    leads_to: str | None = None  # a travel point: E there takes the player to this zone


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
    module: str = Field(default="", description="The module it tests")


class Param(BaseModel):
    """One of a module's adjustable numbers: a tune request changes only these, with no code written."""

    name: str = Field(description="snake_case, as the code reads it: params.lift_speed")
    value: float
    min: float
    max: float
    unit: str = ""
    description: str = Field(default="", description="What it changes in play, e.g. 'how fast the chairs move'")

    @model_validator(mode="after")
    def _in_range(self) -> "Param":
        self.min, self.max = sorted((self.min, self.max))
        self.value = min(self.max, max(self.min, self.value))
        return self


class Module(BaseModel):
    """One part of a generated game: "core" (player, on-foot movement, camera), one per mechanic, or "dialogue"."""

    name: str
    summary: str = Field(default="", description="What it does and what it shares with other modules")
    code: str
    params: list[Param] = []
    exposes: dict[str, str] | None = (
        None  # what it puts on `game`, by key, as the play test saw it (runtime.ts `shape`)
    )


class GameModule(BaseModel):
    """A generated game (see game.py), carried into later manifests and changed module by module."""

    contract: int = 1  # the runtime.ts contract the code was written for; older games are rebuilt
    version: int = 0  # goes up each time an approved change ships
    modules: list[Module] = []  # empty until a first build passes
    controls: str = ""
    built: list[str] = []  # what the modules include: the first build, each mechanic, each request's key
    scenarios: list[Scenario] = []  # play tests later changes must still pass
    failed: dict[str, str] = {}  # requests that couldn't be built, and why; the previous modules stay
    changes: list[str] = []  # what this version changed
    review: str = ""  # the reviewer's note on the approved code
    problem: str | None = None  # why the last attempt failed
    last_build: dict = {}  # how the last Generate built it: kind, seconds, characters of code written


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
    mechanics: list[Mechanic] = []
    goods: list[Good] = []
    shops: list[Shop] = []
    economy: Economy | None = None
    requests: list[Request] = []
    quest_problems: list[str] = []  # set by the quest check: why a quest can't be played to the end
    sources: dict[str, str] = {}  # set by the translation stage: unit id -> fingerprint of the data it translated
    translation_problems: list[str] = []  # set by the translation stage: units left on the fixed layout, and why
    game: GameModule | None = None  # set by the game stage when generated games are on
    live: bool = False  # published right after a world edit, with the last Generate's game and settings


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
    MIN_GAP from everything else in it (LANDMARK_GAP from a landmark, which is solid). Fixed positions go first, then the rest in id order, so the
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

    def gap(a: Entity, b: Entity) -> float:
        landmarks = (a.type == "landmark") + (b.type == "landmark")
        return (
            MIN_GAP
            if a.type == "area" or b.type == "area"
            else (MIN_GAP, LANDMARK_GAP, 2 * LANDMARK_GAP - 1)[landmarks]
        )

    def free(entity: Entity, x: float, z: float) -> bool:
        return all(
            math.dist((x, z), (p[0], p[2])) >= gap(entity, world.entities[eid])
            for eid, p in placed.items()
            if world.entities[eid].zone_id == entity.zone_id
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
            if abs(x) <= limit and abs(z) <= limit and free(entity, x, z):
                break
        resolving.discard(entity.id)
        x, z = min(max(x, -limit), limit), min(max(z, -limit), limit)
        placed[entity.id] = (round(x, 2), 0.0, round(z, 2))
        return placed[entity.id]

    for entity in sorted(world.entities.values(), key=lambda e: (e.placement.position is None, e.id)):
        place(entity)
    return placed


def restore_manifest(
    world: WorldState,
    project_id: str,
    version: int,
    assets: dict[str, str],
    older: dict | None,
    moved: set[str] = frozenset(),
):
    """The manifest for a rolled-back world without running Generate: `world` compiled, with the viewer settings
    and game of `older` (the newest finished manifest at or before that version), if any. Units whose data
    changed since `older` are translated again on the next Generate, as their sources won't match. Entities in
    `moved` take their newly compiled spot instead of their old one."""
    manifest = compile_manifest(project_id, version, world, assets)
    if older is None:
        return manifest
    prev = WorldManifest.model_validate(older)
    zones = {z.id: z for z in prev.zones}
    placed = {i.id: i for i in prev.instances}
    compiled = {i.id: i for i in manifest.instances}
    kept = lambda eid: eid in placed and eid in compiled and compiled[eid].zone_id == placed[eid].zone_id and eid not in moved

    def follow(i: Instance) -> Instance:
        """A moved entity, shifted as far as the nearest thing it stands near that kept its old spot."""
        e = world.entities.get(i.id)
        if e is None or e.placement.position:  # exact coordinates stay exact
            return i
        near, seen = e.placement.near, set()
        while near in world.entities and not kept(near) and not world.entities[near].placement.position and near not in seen:
            seen.add(near)
            near = world.entities[near].placement.near
        if not kept(near):
            return i
        (ax, _, az), (cx, _, cz) = placed[near].position, compiled[near].position
        x, y, z = i.position
        return i.model_copy(update={"position": (x + ax - cx, y, z + az - cz)})

    return manifest.model_copy(
        update={
            "zones": [
                z.model_copy(
                    update={"features": zones[z.id].features, "look": zones[z.id].look, "spawn": zones[z.id].spawn}
                )
                if z.id in zones
                else z
                for z in manifest.zones
            ],
            "instances": [
                i.model_copy(update={"position": placed[i.id].position, "rotation_y": placed[i.id].rotation_y})
                if kept(i.id)
                else follow(i)
                for i in manifest.instances
            ],
            "sources": prev.sources,
            "game": prev.game,
        }
    )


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
            behavior=e.behavior,
            leads_to=e.leads_to,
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
        mechanics=list(world.mechanics.values()),
        goods=list(world.goods.values()),
        shops=list(world.shops.values()),
        economy=world.economy,
        requests=world.requests,
    )
