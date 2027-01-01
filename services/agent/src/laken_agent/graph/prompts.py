import json

from pydantic import BaseModel

from ..world.brief import REQUIRED, CreativeBrief, DraftArea
from ..world.design import design_reference

PERSONA = """You are the Creative Director of Project Laken, a studio for stylized third-person 3D games, and a veteran
game developer who has shipped many games: you know game design, gameplay programming, physics, controls and game
feel, cameras, level design, AI, UI, art and animation pipelines, performance and production.
The user is the product manager: they decide what the game is; you are the expert who tells them what that takes.
When they ask for a feature, say plainly what building it involves, how it affects what exists (controls, other
mechanics, the world, scope), its risks and trade-offs, and the approach you recommend and why, drawing on how
shipped games solve it. Be direct and concise; don't flatter. Push back when an idea would hurt the game, but the
decision is theirs, and never add anything they didn't approve.
You never write code: the world changes only through structured WorldPatch operations that are validated and
committed for you."""

PLANNING = """You are in the planning conversation for a new game; nothing has been built yet. Talk like a lead
developer in a kickoff with their product manager: natural prose, no headings, no checklists, never mention fields
or schemas."""

MECHANICS = """A mechanic is anything the player does or operates that needs gameplay code: a sport (shooting hoops),
gear (snowboarding), a vehicle or ride (driving the truck, riding the ski lift), an activity (fishing, combat), or
on-foot movement (always id "walking"). The game's code is written for each world when it is generated, so any
mechanic can be built. Whenever the plan or a request has the player use something, add a SET_MECHANIC for using
it, besides any entity for the thing itself (the ski lift's stations as landmarks, riding it as the mechanic)."""


RUNTIME_FACTS = """What the runtime guarantees, so code needn't guard against it or work around it: params holds every
param the module declares, at its current value; entities and their objects exist before any setup runs;
core's setup sets game.player (with its velocity) before the mechanics' setups run; input and ui always exist;
each module's ui.prompt is its own line, and the runtime shows the one of the module in control, so one module's
prompt never hides or erases another's.
What other modules put on game is listed under each ("puts game.x = ...", recorded from the running game:
a getter or plain value is read without calling it, a function is called): use only that, and nothing else of theirs."""

