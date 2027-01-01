"""What the world says about each entity, worked out from references both ways: where it is, the quests it's in,
and what it says when the player talks to it. Derived on every read; nothing here is stored."""

from .schema import Entity, WorldState

CAST = ("hero", "npc", "creature", "item")


def area_of(world: WorldState, e: Entity) -> Entity | None:
    """The area an entity is in: up its placement chain, or where its routine keeps it."""
    seen, cur = set(), e
    while cur and cur.id not in seen:
        seen.add(cur.id)
        if cur.type == "area" and cur is not e:
            return cur
        nxt = cur.placement.near or (cur.behavior.at if cur.behavior else None)
        cur = world.entities.get(nxt) if nxt else None
    return None


def display_names(world: WorldState) -> dict[str, str]:
    """Names as the studio shows them: ones several entities share get their area, e.g. 'Innkeeper (Town 3)'."""
    count: dict[str, int] = {}
    for e in world.entities.values():
        count[e.name.lower()] = count.get(e.name.lower(), 0) + 1
    out = {}
    for e in world.entities.values():
        area = area_of(world, e) if count[e.name.lower()] > 1 else None
        out[e.id] = f"{e.name} ({area.name})" if area else e.name
    return out


def where(world: WorldState, e: Entity, names: dict[str, str], position: list[float] | None) -> dict:
    zone = world.zones.get(e.zone_id)
    area = area_of(world, e)
    near = e.placement.near or (e.behavior.at if e.behavior else None)
    return {
        "zone": zone.name if zone else e.zone_id,
        "map": e.zone_id,
        "area": area.name if area else None,
        "near": names.get(near) if near and (not area or near != area.id) else None,
        "position": [round(position[0]), round(position[2])] if position else None,
    }


def _setters(world: WorldState) -> dict[str, list]:
    """Each flag and the quests that set it."""
    out: dict[str, list] = {}
    for q in world.quests.values():
        for f in q.sets:
            out.setdefault(f, []).append(q)
    return out


def _doing(r, names: dict[str, str]) -> str:
    """A reaction as the studio says it, e.g. 'wanders around Cliffside Inn'."""
    if r.hidden:
        return "leaves: gone from the world"
    place = names.get(r.at, r.at) if r.at else None
    doing = {
        "idle": f"stays at {place}" if place else "stays where they are",
        "wander": f"wanders around {place}" if place else "wanders about",
        "patrol": "walks a route past " + ", ".join(names.get(i, i) for i in r.route),
        "follow": "follows the player",
    }[r.activity]
    return doing + (f" and says “{r.line}” in passing" if r.line else "")


def involvement(world: WorldState, eid: str) -> list[dict]:
    """Each quest this entity is in, with what it does there in plain words: gives it, is a step's goal, or
    changes once it's done (what it says after, where it goes)."""
    e, names, setters = world.entities.get(eid), display_names(world), _setters(world)
    them = "them" if e and e.type in ("hero", "npc", "creature") else "it"
    parts: dict[str, list[str]] = {}

    def say(qid: str, text: str) -> None:
        if text not in parts.setdefault(qid, []):
            parts[qid].append(text)

    for q in world.quests.values():
        if q.giver == eid:
            hero = e and e.type == "hero"
            say(
                q.id,
                "Gives this quest: it starts on its own once it's open"
                if hero
                else f"Gives this quest: the player gets it by talking to {them}",
            )
        for i, s in enumerate(q.plan(), 1):
            step = f"Step {i}" + (f" “{s.text}”" if s.text else "")
            verb = {"talk": f"the player talks to {them}", "reach": f"the player goes to {them}"}.get(s.kind)
            if s.target == eid and verb:
                say(q.id, f"{step}: {verb}")
            if eid in s.items:
                say(q.id, f"{step}: the player picks {them} up")

    def after(requires: list[str], what: str) -> None:
        # every flag is needed; any one quest that sets a flag is enough for that flag
        need = {f: " or ".join(q.title for q in setters.get(f, [])) or f"‘{f}’ is set" for f in requires}
        for f in requires:
            for q in setters.get(f, []):
                rest = [need[g] for g in requires if g != f]
                say(q.id, f"Once it's done{' (and ' + ', '.join(rest) + ')' if rest else ''}: {what}")

    d = world.dialogues.get(e.dialogue_graph_id or "") if e else None
    if d:
        texts = {n.id: n.text for n in d.nodes}
        for sw in d.start_when:
            if sw.node in texts:
                after(sw.requires, f"says “{texts[sw.node]}”")
    if e and e.behavior:
        for r in e.behavior.reactions:
            after(r.requires, _doing(r, names))
    return [{"topic": f"quest-{qid}", "title": world.quests[qid].title, "parts": ps} for qid, ps in parts.items()]


