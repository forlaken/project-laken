"""Canonical world state and the patch operations the agent is allowed to emit."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator
from pydantic.json_schema import SkipJsonSchema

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
    leads_to: Id | None = Field(
        default=None, description="landmark, prop or area only: the zone this door, gate or path takes the player to"
    )
    behavior: "Behavior | None" = Field(default=None, description="npc or creature only: how it moves and reacts")


Activity = Literal["idle", "wander", "patrol", "follow"]


class Routine(BaseModel):
    """What a character does: stay, wander around a place, walk a route, or follow the player."""

    activity: Activity = Field(
        default="idle",
        description="idle: stand at `at`; wander: roam within radius of `at`; patrol: walk `route` "
        "in a loop; follow: follow the player",
    )
    at: Id | None = Field(default=None, description="Entity to stay at or wander around; None: where it was placed")
    route: list[Id] = Field(default=[], description="patrol: entities to walk between, in order")


class ScheduleEntry(Routine):
    from_hour: float = Field(ge=0, lt=24, description="Game-clock hour this starts (a game day is a few minutes)")


class Reaction(Routine):
    """Overrides the schedule once all `requires` flags are set; the last matching reaction wins."""

    requires: list[Id] = Field(min_length=1)
    line: str = Field(default="", description="What it says when the player passes, instead of its lines")
    hidden: bool = Field(default=False, description="Gone from the world, e.g. it left town")


class Behavior(Routine):
    """How a character acts, run by the game's fixed NPC system: no game code is written for it."""

    speed: float = Field(default=1.4, gt=0, le=8, description="Walking speed in m/s")
    radius: float = Field(default=6, gt=0, le=60, description="wander: how far from `at`, in metres")
    schedule: list[ScheduleEntry] = Field(default=[], description="Daily routine; overrides the base routine")
    reactions: list[Reaction] = []
    lines: list[str] = Field(default=[], description="Short things it says when the player passes (a few words)")


StepKind = Literal["talk", "reach", "collect", "use", "event"]


class QuestStep(BaseModel):
    """One objective, done in order. The fixed quest system runs it; no game code is written for it."""

    kind: StepKind = Field(
        description="talk: talk to target; reach: get close to target; collect: walk over every item in items; "
        "use: start the mechanic whose id is target; event: a mechanic reports the event named target"
    )
    target: Id | None = Field(default=None, description="Entity id (talk, reach), mechanic id (use) or event name")
    items: list[Id] = Field(default=[], description="collect: the item entities to pick up")
    text: str = Field(default="", description="The objective as the player reads it, e.g. 'Find 3 lost skis'")


class Quest(BaseModel):
    id: Id
    title: str
    description: str = ""
    giver: Id
    target_entity: Id | None = None  # quests saved before steps: reach this, then return to the giver
    steps: list[QuestStep] = Field(
        default=[], description="The objectives in order: at least one", json_schema_extra={"gemini_required": True}
    )
    prerequisites: list[Id] = []
    requires: list[Id] = Field(default=[], description="Flags that must be set before the giver offers it")
    sets: list[Id] = Field(default=[], description="Flags set when it's complete")
    reward: str = Field(default="", description="What the player gets, shown on completion")
    reward_money: int = Field(default=0, description="Money paid on completion")
    reward_goods: list[Id] = Field(default=[], description="Goods given on completion")
    return_to_giver: bool = Field(default=True, description="Talk to the giver again to complete it")

    def plan(self) -> list[QuestStep]:
        """Its steps; a quest saved before steps reaches its target."""
        if self.steps or not self.target_entity:
            return self.steps
        return [QuestStep(kind="reach", target=self.target_entity)]


class DialogueChoice(BaseModel):
    text: str
    next: Id | None = None
    requires: list[Id] = Field(default=[], description="Shown only once these flags are set")
    sets: list[Id] = Field(default=[], description="Flags set when the player picks it")


class StartWhen(BaseModel):
    requires: list[Id]
    node: Id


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
    start_when: list[StartWhen] = Field(
        default=[], description="Other start nodes, first whose flags are all set wins: what they say after a quest"
    )


class Rule(BaseModel):
    id: Id
    category: RuleCategory
    text: str


class Mechanic(BaseModel):
    """Something the player does or operates that needs gameplay code: shooting hoops, riding a ski lift."""

    id: Id
    name: str = Field(description="The mechanic in the user's words, e.g. 'riding the ski lift'")
    description: str = Field(
        default="", description="How it plays: what the player does, the controls, and the entities it uses"
    )
    spec: str = Field(
        default="",
        description="Its design at the scale of a shipped game: layout and size, rules, controls, AI, HUD, "
        "progression, failure and reset, rewards, and the entities it uses",
    )


GAME = "game"  # the module a request names when it's about the game as a whole: player, camera, controls, HUD
RequestKind = Literal["tune", "edit", "add", "rebuild"]


class Setting(BaseModel):
    """A new value for one of a game module's adjustable numbers."""

    module: str
    param: str
    value: float


class Request(BaseModel):
    """A change the user asked for to how the game plays or looks. The next Generate builds it, by its kind:
    tune (only settings change), edit (existing modules are rewritten), add (a new module), rebuild (everything)."""

    id: str = ""  # tells apart requests with the same words; empty on requests saved before ids
    module: str = Field(description='The mechanic id it is about, or "game" for the player, camera, controls or HUD')
    text: str = Field(description="The request in the user's words")
    kind: RequestKind | None = None  # set when the request is saved, see changes.py
    modules: list[str] = []  # the game modules it changes
    settings: list[Setting] = []  # for a tune: the new values
    note: str = ""  # why it's that kind, for the user

    @property
    def key(self) -> str:
        return f"{self.module}: {self.text}" + (f" ({self.id})" if self.id else "")