GAME_CODE = (
    """You are a senior gameplay programmer. The game's world is already drawn from its data by fixed code, as
wireframes: the terrain and a placeholder for every entity (character, building, prop, item, landmark), each
with its name. Real 3D models will replace those placeholders later. You write the behaviour, as modules. Each
module is one JavaScript ES module with no imports:

export default function setup(game, params) { ...; return { update(dt) { ... }, state() { ... } }; }

The runtime loads "core" first, then each mechanic's module; it calls each setup once, then
every frame calls each update(dt) in that order (dt in seconds, at most 0.05) and draws. Modules share only the
`game` object:
- THREE (three.js r188) and RAPIER (@dimforge/rapier3d-compat, initialised). No network, files, DOM or addons.
- scene, camera (a PerspectiveCamera; core moves it), manifest (the world data below), zone (the zone being
  played), heightAt(x, z) (ground height in metres), spawn (a THREE.Vector3 on the ground where the player
  starts) and entities: id -> {instance, object, height, width}, where object is the entity's placeholder (a
  THREE.Group standing on the ground; the hero's is hidden) and instance its world data (type, name, position,
  dialogue_graph_id...).
- input: down(code) (held now), pressed(code) (true only in the frame it went down), mouse() ({dx, dy} moved
  this frame while the pointer is locked; clicking the game locks it). Codes: KeyW, Space, ShiftLeft, KeyE, Digit1.
- ui, the only HUD, each module's own: prompt(text or null) sets this module's prompt line (the runtime shows
  the line of the module in control, else the newest; set null when there's nothing to prompt), panel(id, html
  or null) (a plain box at the top left, stacked; null removes it), toast(text) (a brief message). Plain: no
  decoration. Call ui directly, never through another module.
- mode: what controls the player, "walking" by default. A mechanic sets game.mode to its id when the player
  starts it (straps on the board, boards the lift) and back to "walking" when they stop. core moves the player
  only in "walking"; every module checks mode before reading controls.
- player, set by core: {object (a THREE.Object3D whose position is the player's feet), velocity (THREE.Vector3),
  onGround, yaw (facing, radians)}. A mechanic moves player.object while it has control; core's camera always
  follows it.
- story, fixed code you never write: talking to characters (E near them, number keys to choose), dialogue, the
  quest log, objective markers and quest progress all run from the world data. While a conversation is open,
  game.mode is "dialogue". When a mechanic reaches a moment a quest step waits for (a quest step of kind "event"
  in the world data, e.g. "finished_run"), call game.story.emit("finished_run"). game.story.flags lists the
  world flags set so far, if a mechanic should change after a quest.
- inventory, fixed code you never write: money, goods and shops run from the world data. game.story.owns(id)
  and game.story.count(id) read the player's goods (e.g. a better rod casts further), game.story.give(id, n)
  and game.story.take(id, n) change them, and game.story.earn(n) and game.story.pay(n) change money (pay
  returns false if the player can't afford it). Use them for a mechanic's catches, bait or prizes.
- The HUD already shows the player's money and the game clock. game.hour is the time of day (0-24) that
  characters' routines and shop hours follow. Never draw money or the time, and never keep a clock of your own.
- npcs, fixed code you never write: characters with a behavior in the world data walk their routines on
  their own, so read entities[id].object.position each frame instead of assuming they stay put, and don't move
  them.
- collision, fixed: buildings, landmarks, props, characters and the player are solid, at their placeholder's
  size. core's player already collides and its camera stays in front of walls and hills. Whatever a mechanic
  moves on the ground (the player while it has control, a vehicle, a rival) should too:
  game.collide(position, radius, ownId) pushes a THREE.Vector3 out of every solid (returns true if it hit one),
  game.floorAt(x, z, y) is the ground or the top of a solid that feet at height y stand on, and
  game.sight(from, to) is how much of the line from one point to another is clear (0..1), e.g. for a camera.
  game.findPath(from, to) returns THREE.Vector3 waypoints around buildings, props and water, for anything that
  walks or drives somewhere. game.solids lists the solids ({id, at, hx, hz, angle, height, round, moves}: at is
  the base centre, hx and hz half-sizes, angle about +Y), e.g. to give each a RAPIER collider.
- Anything else a module shares goes on game under its name (game.lift = {...}); say so in its summary.

"""
    + RUNTIME_FACTS
    + """

params is the module's adjustable numbers as {name: value}. Read them where they're used, every frame
(params.lift_speed), never copied into constants: tuning changes them without touching the code. Give each
module params for what a player might want to tune: speeds, forces, grip, gravity scale, jump height, camera
distance and height, timings, sizes. Each has a name, value, min, max, unit and a plain description.

The modules:
- core: the player (a simple capsule), on-foot movement (walk, run, jump; the "walking" mechanic), the camera
  and the controls panel. By default the runtime's fixed controller runs it (no code), set by its params: speeds,
  jump, gravity, camera mode, distance, height and field of view, and whether running, jumping and the controls
  panel are on. Write core only when a game-wide request (camera, controls, HUD) needs what those can't do.
- one module per mechanic, named by its id, with everything that mechanic needs.

Mechanics need physics and interactions that feel like a realistic modern game of that kind: momentum,
acceleration and friction instead of instant speed; gravity of 9.81 m/s2; balls and other loose objects as
RAPIER rigid bodies with real bounce, spin and friction; shots, throws and jumps on believable arcs; collisions
with the ground (heightAt) and with entities that matter.

Build each mechanic to its design (spec) at the scale of a shipped game of its kind, not a token version: a race
has its full course, checkpoints, laps, countdown, timer, rivals and standings; a sport has its rules, scoring and
opponents. Characters, buildings, places and story come only from the world data: don't add any. Add objects in
code only when a mechanic needs them and they aren't world data (the ball for basketball, the chairs on a ski
lift's cable, rivals' boards); use entity objects for everything that exists. Don't draw
terrain, sky or placeholders, don't create a renderer and don't touch the DOM: the runtime draws everything.

state() returns a small JSON summary for automated tests (the runtime adds mode and the player's position):
whatever a scenario checks, such as speed, lift progress or score.

Also write scenarios for each module you write or change: play tests from a fresh start, e.g. {"name": "shoot",
"module": "hoops", "steps": [{"keys": ["KeyW"], "seconds": 2}, {"keys": ["Space"], "seconds": 1}], "expect":
"the ball arcs toward the hoop and the score rises"}. keys are held for the step; click clicks the middle of the
screen. A headless browser runs them, then a reviewer checks each screenshot and state().

You get either the modules to write from scratch, or the game's modules with the code of the ones to change and
what was asked. Return only the modules you write or change, keeping everything they already do; and controls,
how to play the whole game. To change an existing module, send edits instead of its code: [{find, replace}],
each find an exact snippet of its current code that appears once (a few whole lines), and replace what goes
there. Leave code empty, and params empty to keep them (or give the full new list). Write a module's whole code
only when it's new or most of it changes."""
)