def talk_order(world: WorldState, e: Entity) -> list[list[str]]:
    """What the entity says when the player talks to it, first match first: story lines, quest offers, the rest."""
    out = []
    d = world.dialogues.get(e.dialogue_graph_id or "")
    setters = _setters(world)
    if d:
        nodes = {n.id: n for n in d.nodes}
        for sw in d.start_when:
            after = [q.title for f in sw.requires for q in setters.get(f, [])] or sw.requires
            if sw.node in nodes:
                out.append([f"After {', '.join(after)}", nodes[sw.node].text])
    for q in world.quests.values():
        if q.giver == e.id:
            out.append(["Quest offer", q.title])
    if d and d.start_node in {n.id for n in d.nodes}:
        out.append(["Otherwise", next(n.text for n in d.nodes if n.id == d.start_node)])
    if e.behavior and e.behavior.lines:
        out.append(["In passing", " · ".join(e.behavior.lines)])
    return out


def story_order(world: WorldState) -> list[str]:
    """Quest ids in story order: each after the quests it needs (its prerequisites, and the quests that set the
    flags it requires); otherwise in the order they were written."""
    setters = _setters(world)
    needs = {
        q.id: [p for p in q.prerequisites if p in world.quests]
        + [s.id for f in q.requires for s in setters.get(f, []) if s.id != q.id]
        for q in world.quests.values()
    }
    out: list[str] = []

    def visit(qid: str, path: frozenset) -> None:
        if qid in out or qid in path:
            return
        for n in needs[qid]:
            visit(n, path | {qid})
        out.append(qid)

    for qid in world.quests:
        visit(qid, frozenset())
    return out


def storyboard(world: WorldState) -> dict:
    """The main story as the studio draws it: chapters in order, each with its quest cards in story order, the
    quests in no chapter, and what breaks the current rules (a character giving more than one quest)."""
    names, setters, order = display_names(world), _setters(world), story_order(world)

    def card(qid: str) -> dict:
        q = world.quests[qid]
        giver = world.entities.get(q.giver)
        area = area_of(world, giver) if giver else None
        after = [world.quests[p].title for p in q.prerequisites if p in world.quests]
        after += [s.title for f in q.requires for s in setters.get(f, []) if s.id != q.id]
        people = [q.giver] + [
            s.target
            for s in q.plan()
            if s.target in world.entities and world.entities[s.target].type in ("npc", "creature")
        ]
        return {
            "topic": f"quest-{qid}",
            "title": q.title,
            "giver": names.get(q.giver, q.giver),
            "area": area.name if area else None,
            "after": list(dict.fromkeys(after)),
            "cast": list(dict.fromkeys(names.get(p, p) for p in people)),
            "steps": [s.text or s.kind for s in q.plan()],
        }

    placed = {qid for c in world.chapters for qid in c.quests}
    given: dict[str, list[str]] = {}
    for q in world.quests.values():
        given.setdefault(q.giver, []).append(q.title)
    return {
        "chapters": [
            {"id": c.id, "name": c.name, "quests": [card(q) for q in order if q in c.quests]} for c in world.chapters
        ],
        "loose": [card(q) for q in order if q not in placed],
        "warnings": [
            f"{names.get(g, g)} gives {len(t)} quests ({', '.join(t)}); for now each character gives one"
            for g, t in given.items()
            if len(t) > 1
        ],
    }
