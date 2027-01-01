"""Pure functions that apply a WorldPatch to a WorldState and check world invariants."""

import uuid

from pydantic import BaseModel, ValidationError

from .schema import (
    GAME,
    AddEntity,
    AddQuest,
    AddRequest,
    AddZone,
    LockRule,
    RemoveDialogue,
    RemoveEntity,
    RemoveGood,
    RemoveMechanic,
    RemoveQuest,
    RemoveShop,
    RemoveZone,
    Request,
    SetChapters,
    SetDialogue,
    SetEconomy,
    SetGood,
    SetMechanic,
    SetShop,
    UnlockRule,
    UpdateEntity,
    UpdateQuest,
    UpdateZone,
    WorldPatch,
    WorldState,
)


class PatchError(Exception):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def _add(coll: dict, obj: BaseModel, kind: str) -> None:
    if obj.id in coll:
        raise PatchError([f"{kind} '{obj.id}' already exists"])
    coll[obj.id] = obj


def _require(coll: dict, key: str, kind: str):
    if key not in coll:
        raise PatchError([f"{kind} '{key}' does not exist"])
    return coll[key]


def _merge(base: dict, changes: dict) -> dict:
    """Deep-merge so a partial nested update (e.g. only `placement.rotation_y`) keeps the other nested fields."""
    out = dict(base)
    for k, v in changes.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _update(coll: dict, key: str, op: BaseModel, kind: str, id_field: str) -> None:
    current = _require(coll, key, kind)
    changes = op.model_dump(exclude={"op", id_field}, exclude_none=True, exclude_unset=True)
    if "near" in changes.get("placement", {}):
        changes["placement"]["position"] = None  # anchoring near something replaces fixed coordinates
    try:
        coll[key] = type(current).model_validate(_merge(current.model_dump(), changes))
    except ValidationError as e:
        raise PatchError([f"{kind} '{key}': {err['msg']}" for err in e.errors()]) from e


def _apply_op(state: WorldState, op) -> None:
    match op:
        case AddZone():
            _add(state.zones, op.zone, "zone")
        case UpdateZone():
            _update(state.zones, op.zone_id, op, "zone", "zone_id")
        case RemoveZone():
            _require(state.zones, op.zone_id, "zone")
            del state.zones[op.zone_id]
        case AddEntity():
            _add(state.entities, op.entity, "entity")
        case UpdateEntity():
            _update(state.entities, op.entity_id, op, "entity", "entity_id")
        case RemoveEntity():
            _require(state.entities, op.entity_id, "entity")
            del state.entities[op.entity_id]
            state.shops = {k: s for k, s in state.shops.items() if s.keeper != op.entity_id}
        case AddQuest():
            _add(state.quests, op.quest, "quest")
        case UpdateQuest():
            _update(state.quests, op.quest_id, op, "quest", "quest_id")
        case RemoveQuest():
            _require(state.quests, op.quest_id, "quest")
            del state.quests[op.quest_id]
            for c in state.chapters:
                c.quests = [q for q in c.quests if q != op.quest_id]
        case SetDialogue():
            state.dialogues[op.dialogue.id] = op.dialogue
        case RemoveDialogue():
            _require(state.dialogues, op.dialogue_id, "dialogue")
            del state.dialogues[op.dialogue_id]
            for e in state.entities.values():
                if e.dialogue_graph_id == op.dialogue_id:
                    e.dialogue_graph_id = None
        case LockRule():
            state.rules[op.rule.id] = op.rule
        case UnlockRule():
            _require(state.rules, op.rule_id, "rule")
            del state.rules[op.rule_id]
        case SetMechanic():
            state.mechanics[op.mechanic.id] = op.mechanic
        case RemoveMechanic():
            _require(state.mechanics, op.mechanic_id, "mechanic")
            del state.mechanics[op.mechanic_id]
        case SetGood():
            state.goods[op.good.id] = op.good
        case RemoveGood():
            _require(state.goods, op.good_id, "good")
            del state.goods[op.good_id]
            for s in state.shops.values():
                s.stock = [i for i in s.stock if i.good != op.good_id]
        case SetShop():
            state.shops[op.shop.id] = op.shop
        case RemoveShop():
            _require(state.shops, op.shop_id, "shop")
            del state.shops[op.shop_id]
        case SetEconomy():
            state.economy = op.economy
        case SetChapters():
            state.chapters = op.chapters
        case AddRequest():
            if op.module not in state.mechanics and op.module not in (GAME, "walking"):
                raise PatchError([f'request about unknown module {op.module!r}: use a mechanic id or "game"'])
            request = op.classified or Request(module=op.module, text=op.text)
            fields = {"module": op.module, "text": op.text, "id": request.id or uuid.uuid4().hex[:8]}
            state.requests.append(request.model_copy(update=fields))
        case _:
            raise PatchError([f"unsupported op {op!r}"])