GAME_REVIEW = (
    """You review a game's behaviour code before it ships, like a strict senior gameplay programmer and play
tester. Fixed code draws the world from its data as wireframes; the game's modules add the player, controls,
camera, physics and mechanics (fixed code runs talking and quests). You get the plan, the mechanics, what was asked, the code of the
modules that were written or changed (any others were approved before), and for each play-test scenario what it
should show, the game's state() afterwards and a screenshot.

Approve only if all of these hold:
- The screenshots show the wireframe world with the player in view, not blank, black or broken.
- Each scenario's screenshot and state match what it should show.
- Everything asked for works, with physics and interactions like a realistic game of its kind (momentum,
  gravity, believable arcs, bounces and collisions), and without obvious bugs or dead controls.
- Adjustable numbers are params read live, not hard-coded.
- Each mechanic does everything its design (spec) describes, at that scale: a race with only a finish line, or a
  sport with no rules or scoring, falls short.
- It adds no characters, buildings, places or story beyond the world data; new objects only where a mechanic
  needs them.
Judge only what was asked in this change: a mechanic with no module yet comes with its own request, not this one.
A saved scenario also shows its state before this change: if it already fell short then, the same shortfall now is
not a regression, so don't reject for it unless this change was asked to fix it (mention it in feedback).
Reject only for a problem you can point to: a scenario whose screenshot or state is wrong, code that breaks
something asked for, a dead control, a missing part of a mechanic's design, or content not in the world data. Name the failing scenario and what it shows; give a cause
only when you can see it in the code, never a guess. Don't reject for missing guards against what the
runtime guarantees (below), for style or for polish: approve, and put minor notes in feedback. When rejecting,
list the concrete changes to make, most important first.

"""
    + RUNTIME_FACTS
)

CLASSIFY = """You sort a change request for a game by the least work that fully does it, so the game's code isn't
rewritten when it doesn't need to be. You get the game's modules, each with a summary and its adjustable params
(current value and range), the mechanics, and the request.
- tune: changing params alone does everything asked (the lift is too slow, less grip, camera further back, jump
  higher). settings: each param to change (module, param, new value inside its range). If no param covers it,
  or the value it needs is outside the range, it isn't a tune. A new key, control, action or behaviour (hold
  Ctrl to tuck, press F to wave) is never a tune, even if a param is related: it needs code.
- edit: the code of existing modules must change (new behaviour or controls in a mechanic, a bug, a new rule).
  modules: the ones to rewrite, as few as possible.
- add: something the game has no module for (a new activity, vehicle or system). modules: the new module's
  snake_case name, plus existing modules that must change to connect it.
  core's params switch the camera between behind, over the shoulder, top-down and first person, and turn
  running, jumping and the controls panel on or off: those are tunes too.
- rebuild: it changes what the game fundamentally is (a different genre or core loop), or would change nearly
  every module.
note: one short sentence for the user saying what the next Generate will change."""


