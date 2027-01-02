"""The game's parts as the sidebar lists them: what each is, its status, its change requests, and the changes made
to it from other chats. Built from the world, the current game and the world's history, with no model calls."""

from .manifest import GameModule
from .world.index import CAST, display_names, involvement, talk_order, where
from .world.repo import WorldVersion
from .world.schema import GAME, WorldState
from .world.topics import op_topics, request_topic


def _routine(b, name) -> str:
    """A character's behavior in a few words: 'patrol Lift, Lodge; from 18:00 idle at Lodge; 1 reaction'."""

    def one(r) -> str:
        where = ", ".join(map(name, r.route)) if r.activity == "patrol" else name(r.at) if r.at else ""
        return f"{r.activity} {'at ' if r.activity in ('idle', 'wander') and where else ''}{where}".strip()

    out = [one(b)] + [f"from {s.from_hour:02.0f}:00 {one(s)}" for s in b.schedule]
    if b.reactions:
        out.append(f"{len(b.reactions)} reaction{'s' if len(b.reactions) > 1 else ''} to flags")
    return "; ".join(out)


def _moves(b, name) -> str | None:
    """Where a character walks between, e.g. 'walks Dock → Inn → Market', or None if it keeps to one place."""
    stops = [b.at, *b.route] + [p for s in b.schedule for p in (s.at, *s.route)]
    stops = list(dict.fromkeys(p for p in stops if p))
    if len(stops) < 2:
        return None
    return "walks " + " → ".join(map(name, stops[:3])) + (" …" if len(stops) > 3 else "")


def _part(topic: str, group: str, kind: str, name: str, description: str, parent: str | None = None, facts=()):
    return {
        "topic": topic,
        "group": group,
        "kind": kind,
        "name": name,
        "description": description,
        "parent": parent,
        "facts": [list(f) for f in facts if f[1]],
        "settings": [],
        "requests": [],
        "activity": [],
        "status": "built",
    }