def replay(state: WorldState, patch: WorldPatch) -> WorldState:
    """A saved patch applied again, without the checks it passed when it was saved."""
    new = state.model_copy(deep=True)
    for op in patch.ops:
        _apply_op(new, op)
    return new


def obtainable(state: WorldState) -> set[str]:
    """Goods the player can come to own: sold somewhere or given by a quest."""
    return {i.good for s in state.shops.values() for i in s.stock} | {
        g for q in state.quests.values() for g in q.reward_goods
    }


def apply_patch(state: WorldState, patch: WorldPatch) -> WorldState:
    new = state.model_copy(deep=True)
    errors: list[str] = []
    for i, op in enumerate(patch.ops):
        try:
            _apply_op(new, op)
        except PatchError as e:
            errors += [f"ops[{i}] {op.op}: {msg}" for msg in e.errors]
    errors += validate_world(new)
    if errors:
        raise PatchError(errors)
    return new


def _quest_cycle(state: WorldState) -> list[str] | None:
    visiting: set[str] = set()
    done: set[str] = set()

    def dfs(qid: str, path: list[str]) -> list[str] | None:
        if qid in visiting:
            return path[path.index(qid) :] + [qid]
        if qid in done or qid not in state.quests:
            return None
        visiting.add(qid)
        for pre in state.quests[qid].prerequisites:
            if cycle := dfs(pre, path + [qid]):
                return cycle
        visiting.discard(qid)
        done.add(qid)
        return None

    for qid in state.quests:
        if cycle := dfs(qid, []):
            return cycle
    return None