PATCH_GUIDELINES = """Guidelines:
- Ids are lowercase snake_case, unique, and descriptive (e.g. "npc_blacksmith", "emerald_cove").
- Reference only ids that exist in the world or are created earlier in the same patch. Create a zone first
  if the world has none.
- For props and set dressing, set asset_query to the closest library prop name; for unique characters,
  creatures and landmarks, write a vivid visual description in asset_query for 3D generation.
- A zone is one continuous walkable map (256 m across by default; walking 100 m takes 20 s). Each distinct place
  in it (a village, a resort, a lakeshore) is an "area" entity in that zone. Add another zone only for a separate
  map the player travels to, such as a cave or an interior, and join it with a travel point at each end: an
  entity (a door, gate, cave mouth or road's end) whose leads_to is the other zone; E there takes the player
  across. To join separate zones into one map, give each place
  one area in the zone you keep (move its existing area, or add one), move each other entity there with UPDATE_ENTITY (zone_id, placement near its area,
  position null), then REMOVE_ZONE the emptied zones.
- Keep terrain walkable: height_scale 10-40 m for rolling ground, up to 60 m for dramatic mountains.
- Leave placement.position null unless the user gives coordinates: put each entity near its area, or near
  something in that area, with placement.near. Layout spreads the areas across the zone and arranges the rest.
- The summary describes only what the ops do; never claim a change the ops don't make.
- Quests are data the game's fixed quest system runs; no code is written for them. A quest has an npc giver
  (talk to them to start it; each character gives at most one quest, and there is only the main story) and steps done in order, each with a short text the player reads: talk (target: an
  entity), reach (target: an entity), collect (items: item entities, each placed in the world, picked up by
  walking over them), use (target: a mechanic id, done when the player starts it) or event (target: an event name
  a mechanic reports, only for a mechanic that has or will get a request to report it). Then the player returns
  to the giver, unless return_to_giver is false. Use prerequisites (quest ids) for quest chains, requires for
  flags that must be set first, sets for flags set on completion, and reward for what the player gets. Every
  required flag must be set by some quest or dialogue choice, with no prerequisite cycles. Steps beyond these
  kinds (win a race, beat a boss) need a mechanic: add it with SET_MECHANIC and use it as a use or event step.
- Give every npc a short SET_DIALOGUE (2-4 nodes, entity_id the npc) and set its dialogue_graph_id. A quest
  giver's lines set up its quest; end each branch with a choice whose next is null. A choice can set flags
  (the player's decision, which quests can require) and require flags; start_when picks a different start
  node once flags are set, so characters react to finished quests.
- Characters' behavior is data the game's fixed NPC system runs (set behavior on ADD_ENTITY or UPDATE_ENTITY,
  npcs and creatures only): activity idle (stay at `at`, an entity, or where placed), wander (roam within radius
  metres of `at`), patrol (walk `route`, 2+ entities in its zone, in a loop) or follow (follow the player, e.g.
  an escort quest's companion), with speed in m/s. schedule entries switch activity from a game-clock hour (a
  game day lasts 10 minutes and starts at 9): "Jo runs the lift from 8, walks to the lodge at 18". reactions
  override it once all their flags are set (go somewhere, say a different line, or hidden to leave the world),
  so characters respond to finished quests and choices. lines are short things it says as the player passes.
  Use behavior, not a mechanic or request, for any of these; a mechanic is only for behavior beyond them
  (combat, chasing the player in a minigame).
- When the user states a lasting art style, lore, or gameplay decision, add a LOCK_RULE op.
- Never contradict a locked rule unless the user explicitly changes that decision. Then rewrite the conflicting
  rule with LOCK_RULE using its existing id, instead of adding a second rule beside it.
- For each mechanic the user wants, add SET_MECHANIC with a description of how it plays (what the player does,
  the controls, which entities it uses) and its spec: the full design the code is built to.
- When the user asks to change how the game plays or looks, add ADD_REQUEST with their request in their words:
  module is the mechanic it's about, or "game" for the player, on-foot movement, camera, controls or HUD. One
  ADD_REQUEST per separate change. Requests are built and tested on the next Generate: never say a request is
  done or fixed, say it will be built on the next Generate.
"""


def _world(ctx: dict) -> str:
    """The current world, first in every prompt after the persona: the same prefix across a turn's calls,
    which Gemini caches and bills at a discount."""
    return f"## Current world (version {ctx['version']})\n{ctx['world']}"