class Good(BaseModel):
    """Something the player can own: sold in shops, given as quest rewards, checked by mechanics and dialogue.
    Owning one sets the flag owns_<id>."""

    id: Id
    name: str
    description: str = ""
    kind: Literal["gear", "consumable", "material", "collectible", "key"] = "gear"
    price: int = Field(default=0, description="Base price in the game's currency")


class StockItem(BaseModel):
    good: Id
    price: int | None = Field(None, description="This shop's price, if not the good's")


class Shop(BaseModel):
    """Run by an npc: talking to the keeper offers to browse, buy and sell. The fixed shop system does the rest."""

    id: Id
    name: str
    keeper: Id = Field(description="The npc entity who runs it")
    stock: list[StockItem]
    buys: bool = Field(default=True, description="Buys the player's goods for half their price")


class Economy(BaseModel):
    currency: str = Field(default="coins", description="What money is called, fitting the setting")
    start_money: int = Field(default=20, description="What the player starts with")


class Chapter(BaseModel):
    """A folder the user makes in the main story and drags quests into. Organization only: play doesn't change."""

    id: Id
    name: str
    quests: list[Id] = []


class WorldState(BaseModel):
    zones: dict[str, Zone] = {}
    entities: dict[str, Entity] = {}
    quests: dict[str, Quest] = {}
    dialogues: dict[str, DialogueGraph] = {}
    rules: dict[str, Rule] = {}
    mechanics: dict[str, Mechanic] = {}
    goods: dict[str, Good] = {}
    shops: dict[str, Shop] = {}
    economy: Economy | None = None  # None: the game has no money
    requests: list[Request] = []  # oldest first
    chapters: list[Chapter] = []  # the main story's chapters, in order

    @model_validator(mode="before")
    @classmethod
    def _requests_on_mechanics(cls, data: Any) -> Any:
        """Worlds saved before requests had kinds kept them as text on their mechanic."""
        if not isinstance(data, dict) or not any(
            isinstance(m, dict) and m.get("requests") for m in (data.get("mechanics") or {}).values()
        ):
            return data
        old = [
            {"module": m["id"], "text": text}
            for m in data["mechanics"].values()
            if isinstance(m, dict)
            for text in m.get("requests") or []
        ]
        mechanics = {k: {f: v for f, v in m.items() if f != "requests"} for k, m in data["mechanics"].items()}
        return {**data, "mechanics": mechanics, "requests": old + list(data.get("requests") or [])}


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
    leads_to: Id | None = Field(
        default=None, description="landmark, prop or area only: the zone this door, gate or path takes the player to"
    )
    behavior: Behavior | None = None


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
    steps: list[QuestStep] | None = None
    prerequisites: list[Id] | None = None
    requires: list[Id] | None = None
    sets: list[Id] | None = None
    reward: str | None = None
    reward_money: int | None = None
    reward_goods: list[Id] | None = None
    return_to_giver: bool | None = None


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


class SetGood(BaseModel):
    op: Literal["SET_GOOD"]
    good: Good


class RemoveGood(BaseModel):
    op: Literal["REMOVE_GOOD"]
    good_id: Id


class SetShop(BaseModel):
    op: Literal["SET_SHOP"]
    shop: Shop


class RemoveShop(BaseModel):
    op: Literal["REMOVE_SHOP"]
    shop_id: Id


class SetChapters(BaseModel):
    """Replace the main story's chapters (in order). Only when the user asks; use the names they give."""

    op: Literal["SET_CHAPTERS"]
    chapters: list[Chapter]


class SetEconomy(BaseModel):
    op: Literal["SET_ECONOMY"]
    economy: Economy


class AddRequest(BaseModel):
    """Ask for a change to how the game plays or looks; built on the next Generate."""

    op: Literal["ADD_REQUEST"]
    module: str = Field(description='The mechanic id the change is about, or "game" for player, camera, controls, HUD')
    text: str = Field(description="The user's request in their words")
    classified: SkipJsonSchema[Request | None] = None  # filled in when the request is saved (changes.py)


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
    | RemoveMechanic
    | SetGood
    | RemoveGood
    | SetShop
    | RemoveShop
    | SetEconomy
    | SetChapters
    | AddRequest,
    Field(discriminator="op"),
]

DESTRUCTIVE_OPS = frozenset(
    {
        "REMOVE_ZONE",
        "REMOVE_ENTITY",
        "REMOVE_QUEST",
        "REMOVE_DIALOGUE",
        "UNLOCK_RULE",
        "REMOVE_MECHANIC",
        "REMOVE_GOOD",
        "REMOVE_SHOP",
    }
)


class WorldPatch(BaseModel):
    summary: str = Field(description="One sentence describing the change for the user")
    ops: list[PatchOp] = Field(min_length=1)
    source: SkipJsonSchema[str | None] = None  # the chat thread it was asked for in, or "ui"

    @property
    def destructive_ops(self) -> list[PatchOp]:
        return [op for op in self.ops if op.op in DESTRUCTIVE_OPS]


Entity.model_rebuild()
