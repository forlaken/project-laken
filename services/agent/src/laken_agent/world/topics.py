"""Topic chats: once a world is built, each area, mechanic or other entity can have its own chat.

A topic chat only sees and edits its own part of the world, so each part can be tuned separately.
Its thread id names the topic: "entity-<entity id>" or "mechanic-<mechanic id>", plus "~<suffix>" for
each further chat on the same topic. Any other thread id (main chats use hex ids) is a main World chat,
which can change anything.
"""

from typing import Literal

from pydantic import BaseModel

from .schema import (
    AddEntity,
    AddQuest,
    PatchOp,
    RemoveDialogue,
    RemoveEntity,
    RemoveMechanic,
    RemoveQuest,
    SetDialogue,
    SetMechanic,
    UpdateEntity,
    UpdateQuest,
    WorldPatch,
    WorldState,
)

# The mechanic that tunes on-foot movement; the chat page always lists its chat as "Controls".
CONTROLS_ID = "walking"


class Topic(BaseModel):
    kind: Literal["entity", "mechanic"]
    id: str


def topic_of(thread_id: str) -> Topic | None:
    """The topic a thread id names, or None for a main chat."""
    kind, sep, target = thread_id.split("~")[0].partition("-")
    return Topic(kind=kind, id=target) if sep and target and kind in ("entity", "mechanic") else None


def members(world: WorldState, entity_id: str) -> set[str]:
    """The entity plus everything placed near it, directly or through other entities."""
    found = {entity_id}
    while grown := {e.id for e in world.entities.values() if e.placement.near in found} - found:
        found |= grown
    return found


def describe(topic: Topic, world: WorldState) -> str:
    """What a topic chat is about, for the director's prompt."""
    if topic.kind == "mechanic":
        mechanic = world.mechanics.get(topic.id)
        if mechanic:
            return f"The mechanic {mechanic.model_dump_json()}"
        if topic.id == CONTROLS_ID:
            return f'On-foot controls: not tuned yet; tune them with SET_MECHANIC id "{CONTROLS_ID}", kind "walk"'
        return f'The mechanic "{topic.id}": not set up yet; create it with SET_MECHANIC id "{topic.id}"'
    entity = world.entities.get(topic.id)
    if entity is None:
        return f'The entity "{topic.id}", which no longer exists'
    inside = sorted(members(world, topic.id) - {topic.id})
    return f"The {entity.type} {entity.name!r} ({topic.id}) and what's placed near it: {', '.join(inside) or 'nothing yet'}"


def _label(op: PatchOp) -> str:
    target = next(value for field, value in op if field != "op")
    return getattr(target, "id", target)


def _touched(op: PatchOp, before: WorldState, after: WorldState) -> set[str]:
    """The entity ids an op changes or hangs off (a quest's giver and target, a dialogue's speaker)."""
    match op:
        case AddEntity():
            return {op.entity.id}
        case UpdateEntity() | RemoveEntity():
            return {op.entity_id}
        case AddQuest():
            return {op.quest.giver, op.quest.target_entity}
        case UpdateQuest() | RemoveQuest():
            quests = [w.quests[op.quest_id] for w in (before, after) if op.quest_id in w.quests]
            return {e for q in quests for e in (q.giver, q.target_entity)}
        case SetDialogue():
            return {op.dialogue.entity_id}
        case RemoveDialogue() if op.dialogue_id in before.dialogues:
            return {before.dialogues[op.dialogue_id].entity_id}
    return set()


def scope_errors(topic: Topic, before: WorldState, after: WorldState, patch: WorldPatch) -> list[str]:
    """One error per op that reaches outside the topic; `after` is `before` with the patch applied."""
    if topic.kind == "mechanic":
        inside = lambda op: isinstance(op, SetMechanic | RemoveMechanic) and _label(op) == topic.id
    else:
        ids = members(before, topic.id) | members(after, topic.id)
        inside = lambda op: bool(_touched(op, before, after) & ids)
    return [
        f"{op.op} {_label(op)} is outside this chat's topic: change only {topic.id} and what's placed near it, "
        "and tell the user to ask for anything else in the main World chat"
        for op in patch.ops
        if not inside(op)
    ]