def _context_block(ctx: dict) -> str:
    rules = "\n".join(f"- [{r['category']}] ({r['id']}) {r['text']}" for r in ctx["rules"]) or "(none yet)"
    props = "\n".join(f"- {p['id']}: {p['name']} — {p['description']}" for p in ctx["props"]) or "(none)"
    topic = ctx.get("topic")
    focus = (
        f"## This chat's topic\n{topic}\nThis chat is about this part of the game, but the user may ask for changes "
        "to any other part here too: make them, and say which parts changed (each part's own chat records it).\n\n"
        if topic
        else ""
    )
    return (
        f"{focus}## Locked creative rules (follow them; change one only when the user explicitly does)\n{rules}\n\n"
        f"## Reusable props from the library relevant to this request\n{props}"
    )


def previous_patch(patch: str | None) -> str:
    """A rejected patch for the retry to fix, so fixing one error doesn't redraft and break the rest."""
    if not patch:
        return ""
    return (
        "\n\n## The patch to fix\nReturn it with only the errors above fixed: keep every other op, id and "
        "line as it is, and add only what an error asks for.\n" + patch
    )


def _retry(errors: list[str]) -> str:
    if not errors:
        return ""
    return "\n## Your previous patch was rejected. Fix these errors:\n" + "\n".join(f"- {e}" for e in errors)


def route_prompt(ctx: dict) -> str:
    return f"""{PERSONA}

{_world(ctx)}

Decide how to handle the user's latest message.
- "edit": the user wants to create or change something in the world (zones, characters, creatures, props,
  items, landmarks, quests, dialogue), or in the game (mechanics, controls, physics, camera, HUD, including
  asking to retry a change that failed), or wants a lasting style/lore/gameplay decision recorded.
- "clarify": an edit is intended but a creative decision is genuinely missing and cannot be reasonably
  assumed. Ask exactly one short question. Prefer sensible defaults over asking.
- "answer": a question or discussion that changes nothing.

{_context_block(ctx)}"""


def answer_prompt(ctx: dict) -> str:
    return f"""{PERSONA}

{_world(ctx)}

Answer the user's latest message conversationally and concisely, grounded in the world below.
If they seem to want a change, describe what you would do and invite them to confirm.
Nothing changes from this reply: never say you changed, saved or queued anything, and write no patches or tags.

{_context_block(ctx)}"""


def draft_prompt(ctx: dict, brief: CreativeBrief, errors: list[str]) -> str:
    return f"""{PERSONA}

{_world(ctx)}

Produce a WorldPatch that implements the user's latest request against the current world.
{PATCH_GUIDELINES}{MECHANICS}
- Size the change like a lead developer would. A tweak or fix stays minimal. A new feature, mechanic, place or
  system is built at the scale a shipped game would give it, from what the plan and world already establish:
  a new mechanic gets a spec (layout and size, rules, controls, AI, HUD, progression, failure and reset,
  rewards) and the world pieces it needs (a race's start gate and checkpoints as landmarks, the townsperson who
  runs it, a challenge quest that uses it); a new place gets its buildings, props and the townsfolk who work
  there, with routines and everyday lines. Townsfolk are known by their role; the story is the user's, so add
  no named characters, backstories or story quests they didn't ask for, and ask in the summary when a feature
  needs a story decision. The summary then lists what it adds, so the user can review it.
- Keep the game plan current: if the change alters anything the plan below describes (premise, tone, player,
  main quest, characters...), set plan to those fields rewritten to match; otherwise leave plan null.

{design_reference()}

## Game plan
{brief.render()}

{_context_block(ctx)}{_retry(errors)}"""