def parts(
    world: WorldState,
    game: GameModule,
    history: list[WorldVersion],
    generated: int | None,
    positions: dict[str, list[float]] | None = None,
    changes: dict[str, list[dict]] | None = None,
) -> list[dict]:
    """Each part with its chat topic; `generated` is the world version the current game was built from,
    `positions` where the latest build placed each entity and `changes` what each part's chat shows changed in it
    from other chats (see part_changes)."""
    ents = world.entities
    names = display_names(world)
    name = lambda eid: names.get(eid, eid)
    found = [
        _part(
            GAME,
            "game",
            "Game",
            "Player, camera & controls",
            "Walking, jumping, the camera, the controls and the HUD.",
            facts=[("Controls", game.controls)],
        )
    ]
    for m in world.mechanics.values():
        if m.id == "walking":  # on foot is part of the Game
            continue
        found.append(_part(f"mechanic-{m.id}", "mechanic", "Mechanic", m.name, m.description))
    for e in ents.values():
        parent = f"entity-{e.placement.near}" if e.placement.near in ents else None
        kind = {"hero": "Player character", "npc": "Character"}.get(e.type, e.type.capitalize())
        facts = [("Routine", _routine(e.behavior, name))] if e.behavior else []
        part = _part(
            f"entity-{e.id}", "cast" if e.type in CAST else "world", kind, names[e.id], e.description, parent, facts
        )
        part["where"] = where(world, e, names, (positions or {}).get(e.id))
        part["sub"] = (e.behavior and _moves(e.behavior, name)) or part["where"]["area"] or part["where"]["zone"]
        part["involved"] = involvement(world, e.id)
        part["talk"] = talk_order(world, e) if e.type in ("npc", "creature") else []
        found.append(part)
        if e.behavior and e.type in ("npc", "creature"):
            b = e.behavior
            found.append(
                _part(
                    f"routine-{e.id}",
                    "cast",
                    "Routine",
                    f"{names[e.id]}'s routine",
                    f"Where {names[e.id]} goes and when, and what changes during the story.",
                    f"entity-{e.id}",
                    [("Routine", _routine(b, name)), ("Passing lines", " · ".join(b.lines))],
                )
                | {"of": f"entity-{e.id}", "sub": _moves(b, name) or ""}
            )
    money = world.economy.currency if world.economy else "coins"
    for s in world.shops.values():
        sells = [i for i in s.stock if i.good in world.goods]
        found.append(
            _part(
                f"shop-{s.id}",
                "cast",
                "Shop",
                s.name,
                f"Run by {name(s.keeper)}: talking to them opens the shop.",
                f"entity-{s.keeper}" if s.keeper in ents else None,
                [
                    ("Run by", name(s.keeper)),
                    (
                        "Sells",
                        ", ".join(
                            f"{world.goods[i.good].name} ({world.goods[i.good].price if i.price is None else i.price})"
                            for i in sells
                        ),
                    ),
                    ("Buys", "the player's goods at half price" if s.buys else "nothing"),
                ],
            )
            | {"sells": [f"good-{i.good}" for i in sells], "sub": f"{len(sells)} goods"}
        )
    for g in world.goods.values():
        at = [s.name for s in world.shops.values() if any(i.good == g.id for i in s.stock)]
        found.append(
            _part(
                f"good-{g.id}",
                "cast",
                "Good",
                g.name,
                g.description,
                facts=[("Kind", g.kind), ("Price", f"{g.price} {money}"), ("Sold at", ", ".join(at))],
            )
            | {"sub": f"{g.kind} · {g.price} {money}"}
        )
    for q in world.quests.values():
        found.append(
            _part(
                f"quest-{q.id}",
                "story",
                "Quest",
                q.title,
                q.description,
                facts=[("Given by", name(q.giver))]
                + [
                    (
                        f"Step {i + 1}",
                        s.text or f"{s.kind} {name(s.target) if s.target else ', '.join(map(name, s.items))}",
                    )
                    for i, s in enumerate(q.plan())
                ]
                + ([("Reward", q.reward)] if q.reward else [])
                + [("Chapter", c.name) for c in world.chapters if q.id in c.quests][:1],
            )
        )
    for d in world.dialogues.values():
        found.append(
            _part(
                f"dialogue-{d.id}",
                "cast",
                "Dialogue",
                f"{name(d.entity_id)}'s dialogue",
                f"What {name(d.entity_id)} says.",
                facts=[("Lines", str(len(d.nodes)))],
            )
            | {"of": f"entity-{d.entity_id}", "parent": f"entity-{d.entity_id}"}  # removed with the character
        )
    by_topic = {p["topic"]: p for p in found}

    modules = {m.name: m for m in game.modules}
    for p in found:
        module = modules.get("core" if p["topic"] == GAME else p["topic"].removeprefix("mechanic-"))
        if p["group"] in ("game", "mechanic"):
            if module:
                p["settings"] = [[s.name, s.value, s.unit] for s in module.params]
                p["facts"].insert(0, ["Built in", f"game v{game.version}"])
            else:
                p["status"] = "none"

    asked_in, changed = {}, {}
    for v in history[1:]:
        patch = v.patch or {}
        source = (patch.get("source") or "").split("~")[0] or None
        for op in patch.get("ops", []):
            if op.get("op") == "ADD_REQUEST" and (op.get("classified") or {}).get("id"):
                asked_in[op["classified"]["id"]] = source
            for t in op_topics(op):
                changed[t] = v.version
    for t, entries in (changes or {}).items():
        if t in by_topic:
            by_topic[t]["activity"] = entries

    built, failed = set(game.built), game.failed
    for q in world.requests:
        # a request is listed by its module and by each other mechanic it rewrites
        topics = dict.fromkeys([request_topic(q.module)] + [f"mechanic-{m}" for m in q.modules])
        for p in (by_topic[t] for t in topics if t in by_topic):
            _add_request(p, q, built, failed, asked_in)
    for p in found:
        if generated is None and p["status"] == "built":
            p["status"] = "none"
        if any(r["status"] == "waiting" for r in p["requests"]) or (
            p["status"] != "none" and generated is not None and changed.get(p["topic"], 0) > generated
        ):
            p["status"] = "waiting"
        elif p["requests"] and p["requests"][-1]["status"] == "failed":
            p["status"] = "failed"
    return found


