"""Canonical world state and the patch operations the agent is allowed to emit."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

Id = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,63}$")]
Vec3 = Annotated[
    list[float], Field(min_length=3, max_length=3, description="[x, y, z]; y is resolved by terrain grounding")
]

# "area" is a named place inside a zone (a village, a resort); the manifest compiler spreads areas apart.
EntityType = Literal["hero", "npc", "creature", "prop", "item", "landmark", "area"]
Biome = Literal["forest", "meadow", "desert", "snow", "swamp", "coast", "mountain", "cave", "village"]
RuleCategory = Literal["art_style", "lore", "gameplay"]
# The runtime's mechanic catalog: mechanics the viewer implements in code (apps/viewer/src/mechanics.ts).
# Worlds pick and tune these; a new kind needs runtime code first.
MechanicKind = Literal["board", "walk"]


class TerrainParams(BaseModel):
    seed: int = 0
    size: float = Field(default=256.0, gt=0)
    height_scale: float = Field(default=20.0, ge=0)
    roughness: float = Field(default=0.5, ge=0, le=1)


class Placement(BaseModel):
    position: Vec3 | None = None
    near: Id | None = Field(default=None, description="Place close to this entity id")
    rotation_y: float = 0.0  # degrees


class Zone(BaseModel):
    """One continuous walkable map with its own terrain. Places within it are `area` entities."""

    id: Id
    name: str
    biome: Biome
    description: str = ""
    sky_preset: str = "day_stylized"
    terrain: TerrainParams = TerrainParams()


class Entity(BaseModel):
    id: Id
    zone_id: Id
    type: EntityType
    name: str
    description: str = ""
    asset_query: str | None = Field(default=None, description="Prop-library search text or 3D generation prompt")
    placement: Placement = Placement()
    dialogue_graph_id: Id | None = None


class Quest(BaseModel):
    id: Id
    title: str
    description: str = ""
    giver: Id
    target_entity: Id
    prerequisites: list[Id] = []


class DialogueChoice(BaseModel):
    text: str
    next: Id | None = None


class DialogueNode(BaseModel):
    id: Id
    speaker: str
    text: str
    choices: list[DialogueChoice] = []


class DialogueGraph(BaseModel):
    id: Id
    entity_id: Id
    start_node: Id
    nodes: list[DialogueNode] = Field(min_length=1)


class Rule(BaseModel):
    id: Id
    category: RuleCategory
    text: str


class Mechanic(BaseModel):
    """A gameplay mechanic the user wants, played by a catalog mechanic or flagged as not playable yet."""

    id: Id
    name: str = Field(description="The mechanic in the user's words, e.g. 'snowboarding'")
    kind: MechanicKind | None = Field(
        description="The catalog mechanic that plays it, or the closest stand-in; null if none"
    )
    speed: float = Field(default=1.0, gt=0, le=3, description="Top speed multiplier")
    grip: float = Field(default=0.5, ge=0, le=1, description="0 slides freely (ice), 1 drags (sand)")
    jump: float = Field(default=1.0, gt=0, le=3, description="Jump height multiplier")
    missing: str | None = Field(default=None, description="What the catalog can't play yet, e.g. 'aiming and shooting'")
    requests: list[str] = Field(
        default=[],
        description="Changes the user asked for to how it plays or looks, in their words, oldest first; "
        "the next Generate builds and tests each one",
    )


class WorldState(BaseModel):
    zones: dict[str, Zone] = {}
    entities: dict[str, Entity] = {}
    quests: dict[str, Quest] = {}
    dialogues: dict[str, DialogueGraph] = {}
    rules: dict[str, Rule] = {}
    mechanics: dict[str, Mechanic] = {}


class AddZone(BaseModel):
    op: Literal["ADD_ZONE"]
    zone: Zone


class UpdateZone(BaseModel):
    op: Literal["UPDATE_ZONE"]
    zone_id: Id
    name: str | None = None
    biome: Biome | None = None
    description: str | None = None
    sky_preset: str | None = None
    terrain: TerrainParams | None = None


class RemoveZone(BaseModel):
    """Delete an empty zone; move or remove its entities first."""

    op: Literal["REMOVE_ZONE"]
    zone_id: Id


class AddEntity(BaseModel):
    op: Literal["ADD_ENTITY"]
    entity: Entity


class UpdateEntity(BaseModel):
    op: Literal["UPDATE_ENTITY"]
    entity_id: Id
    zone_id: Id | None = None
    name: str | None = None
    description: str | None = None
    asset_query: str | None = None
    placement: Placement | None = None
    dialogue_graph_id: Id | None = None


class RemoveEntity(BaseModel):
    op: Literal["REMOVE_ENTITY"]
    entity_id: Id


class AddQuest(BaseModel):
    op: Literal["ADD_QUEST"]
    quest: Quest


class UpdateQuest(BaseModel):
    op: Literal["UPDATE_QUEST"]
    quest_id: Id
    title: str | None = None
    description: str | None = None
    giver: Id | None = None
    target_entity: Id | None = None
    prerequisites: list[Id] | None = None


class RemoveQuest(BaseModel):
    op: Literal["REMOVE_QUEST"]
    quest_id: Id


class SetDialogue(BaseModel):
    op: Literal["SET_DIALOGUE"]
    dialogue: DialogueGraph


class RemoveDialogue(BaseModel):
    op: Literal["REMOVE_DIALOGUE"]
    dialogue_id: Id


class LockRule(BaseModel):
    op: Literal["LOCK_RULE"]
    rule: Rule


class UnlockRule(BaseModel):
    op: Literal["UNLOCK_RULE"]
    rule_id: Id


class SetMechanic(BaseModel):
    op: Literal["SET_MECHANIC"]
    mechanic: Mechanic


class RemoveMechanic(BaseModel):
    op: Literal["REMOVE_MECHANIC"]
    mechanic_id: Id


PatchOp = Annotated[
    AddZone
    | UpdateZone
    | RemoveZone
    | AddEntity
    | UpdateEntity
    | RemoveEntity
    | AddQuest
    | UpdateQuest
    | RemoveQuest
    | SetDialogue
    | RemoveDialogue
    | LockRule
    | UnlockRule
    | SetMechanic
    | RemoveMechanic,
    Field(discriminator="op"),
]

DESTRUCTIVE_OPS = frozenset(
    {"REMOVE_ZONE", "REMOVE_ENTITY", "REMOVE_QUEST", "REMOVE_DIALOGUE", "UNLOCK_RULE", "REMOVE_MECHANIC"}
)


class WorldPatch(BaseModel):
    summary: str = Field(description="One sentence describing the change for the user")
    ops: list[PatchOp] = Field(min_length=1)

    @property
    def destructive_ops(self) -> list[PatchOp]:
        return [op for op in self.ops if op.op in DESTRUCTIVE_OPS]