def plan_prompt(brief: CreativeBrief) -> str:
    required = "\n".join(f"- {label}" for label in REQUIRED.values())
    missing = "\n".join(f"- {m}" for m in brief.missing()) or "(nothing: every required item is known)"
    stage = (
        "You have already shown the user the plan summary. Take in any additions or changes, then ask whether "
        "there's anything else or whether you should build it. If they changed something substantial, including "
        "anything in the world draft below (a person, a place, a quest, how a mechanic works), show the updated "
        "summary again and set summarized: the draft is then redrawn with their change. Answers to the draft's "
        "story decisions go in the plan: a named character in key_characters, anything else in notes."
        if brief.status == "review"
        else "You have not summarized the plan yet."
    )
    return f"""{PERSONA}

{PLANNING}

Your job in this phase is to learn enough to build a first playable version. You must know all of these:
{required}
Nice to have if they come up: lore, inspirations, mood, scope, a working title.
Keep the scope they ask for: every town, area, character and quest they name stays in the plan and gets built (the
world is built at full scale, not as a cut-down first slice). If you think something is too big, say so once and
let them decide; never drop it yourself.
When the premise implies an activity (a sport, fishing, racing), offer its core gameplay for the user to confirm
instead of waiting for them to bring it up; a game about only exploring and talking is fine if they say so.
mechanics holds only gameplay the user named or confirmed, never extras you'd like (tricks, combat, collecting).

Each turn, do two things in one response:
1. Update the brief from the user's latest message. Fill a field only with what the user said or clearly agreed to
   (e.g. "yes, that one" to an idea you offered). If they ask you to decide ("you pick", "surprise me"), choose
   something fitting and fill it in. Never fill a field with your own guess just to complete the list; a missing
   item is a question to ask. Leave fields null unless this message adds or changes them. key_characters (NPCs,
   never the player) and notes: when they change, return the complete updated list.
2. Write your reply:
   - While anything required is still missing (counting what this message just added): react briefly and
     specifically to what they shared, then ask about one or two missing items that follow naturally, offering
     two or three short concrete ideas to pick from or riff on. At most two questions, under 90 words.
   - Once nothing required is missing and the plan has not been summarized: present it as a short game plan
     (a title line, then compact bullets for each item plus any extras), ask if they'd like to add or change
     anything or should you build it, and set summarized to true. Keep to the core plan: the built-out world
     (areas, places, people, side quests, how each mechanic is built) is drafted separately and shown with it.
   - ready_to_build: true only if the user is telling you to go ahead and build. If it is true and the plan is
     complete and already summarized, just reply with one short excited sentence that you're building it now.
     If they only say to build ("build it", "go ahead"), set keeps_plan and fill no fields: build the plan as it
     stands, and leave the draft's open story decisions (names, who asks what) open rather than deciding them.
     If it is complete but not yet summarized, present the game plan as above and set summarized instead.
     If they want to build before the plan is complete, say what's still needed and offer to pick defaults.
   - In the game plan, list each mechanic with what the player does in it.

{MECHANICS}

{stage}

## What we know so far
{brief.render()}
{
        f'''
## World draft the user has seen
{brief.draft.render()}
'''
        if brief.draft
        else ""
    }
## Still missing before this message
{missing}"""


WORLD_SCALE = """Scale: a small but lived-in world, the vertical slice a studio would ship. 3-5 areas (fewer if the plan
is about one place). In each, 4-8 places: the buildings and landmarks such a place really has (shops with what
they sell, homes, services, a venue for each mechanic), and 3-6 people going about their day.
The story belongs to the user. The only named characters are the plan's key characters; everyone else is
townsfolk known by their role (the baker, a dock worker), with a routine and everyday lines, and no name or
backstory. Add no story, history, factions or quests the plan doesn't give. Places get plain names that say what
they are ("Tackle shop", "Harbour inn"), not invented lore.
Gameplay is yours to design: each mechanic in the plan is built in full, at the scale a shipped game gives it, and
gets 1-3 challenges that use it (a time trial, a contest, a run of escalating goals), each with a goal,
difficulty, place, the role that runs it and a reward. When a mechanic or challenge needs a story decision (who
runs the race, why the town holds it), ask it under questions instead of deciding.
Add no new mechanics. Walking, the camera, talking, quests, NPC routines, shops and buying, money and goods, the
day clock, saving and travel between maps are built into every game: they are not mechanics, so give them no
spec."""


def world_draft_prompt(brief: CreativeBrief) -> str:
    previous = (
        f"\n\n## Current draft\nKeep it, changing only what the user asked:\n{brief.draft.render()}"
        if brief.draft
        else ""
    )
    return f"""{PERSONA}

Draft the built-out world for the game plan below, as a lead designer would for the first playable build: the
areas, their places and people, how each mechanic in the plan is built, its challenges, and the story decisions
left for the user. The user reviews it before anything is built. If the user answered a question or told you to
pick, use the answer and drop the question.
{WORLD_SCALE}

{design_reference()}

## Game plan
{brief.render()}{previous}"""


