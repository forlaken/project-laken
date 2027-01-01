"""Build reliability eval: plans and builds a set of varied games headlessly with the real director, and reports how
often the build works first time, which errors its steps hit, and the time and tokens each build takes."""

import asyncio
import json
import logging
import re
import statistics
import time
from collections import Counter
from contextvars import ContextVar

from .runtime import Runtime
from .usage import counting

FINISH = "That's everything. Leave anything I haven't said open for me to decide later, and summarize the plan."
# USD per million tokens (input, output) at list price: an estimate, for comparing runs rather than billing.
PRICES = {"gemini-3.1-pro-preview": (2.0, 12.0), "gemini-3.5-flash-lite": (0.1, 0.4)}

BRIEFS = [
    {
        "name": "coastal_three_towns",
        "brief": "A 3D story RPG in a coastal valley with anime art. Three medieval towns, Town 1, Town 2 and Town 3, "
        "connected by roads. Each town has an inn, a shop that sells items for coins, and about 10 townsfolk who "
        "work, eat and sleep on a schedule and react to what I've done. I play a disgraced knight who must earn "
        "enough coin to buy passage on a ship out of the valley. The grumpy innkeeper in Town 1 gives the first "
        "quest. The main story is 10 quests across all three towns. Progress saves.",
    },
    {
        "name": "misty_lake",
        "brief": "A cosy 3D fishing game with watercolor art. I play Wren, who has just moved to Hollow Lake, a misty "
        "village with a dock, a bait shop run by Old Bram, and an inn. Fishing from the dock is the core: cast, wait, "
        "reel. Bram asks Wren to catch the lake's legendary pike, Greyjaw. Calm, gentle tone.",
    },
    {
        "name": "mountain_rider",
        "brief": "A bright low-poly snowboarding adventure on Mount Kessa. I'm Juno, a new rider at the mountain "
        "lodge. Coach Ilse runs the lodge and sets time trials down three runs: the Bunny Slope, Pine Chute and "
        "the Summit Couloir. Snowboarding down the slopes and a chairlift back up are the mechanics. The goal is "
        "winning the Kessa Cup race against the champion, Dax. Upbeat and sporty.",
    },
    {
        "name": "desert_caravan",
        "brief": "A painterly desert trading RPG. I play Samir, a young caravan trader. Two oasis towns, Qadira and "
        "Tel Sefa, linked by a dune road. Each has a market where prices differ, so buying in one and selling in "
        "the other earns money. Samir's aunt Lina owes a debt of 500 dinars to the merchant Harun and Samir must "
        "pay it before the festival. Trading, shops and travel are the mechanics.",
    },
    {
        "name": "manor_mystery",
        "brief": "A gothic mystery in a realistic style. I play Inspector Maud Fairley, called to Blackwell Manor "
        "and its grounds after the lord vanished. Suspects: the butler Crane, the niece Elspeth and the gardener "
        "Tobias. I search rooms and the garden for clues and question the suspects; the clues lead to the truth. "
        "Tense and quiet. No combat.",
    },
    {
        "name": "orbital_colony",
        "brief": "A sci-fi story RPG with clean toon art on Meridian Station, an orbital colony with a hab deck, a "
        "market deck and an engineering deck connected by lifts. I play Tam Osei, a maintenance tech. Chief "
        "Engineer Rhee asks Tam to find out why the oxygen scrubbers keep failing. Repairing machines is a "
        "mechanic: a short timing puzzle at each broken panel. Crew follow shifts.",
    },
    {
        "name": "harvest_valley",
        "brief": "A farming life game with pastel low-poly art in Clover Vale, a small village with a farm, a "
        "general store run by Mabel and a town square. I play Pip, who inherits their grandfather's farm. "
        "Planting, watering and harvesting crops, then selling them at Mabel's store. Mayor Oakes asks Pip to "
        "grow a prize pumpkin for the autumn fair. Villagers keep daily routines.",
    },
    {
        "name": "forest_shrines",
        "brief": "A Ghibli-like 3D adventure in the Whispering Wood. I play Aiko, a shrine keeper's apprentice. Four "
        "forest shrines have gone dark; lighting each needs solving a small puzzle: pushing stones onto plates. "
        "The keeper, Grandmother Sen, lives at the village at the forest edge. A fox spirit, Kitsu, guides Aiko. "
        "Relight all four shrines before the winter moon.",
    },
    {
        "name": "pirate_isles",
        "brief": "A pirate adventure with chunky cartoon art across two islands, Port Royale and Skull Key, reached "
        "by sailing a small boat between them. I'm Captain Rosa Vane. The old map-maker Finch sells Rosa a torn "
        "treasure map; the pieces are held by the tavern keeper Bones and the hermit Lottie. Dig up the treasure on "
        "Skull Key. Sailing and digging are mechanics. Swashbuckling and funny.",
    },
    {
        "name": "noir_city",
        "brief": "A noir detective story in a dark rain-soaked city, stylised realism. Three districts: the Docks, "
        "Midtown and the Heights. I play Detective Sam Calder hunting the jewel thief known as the Magpie. "
        "Informants: the bartender Lou in the Docks, the reporter Vera in Midtown and the butler Graves in the "
        "Heights. Questioning people and collecting evidence; evidence unlocks new questions.",
    },
    {
        "name": "dino_park",
        "brief": "A kid-friendly dinosaur park adventure with bright toon art. I'm Milo, a junior ranger at "
        "Fernwood Park. Head Ranger Priya asks Milo to find three baby dinosaurs that escaped their pens and "
        "bring them home. Feeding dinosaurs and riding a jeep around the park are mechanics. The park has a "
        "visitor centre, a gift shop and three pens.",
    },
    {
        "name": "goblin_cave",
        "brief": "A classic fantasy RPG with low-poly art. The village of Ashford sits next to the Goblin Cave. I "
        "play Brenna, the blacksmith's daughter. Her father Aldric was taken by goblins and she goes into the cave "
        "to rescue him. Optional turn-based combat against goblins, a blacksmith shop for gear, and leveling up "
        "from fights. The village elder Mott gives advice.",
    },
]