def validate_world(state: WorldState) -> list[str]:
    errors: list[str] = []
    ents = state.entities

    chaptered: set[str] = set()
    if len({c.id for c in state.chapters}) < len(state.chapters):
        errors.append("chapter ids must be unique")
    for c in state.chapters:
        for q in c.quests:
            if q not in state.quests:
                errors.append(f"chapter '{c.id}' holds unknown quest '{q}'")
            elif q in chaptered:
                errors.append(f"quest '{q}' is in more than one chapter")
            chaptered.add(q)

    heroes = [e.id for e in ents.values() if e.type == "hero"]
    if len(heroes) > 1:
        errors.append(f"only one hero is allowed, found {heroes}")

    for e in ents.values():
        if e.zone_id not in state.zones:
            errors.append(f"entity '{e.id}' is in unknown zone '{e.zone_id}'")
        near = e.placement.near
        if near is not None and (near == e.id or near not in ents):
            errors.append(f"entity '{e.id}' is placed near unknown entity '{near}'")
        if e.dialogue_graph_id and e.dialogue_graph_id not in state.dialogues:
            errors.append(f"entity '{e.id}' references unknown dialogue '{e.dialogue_graph_id}'")
        if e.leads_to and (e.leads_to not in state.zones or e.leads_to == e.zone_id):
            errors.append(f"entity '{e.id}' leads to '{e.leads_to}', not another zone")
        if e.leads_to and e.type in ("hero", "npc", "creature", "item"):
            errors.append(f"entity '{e.id}' is a {e.type}; only landmarks, props and areas lead to other zones")
        if b := e.behavior:
            if e.type not in ("npc", "creature"):
                errors.append(f"entity '{e.id}' is a {e.type}; only npcs and creatures have behavior")
            for r in [b, *b.schedule, *b.reactions]:
                for place in [r.at, *r.route]:
                    if place is not None and (place not in ents or ents[place].zone_id != e.zone_id):
                        errors.append(f"entity '{e.id}' behavior goes to '{place}', not an entity in its zone")
                if r.activity == "patrol" and len(r.route) < 2:
                    errors.append(f"entity '{e.id}' patrols a route of fewer than 2 places")

    for g in state.goods.values():
        if g.price < 0:
            errors.append(f"good '{g.id}' has a negative price")
    keepers: dict[str, str] = {}
    for s in state.shops.values():
        if s.keeper not in ents or ents[s.keeper].type != "npc":
            errors.append(f"shop '{s.id}' keeper '{s.keeper}' must be an existing npc")
        if s.keeper in keepers:
            errors.append(f"'{s.keeper}' already runs shop '{keepers[s.keeper]}'; give shop '{s.id}' its own keeper")
        keepers.setdefault(s.keeper, s.id)
        if not s.stock:
            errors.append(f"shop '{s.id}' sells nothing")
        for i in s.stock:
            if i.good not in state.goods:
                errors.append(f"shop '{s.id}' sells '{i.good}', which is not a good (SET_GOOD it first)")
            if i.price is not None and i.price < 0:
                errors.append(f"shop '{s.id}' has a negative price for '{i.good}'")
    if (state.shops or any(q.reward_money for q in state.quests.values())) and not state.economy:
        errors.append("shops and money rewards need the game's currency (SET_ECONOMY)")
    for q in state.quests.values():
        for g in q.reward_goods:
            if g not in state.goods:
                errors.append(f"quest '{q.id}' rewards '{g}', which is not a good")
        if q.reward_money < 0:
            errors.append(f"quest '{q.id}' has a negative money reward")
    for q in state.quests.values():
        if q.giver not in ents:
            errors.append(f"quest '{q.id}' giver '{q.giver}' does not exist")
        elif ents[q.giver].type not in ("npc", "hero"):
            errors.append(f"quest '{q.id}' giver '{q.giver}' must be an npc")
        if not q.plan():
            errors.append(f"quest '{q.id}' has no steps")
        for i, s in enumerate(q.plan()):
            where = f"quest '{q.id}' step {i + 1} ({s.kind})"
            if s.kind in ("talk", "reach") and s.target not in ents:
                errors.append(f"{where}: target '{s.target}' does not exist")
            if s.kind == "use" and s.target not in state.mechanics:
                errors.append(f"{where}: mechanic '{s.target}' does not exist")
            if s.kind == "event" and not s.target:
                errors.append(f"{where}: needs the event name as target")
            if s.kind == "collect" and (not s.items or any(i not in ents for i in s.items)):
                errors.append(f"{where}: items must be existing entities, got {s.items}")
        for pre in q.prerequisites:
            if pre not in state.quests:
                errors.append(f"quest '{q.id}' prerequisite '{pre}' does not exist")
    if cycle := _quest_cycle(state):
        errors.append("quest prerequisites form a cycle (soft-lock): " + " -> ".join(cycle))

    set_somewhere = {f for q in state.quests.values() for f in q.sets} | {
        f for d in state.dialogues.values() for n in d.nodes for c in n.choices for f in c.sets
    }
    set_somewhere |= {f"owns_{g}" for g in obtainable(state)}
    needed = [(f"quest '{q.id}'", q.requires) for q in state.quests.values()]
    needed += [
        (f"entity '{e.id}' behavior", [f for r in e.behavior.reactions for f in r.requires])
        for e in ents.values()
        if e.behavior
    ]
    needed += [
        (f"dialogue '{d.id}'", [f for n in d.nodes for c in n.choices for f in c.requires])
        for d in state.dialogues.values()
    ]
    needed += [(f"dialogue '{d.id}'", [f for w in d.start_when for f in w.requires]) for d in state.dialogues.values()]
    for who, flags in needed:
        for f in sorted(set(flags) - set_somewhere):
            errors.append(f"{who} requires flag '{f}', but no quest or dialogue choice sets it (soft-lock)")

    for d in state.dialogues.values():
        if d.entity_id not in ents:
            errors.append(f"dialogue '{d.id}' belongs to unknown entity '{d.entity_id}'")
        node_ids = [n.id for n in d.nodes]
        if len(node_ids) != len(set(node_ids)):
            errors.append(f"dialogue '{d.id}' has duplicate node ids")
        if d.start_node not in node_ids:
            errors.append(f"dialogue '{d.id}' start_node '{d.start_node}' does not exist")
        for n in d.nodes:
            for c in n.choices:
                if c.next is not None and c.next not in node_ids:
                    errors.append(f"dialogue '{d.id}' node '{n.id}' links to unknown node '{c.next}'")
        for w in d.start_when:
            if w.node not in node_ids:
                errors.append(f"dialogue '{d.id}' start_when node '{w.node}' does not exist")

    return errors