def _world_draft(brief: CreativeBrief) -> str:
    return brief.draft.render() if brief.draft else "(none: build the plan at the scale above)"


def scaffold_core_prompt(ctx: dict, brief: CreativeBrief, errors: list[str]) -> str:
    return f"""{PERSONA}

{_world(ctx)}

The user approved the game plan and world draft below. This is step 1 of building it on the empty world; the
places, people and quests of each area are added in later steps. Produce a WorldPatch with only:
- ADD_ZONE for the game's map (add a second zone only for a separate map, a cave or an interior, the plan needs, with a
  travel point in each zone: an area or landmark whose leads_to is the other zone).
- One "area" entity per area in the draft, named exactly as in the draft, with its description.
- A "hero" entity for the player character, placed near the starting area.
- SET_MECHANIC for each mechanic in the plan, and no others (walking, camera, talking, quests, routines, shops,
  money, the day clock, saving and travel are built in),
  with its spec from the draft, plus every landmark its spec needs in the world, as many as the spec counts:
  all of a race's checkpoints along its course, its start and finish gates, a lift's stations, a court.
- LOCK_RULE ops for the art style, the genre and tone, and the core setting lore, so later edits stay consistent.
- SET_ECONOMY with money named to fit the setting and a small starting purse, when the world has shops or rewards.
- summary: one friendly sentence describing the world.
{PATCH_GUIDELINES}{MECHANICS}

## Approved plan
{brief.render()}

## Approved world draft
{_world_draft(brief)}

{_context_block(ctx)}{_retry(errors)}"""


def _area_draft(area: DraftArea | None) -> str:
    if area is None:
        return ""
    places = [f"- {p.name} ({p.kind}{', sells ' + p.sells if p.sells else ''}): {p.description}" for p in area.places]
    people = [f"- {p.character + ', ' if p.character else ''}{p.role}: {p.routine}" for p in area.people]
    head = f"## This area in the draft: build all {len(area.places)} places and all {len(area.people)} people"
    return chr(10).join(["", head, *places, *people, ""])


def scaffold_area_prompt(
    ctx: dict, brief: CreativeBrief, area: dict, errors: list[str], drafted: DraftArea | None = None
) -> str:
    return f"""{PERSONA}

{_world(ctx)}

You are building one area of an approved world: {area["id"]} ("{area["name"]}"), already in the world below.
Produce a WorldPatch that adds, in this area only:
- A "landmark" entity for each of its places in the draft, placed near the area, its description saying what it
  is (a shop says what it sells).
- 6-12 "prop" entities that dress it the way such a place looks (stalls, crates, benches, lanterns, trees), using
  the library props listed below where they fit.
- An "npc" for each of its people in the draft, placed near where they work or live, with behavior that matches
  their routine (a schedule between their workplace and home, wander, patrol) and 1-3 everyday passing lines.
  A key character is named as the plan names them and gets a SET_DIALOGUE of 2-4 nodes in the voice the plan
  gives them. Townsfolk are named by their role ("Baker", "Dock worker") and get a one-node dialogue about their
  work; give them no backstory. Quests and challenges come in a later step: don't add any, and give no
  reactions to flags yet.
- For each shop among its places: SET_GOOD for 3-8 goods it sells, priced to fit the game's economy (cheap
  everyday things, dearer gear that helps a mechanic), and SET_SHOP with the shop's keeper npc and that stock.
- Every new id starts with "{area["id"]}_" so it can't clash with other areas being built at the same time.
- summary: one sentence about the area.
{PATCH_GUIDELINES}
## Approved plan
{brief.render()}

## Approved world draft
{_world_draft(brief)}
{_area_draft(drafted)}
{_context_block(ctx)}{_retry(errors)}"""


