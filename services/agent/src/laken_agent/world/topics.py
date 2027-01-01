"""Topic chats: once a world is built, each part of the game has its own chat.

Its thread id names the part: "entity-<id>", "mechanic-<id>", "quest-<id>", "dialogue-<id>", "shop-<id>",
"good-<id>", "routine-<entity id>" (a character's routine) or "game" (the game
as a whole: player, camera, controls, HUD), plus "~<suffix>" for an earlier extra chat on the same part. Any other
thread id (main chats use hex ids) is the Whole game chat. Any chat can change any part; each changed part's chat
lists the change (see modules.py).
"""

from typing import Literal

from pydantic import BaseModel

from .schema import GAME, WorldState


class Topic(BaseModel):
    kind: Literal["entity", "mechanic", "quest", "dialogue", "shop", "good", "routine", "game"]
    id: str


KINDS = ("entity", "mechanic", "quest", "dialogue", "shop", "good", "routine")


def topic_of(thread_id: str) -> Topic | None:
    """The topic a thread id names, or None for a main chat."""
    base = thread_id.split("~")[0]
    if base == GAME:
        return Topic(kind="game", id=GAME)
    kind, sep, target = base.partition("-")
    return Topic(kind=kind, id=target) if sep and target and kind in KINDS else None


def members(world: WorldState, entity_id: str) -> set[str]:
    """The entity plus everything placed near it, directly or through other entities."""
    found = {entity_id}
    while grown := {e.id for e in world.entities.values() if e.placement.near in found} - found:
        found |= grown
    return found


def request_topic(module: str) -> str:
    return GAME if module in (GAME, "walking") else f"mechanic-{module}"


def op_topics(op: dict) -> list[str]:
    """The thread topics (as in thread ids) of the parts a patch op, as saved in a version, changes."""
    kind = op.get("op", "")
    if kind == "ADD_REQUEST":
        return [request_topic(op.get("module", GAME))]
    for key in ("entity", "quest", "dialogue", "mechanic", "shop", "good"):
        if isinstance(op.get(key), dict):
            target = op[key]["id"]
        elif f"{key}_id" in op and not (key == "entity" and kind.endswith("DIALOGUE")):
            target = op[f"{key}_id"]
        else:
            continue
        # a character's routine has its own chat too
        moved = key == "entity" and (op.get("entity") if isinstance(op.get("entity"), dict) else op).get("behavior")
        return [f"{key}-{target}"] + ([f"routine-{target}"] if moved else [])
    return []


def describe(topic: Topic, world: WorldState) -> str:
    """What a topic chat is about, for the director's prompt."""
    if topic.kind == "game":
        asked = [r.text for r in world.requests if r.module == GAME]
        return (
            "The game as a whole: the player, on-foot movement, camera, controls and HUD. Changes are ADD_REQUEST "
            f'with module "game". Asked for so far: {asked or "nothing"}'
        )
    if topic.kind == "mechanic":
        mechanic = world.mechanics.get(topic.id)
        asked = [r.text for r in world.requests if r.module == topic.id]
        if mechanic:
            return f"The mechanic {mechanic.model_dump_json()}; changes asked for so far: {asked or 'none'}"
        return f'The mechanic "{topic.id}": not set up yet; create it with SET_MECHANIC id "{topic.id}"'
    if topic.kind == "quest":
        quest = world.quests.get(topic.id)
        return f"The quest {quest.model_dump_json()}" if quest else f'The quest "{topic.id}", which no longer exists'
    if topic.kind == "dialogue":
        dialogue = world.dialogues.get(topic.id)
        if dialogue is None:
            return f'The dialogue "{topic.id}", which no longer exists'
        return f"The dialogue {dialogue.model_dump_json()}"
    if topic.kind == "shop":
        shop = world.shops.get(topic.id)
        return f"The shop {shop.model_dump_json()}" if shop else f'The shop "{topic.id}", which no longer exists'
    if topic.kind == "good":
        good = world.goods.get(topic.id)
        if good is None:
            return f'The good "{topic.id}", which no longer exists'
        sold = [s.id for s in world.shops.values() if any(i.good == topic.id for i in s.stock)]
        return f"The good {good.model_dump_json()}, sold at shops: {', '.join(sold) or 'none'}"
    entity = world.entities.get(topic.id)
    if topic.kind == "routine":
        if entity is None:
            return f'The routine of "{topic.id}", which no longer exists'
        behavior = entity.behavior.model_dump_json() if entity.behavior else "none yet"
        return (
            f"The routine of the {entity.type} {entity.name!r} ({topic.id}): where it goes and when, what it does "
            f"after story flags, and its passing lines. Its behavior: {behavior}. Change it with UPDATE_ENTITY "
            "and the whole new behavior."
        )
    if entity is None:
        return f'The entity "{topic.id}", which no longer exists'
    inside = sorted(members(world, topic.id) - {topic.id})
    return f"The {entity.type} {entity.name!r} ({topic.id}) and what's placed near it: {', '.join(inside) or 'nothing yet'}"