def _add_request(p: dict, q, built: set[str], failed: dict[str, str], asked_in: dict) -> None:
    status = "built" if q.key in built else "failed" if q.key in failed else "waiting"
    source = asked_in.get(q.id)
    p["requests"].append(
        {
            "text": q.text,
            "kind": q.kind,
            "status": status,
            "reason": failed.get(q.key),
            "note": q.note,
            "from": source if source != p["topic"] else None,
        }
    )


def _short(text: str, size: int = 90) -> str:
    return text if len(text) <= size else text[: size - 1] + "…"


def _view(p: dict) -> dict[str, str]:
    """What a part's page says about it, label by label, to spot what a change did to it."""
    w = p.get("where") or {}
    out = {"Name": p["name"], "Description": p["description"], **dict(p["facts"])}
    out["Where"] = " · ".join(x for x in (w.get("area"), w.get("near") and "near " + w["near"], w.get("zone")) if x)
    out |= {f"In “{i['title']}”": "; ".join(i["parts"]) for i in p.get("involved", [])}
    out |= {f"Says ({when.lower()})": said for when, said in p.get("talk", [])}
    return {k: v for k, v in out.items() if v}


def _diff(old: dict[str, str] | None, new: dict[str, str] | None) -> list[str]:
    if old is None:
        return ["Added"]
    if new is None:
        return ["Removed"]
    lines = []
    for k in dict.fromkeys([*old, *new]):
        a, b = old.get(k), new.get(k)
        if a == b:
            continue
        if k == "Description":
            lines.append(f"New description: {_short(b)}" if b else "Description removed")
        elif a is None:
            lines.append(f"{k}: {_short(b)}")
        elif b is None:
            lines.append(f"{k}: no longer (was {_short(a)})")
        else:
            lines.append(f"{k}: {_short(a, 60)} → {_short(b, 60)}")
    return lines


def _details(world: WorldState) -> dict[str, dict[str, str]]:
    """What a part's page doesn't spell out but a change can touch: fixed coordinates, each dialogue line, and the
    requests asked for a mechanic or the game."""
    out: dict[str, dict[str, str]] = {}
    for e in world.entities.values():
        if at := e.placement.position:
            out[f"entity-{e.id}"] = {"Placed at": f"x {at[0]:.0f}, z {at[2]:.0f}"}
    for d in world.dialogues.values():
        out[f"dialogue-{d.id}"] = {f"Line {n.id}": f"{n.speaker}: {n.text}" for n in d.nodes}
    for q in world.requests:
        out.setdefault(request_topic(q.module), {})[f"Asked “{_short(q.text, 60)}”"] = q.kind or "waiting to be sorted"
    return out


def part_changes(history: list[WorldVersion], states: list[WorldState]) -> dict[str, list[dict]]:
    """Each part's changes made from other chats, oldest first: the version, the chat it was asked in (None for a
    rollback), its summary, when, and what changed in that part in plain lines. `states` is each version's world."""
    out: dict[str, list[dict]] = {}
    before: dict[str, dict[str, str]] = {}
    for v, world in zip(history, states, strict=True):
        extra = _details(world)
        now = {p["topic"]: _view(p) | extra.get(p["topic"], {}) for p in parts(world, GameModule(), [], None)}
        source = ((v.patch or {}).get("source") or "").split("~")[0] or None
        for t in dict.fromkeys([*before, *now]) if v.version else ():
            lines = _diff(before.get(t), now.get(t))
            if lines and source != t:
                entry = {"version": v.version, "from": source, "summary": v.summary, "at": v.created_at.isoformat()}
                out.setdefault(t, []).append(entry | {"lines": lines})
        before = now
    return out