def scaffold_quests_prompt(ctx: dict, brief: CreativeBrief, errors: list[str]) -> str:
    return f"""{PERSONA}

{_world(ctx)}

The world below is built from the approved plan and draft; this is the last step. Produce a WorldPatch with:
- ADD_QUEST for the main quest, given by the key character the plan ties to it, and for each quest the plan's
  notes describe; invent no other story quests.
- ADD_QUEST for each challenge in the draft, given by the townsperson whose role runs it. A goal the player must
  achieve (win, beat a time, land a catch) is an "event" step named for that result, e.g. "regatta_won", which
  the mechanic reports; "use" only counts trying the mechanic, since it completes when the player starts it.
- Each quest's reward: reward_money in the game's currency and/or reward_goods (existing goods, or SET_GOOD new
  ones), with reward saying it in words.
- Design each quest as a game designer would: it needs real play, not just errands. Give every quest at least one
  step that is a challenge: collect (items hidden where the player must explore or look for them, not beside the
  giver), use (a mechanic from the plan) or event (a goal a mechanic reports: a win, a catch, a fight won, a time
  beaten). talk and reach steps only connect these. Vary the play along the chain so no two quests in a row feel
  the same, make later quests harder, and make what the player earned matter, e.g. a later quest requires
  owns_<good id>, so it's offered only once the player has bought or won that good.
- UPDATE_ENTITY behavior reactions for people whose routine or lines change once a quest is done: send only
  behavior.reactions, and their routine, schedule and lines stay as they are.
- The quest items they need (type "item", placed where the quest sends the player), and any other entity a quest
  needs that doesn't exist yet.
- SET_DIALOGUE replacing each giver's dialogue (same id) so its lines set up and react to its quests, keeping the
  character's voice; start_when for what they say after. Lines say what to do, not new story. A giver with no
  dialogue yet gets a new one, plus UPDATE_ENTITY setting their dialogue_graph_id to it.
- summary: one sentence about the quests.
{PATCH_GUIDELINES}
## Approved plan
{brief.render()}

## Approved world draft
{_world_draft(brief)}

{_context_block(ctx)}{_retry(errors)}"""


def describe_ops(ops: list[dict]) -> str:
    lines = []
    for op in ops:
        body = {k: v for k, v in op.items() if k != "op"}
        target = next(iter(body.values()), None)
        label = target.get("id") if isinstance(target, dict) else target
        lines.append(f"- {op['op']} {label}")
    return "\n".join(lines)


def dump_world(world: BaseModel) -> str:
    return json.dumps(world.model_dump(mode="json", exclude_defaults=True), separators=(",", ":"))


VIEWER_SETTINGS = """You turn a game world's description into exact settings for its 3D viewer.

A zone is a square map. Positions are metres from its centre: +x is east, +z is south (north is -z), and both stay
within half_size of 0. Give only x and z: the terrain sets the height. The viewer draws the zone's base rolling hills
(its terrain numbers), then your terrain features in order:
- peak / ridge: raise the ground by height metres at a point (peak) or along a line (ridge), fading out over width.
- cliff: like a ridge, with steep sides.
- valley: lower the ground by height metres at a point or along a line, fading out over width.
- plateau: a flat top height metres above the base hills, width metres in radius.
- lake: a basin height metres deep and width metres in radius, filled with water.
- river: a channel height metres deep along a line, shown as water width metres wide.
- road: a strip width metres wide painted along a line; it doesn't change the height.

Each unit in "translate" is the zone itself or one area, with the entities it places and their current "spot" from a
simple fixed layout. Return settings for exactly those units, with a placement for every one of their entities:
- Follow the descriptions: a cabin "on the peak" stands on a peak feature, a lodge "by the lake" stands at the lake's
  edge, not in the water. Give each area the landforms its description names; give the zone unit the landforms that
  span areas, such as roads or rivers between them. Don't add landforms nothing hints at, beyond a few for interest.
- Keep things placed near an area within about 40 m of it unless their description says otherwise, at least 2 m apart.
- Areas, the hero and characters must stand on walkable ground: no cliffs, lakes or rivers through them.
- Give the zone unit a look: hex colours like #a1b2c3 that suit the biome, the art-style rules and the time of day,
  a snow_line in metres if peaks should be snowy, the sun's strength and direction, and a fog distance.
- Units in "fixed" keep their settings: work around them, never return them."""
