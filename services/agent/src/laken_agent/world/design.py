"""What a shipped game gives each common kind of mechanic: the director starts a mechanic's spec from its family."""

FAMILIES: dict[str, str] = {
    "race": "A 0.6-1.5 km course routed through the world's areas and terrain, start and finish gates, 8-15 checkpoints "
    "with a reset to the last one, 1-3 laps, a 3-2-1 countdown, a timer and split times, 3-5 AI rivals with "
    "different skill that follow the racing line and rubber-band a little, a position and lap readout, a results "
    "screen, a saved best time per course, medal or par times, a reward and a replay prompt.",
    "sport": "A field or court at real proportions, the rules of the sport simplified to what's fun, scoring and a "
    "scoreboard, a match flow (kick-off, periods, end, win and lose), 1-3 AI opponents or teammates with simple "
    "tactics, aiming or timing with clear feedback, difficulty that rises over matches, and rewards.",
    "fishing": "Several spots (dock, shore, boat) with different catches, cast with aim and power, a wait with a bite "
    "cue, a reel phase with line tension that can snap, 8-15 species with rarity, size and time-of-day or weather "
    "preferences, a catch log, a record size per species, selling or cooking catches, and better rods or bait.",
    "combat encounter": "Enemies with 2-4 attack patterns and telegraphs, player attack, dodge or block with "
    "stamina, health and damage numbers, hit feedback (knockback, flash, sound), enemy groups that take turns "
    "attacking, a lose state that respawns at a checkpoint, loot and experience, and encounter difficulty by area.",
    "shop": "A shopkeeper at a counter with opening hours, a stock list with prices fitting the economy, buy and sell "
    "with a confirmation, prices that move a little with supply or reputation, restocks over game days, and items "
    "that unlock or improve something the player does.",
    "crafting": "Gatherable materials placed by biome, 10-20 recipes unlocked by progress or found, a station per "
    "recipe group (forge, kitchen, workbench), clear inputs and outputs, crafted gear or consumables that matter "
    "to other mechanics, and a recipe book.",
    "platforming challenge": "A route of jumps, moving and crumbling platforms and hazards that teaches one idea, "
    "then twists it, then tests it; checkpoints, a timer and collectibles off the main line, a reward at the end.",
    "stealth": "Guards with patrol routes, vision cones and hearing, alert stages (suspicious, searching, alarmed) "
    "with visible indicators, hiding spots and shadows, distractions, a fail state that resets the section, and "
    "a score for staying unseen.",
    "puzzle": "3-8 rooms or devices that each teach one rule and then combine rules, clear feedback when a part is "
    "right, a hint after a while, a reset, and a reward or a door that opens.",
    "collection": "15-40 collectibles spread across every area, some in plain sight and some behind a skill or a "
    "mechanic, a counter and a map hint, milestone rewards, and a final reward for all of them.",
    "vehicle or riding": "Acceleration, top speed, turning and drift tuned to the terrain, a mount and dismount spot, "
    "camera that pulls back with speed, collisions that slow rather than stop, and routes or jumps built for it.",
}


def design_reference() -> str:
    lines = "\n".join(f"- {name}: {text}" for name, text in FAMILIES.items())
    return (
        "## What a shipped game gives each kind of mechanic\nStart a mechanic's spec from the closest kind, size it "
        "to this world and combine kinds where it fits; for anything else, design it to the same standard.\n" + lines
    )