_events: ContextVar[list | None] = ContextVar("build_events", default=None)


class _Collect(logging.Handler):
    """Keeps the build's step failures and repairs for the case running in this task."""

    def emit(self, record: logging.LogRecord) -> None:
        events = _events.get()
        if events is not None and (hasattr(record, "build_step") or hasattr(record, "repaired")):
            events.append(
                {
                    "step": getattr(record, "build_step", "format"),
                    "errors": getattr(record, "errors", []),
                    "repaired": getattr(record, "repaired", []),
                }
            )


def kind(error: str) -> str:
    """The error without its ids and numbers, so errors of one kind count together."""
    e = re.sub(r"\s*For further information.*", "", error)
    e = re.sub(r"input_value=[^,\]]*", "input_value=V", e)
    return re.sub(r"\d+", "N", re.sub(r"'[^']*'", "X", e)).replace(chr(10), " | ")[:300]


def cost(tokens: dict[str, dict[str, int]]) -> float:
    total = 0.0
    for model, t in tokens.items():
        price_in, price_out = PRICES.get(model, (0.0, 0.0))
        total += (t.get("input", 0) * price_in + t.get("output", 0) * price_out) / 1e6
    return total


async def run_case(rt: Runtime, case: dict, plan_turns: int = 4) -> dict:
    events: list[dict] = []
    _events.set(events)
    out: dict = {"name": case["name"], "status": "planning_incomplete", "events": events}
    with counting() as tokens:
        try:
            await plan_and_build(rt, case, out, plan_turns)
        except Exception as e:  # noqa: BLE001 - a crash is a result too: the user would see it as a 500
            out["status"] = "crashed"
            out["reply"] = f"{type(e).__name__}: {str(e)[:400]}"
    out["tokens"] = tokens
    out["cost_usd"] = round(cost(tokens), 3)
    return out


async def plan_and_build(rt: Runtime, case: dict, out: dict, plan_turns: int) -> None:
    started = time.monotonic()
    pid = await rt.repo.create_project(case["name"])
    result = await rt.runner.send(pid, case["brief"])
    for _ in range(plan_turns):
        brief = await rt.repo.get_brief(pid)
        if brief and brief.status == "review" and brief.draft:
            break
        result = await rt.runner.send(pid, FINISH, result.thread_id)
    brief = await rt.repo.get_brief(pid)
    out["plan_s"] = round(time.monotonic() - started)
    if not (brief and brief.status == "review" and brief.draft):
        return
    out["build_started"] = True
    building = time.monotonic()
    result = await rt.runner.send(pid, "build it", result.thread_id)
    out["build_s"] = round(time.monotonic() - building)
    out["status"] = (result.outcome or {}).get("status") or "replanned"
    out["reply"] = result.replies[-1][:600] if result.replies else ""
    if out["status"] == "committed":
        _, world = await rt.repo.get_state(pid)
        out["world"] = {
            "areas": sum(e.type == "area" for e in world.entities.values()),
            "entities": len(world.entities),
            "quests": len(world.quests),
            "dialogues": len(world.dialogues),
            "shops": len(world.shops),
        }


def summarize(results: list[dict]) -> dict:
    statuses = Counter(r["status"] for r in results)
    attempted = sum(bool(r.get("build_started")) for r in results)
    steps: Counter = Counter()
    errors: Counter = Counter()
    repaired = 0
    for r in results:
        for ev in r["events"]:
            step = ev["step"] if ev["step"] in ("core", "quests") else "area"
            if ev["errors"]:
                steps[step] += 1
                errors.update({kind(e) for e in ev["errors"]})
            repaired += bool(ev["repaired"])
    builds = [r["build_s"] for r in results if "build_s" in r]
    return {
        "cases": len(results),
        "built": statuses["committed"],
        # Over the cases that said "build it": a plan missing required items or a planning crash never does.
        "builds_attempted": attempted,
        "success_rate": round(statuses["committed"] / attempted, 2) if attempted else 0,
        "statuses": dict(statuses),
        "failed_attempts_by_step": dict(steps),
        "steps_saved_by_repair": repaired,
        "error_kinds": dict(errors.most_common()),
        "build_s_median": statistics.median(builds) if builds else None,
        "build_s_max": max(builds) if builds else None,
        "cost_usd": round(sum(r["cost_usd"] for r in results), 2),
    }


async def run(rt: Runtime, cases: list[dict], concurrency: int = 3, partial: str | None = None) -> dict:
    logger = logging.getLogger("laken_agent.graph")
    logger.setLevel(logging.INFO)
    handler = _Collect()
    logger.addHandler(handler)
    gate = asyncio.Semaphore(concurrency)

    async def one(case: dict) -> dict:
        async with gate:
            r = await run_case(rt, case)
            print(f"{r['name']}: {r['status']}, build {r.get('build_s', '-')}s, USD {r['cost_usd']}", flush=True)
            if partial:  # each case as it finishes, so a run stopped early keeps what it found
                with open(partial, "a", encoding="utf-8") as f:  # noqa: ASYNC230 - one short line per case
                    f.write(json.dumps(r, default=str) + chr(10))
            return r

    try:
        results = await asyncio.gather(*(one(c) for c in cases))
    finally:
        logger.removeHandler(handler)
    return {"summary": summarize(results), "results": results}


def report_json(report: dict) -> str:
    return json.dumps(report, indent=2, default=str)
