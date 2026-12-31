"""Game-building stage of a generation job: Gemini writes the game as modules, and changes ship only after review.

The viewer's fixed code draws exactly the world data as wireframes (apps/viewer/src/runtime.ts). The writer
(Gemini 4 Neon) writes the behaviour as modules: "core" (player, on-foot movement, camera), one per mechanic,
while talking and quests are fixed code (apps/viewer/src/story.ts) run from the world data. Each module declares params, its adjustable numbers, which the code reads
live. Every change must pass, in order:

1. the play test: `node apps/viewer/playtest.mjs` runs scenarios in headless Chrome and reports errors, a failed
   start or a frozen page;
2. the review: a second model (Gemini 3.1 Pro) reads the modules that changed, the requests and each scenario's
   screenshot and game state, and approves them or says what to fix, like a code reviewer.

The approved game is carried into later manifests. A later Generate does the least work each new request needs,
by its kind (changes.py): a tune sets params and is only play-tested; an edit rewrites the modules it names; an
add writes a new module; a rebuild writes everything again. A mechanic removed from the world drops its module.
A request that never passes is recorded in `failed` and the previous modules stay.
"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any

from langchain_core.exceptions import ModelRefusalError, OutputParserException
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field, ValidationError

from .changes import CORE, classify, index, module_of
from .graph import prompts
from .graph.structured import structured
from .manifest import GameModule, Module, Param, Scenario, WorldManifest
from .node import NodeError, run_node
from .usage import counting
from .world.schema import GAME, Mechanic, Request

MAX_ATTEMPTS = 2
CONTRACT = 3  # the apps/viewer/src/runtime.ts contract; games written for another are rebuilt
PLAYTEST_SECONDS = 300
MAX_SCENARIOS = 8  # per play test, plus an idle one
PER_MODULE = 2  # scenarios kept for each module
FIRST_BUILD = "the game as planned"

# The fixed default core (apps/viewer/src/walking.ts): a tune changes these; Neon writes a core only for what they can't do
CORE_PARAMS = [
    Param(name="walk_speed", value=4.5, min=1, max=12, unit="m/s", description="walking speed on foot"),
    Param(name="run_speed", value=9, min=2, max=20, unit="m/s", description="speed while holding Shift"),
    Param(name="jump_speed", value=6, min=2, max=15, unit="m/s", description="how high a jump goes"),
    Param(name="gravity", value=20, min=5, max=40, unit="m/s2", description="how fast the player falls"),
    Param(name="turn_speed", value=2, min=0.5, max=6, unit="rad/s", description="arrow-key turning speed"),
    Param(name="mouse_sensitivity", value=1, min=0.2, max=4, description="how far the mouse turns the view"),
    Param(
        name="camera_mode",
        value=0,
        min=0,
        max=3,
        description="0 behind the player, 1 over the shoulder, 2 top-down, 3 first person",
    ),
    Param(name="camera_distance", value=7, min=2, max=25, unit="m", description="how far the camera sits"),
    Param(name="camera_height", value=1.9, min=0.5, max=6, unit="m", description="height the camera aims at"),
    Param(name="field_of_view", value=60, min=35, max=100, unit="degrees", description="how wide the view is"),
    Param(name="can_run", value=1, min=0, max=1, description="1 lets Shift run, 0 turns running off"),
    Param(name="can_jump", value=1, min=0, max=1, description="1 lets Space jump, 0 turns jumping off"),
    Param(name="show_controls", value=1, min=0, max=1, description="1 shows the controls panel, 0 hides it"),
]
FIXED_CORE_NOTE = (
    "## core is the fixed default\nThe runtime's own controller runs core: the player capsule, walking, running and "
    "jumping on the terrain, the camera (behind, over the shoulder, top-down or first person) and the controls "
    "panel, all set by its settings above. It sets game.player = {object, velocity, onGround, yaw} and moves the "
    "camera every frame. Leave core out of your answer unless a request needs what those settings can't do; a core "
    "you write replaces the whole controller, so it must then do all of that itself.\n\n"
)


def fixed_core() -> Module:
    """The default player, camera and controls the runtime runs when core has no code."""
    return Module(
        name=CORE,
        summary="Fixed default player, on-foot movement, camera and controls panel, run by the runtime",
        code="",
        params=[p.model_copy() for p in CORE_PARAMS],
        exposes={"player": "{object, velocity, onGround, yaw}"},
    )


log = logging.getLogger(__name__)


class Edit(BaseModel):
    find: str = Field(description="An exact snippet of the module's current code that appears once")
    replace: str = Field(description="What goes in its place")


class ModuleDraft(BaseModel):
    name: str = Field(description='"core", "dialogue", or the mechanic\'s id')
    summary: str = Field(default="", description="What it does, and what it puts on `game`; empty keeps it")
    code: str = Field(default="", description="The whole ES module (setup(game, params)); empty when sending edits")
    edits: list[Edit] = Field(default=[], description="Changes to an existing module's current code, instead of code")
    params: list[Param] = Field(default=[], description="Its adjustable numbers, read live; empty keeps them")


class GameDraft(BaseModel):
    """The writer's draft: only the modules it writes or changes."""

    modules: list[ModuleDraft]
    controls: str = Field(description="How to play the whole game, e.g. 'WASD move, mouse look, E talk'")
    scenarios: list[Scenario] = Field(default=[], description="Play tests for the modules written or changed")


class Review(BaseModel):
    """The reviewer's verdict on a draft that passed the play test."""

    approved: bool = Field(description="True only if the game is sensible, playable and does what was asked")
    feedback: str = Field(default="", description="Specific changes the writer must make; empty when approved")


def mechanic_key(m: Mechanic) -> str:
    return f"mechanic: {m.id}"


def _ask(m: Mechanic) -> str:
    spec = f" Design to build in full: {m.spec}" if m.spec else ""
    return f"the mechanic {m.name} ({m.id}), module {module_of(m.id)}: {m.description}{spec}"


def _request_ask(r: Request) -> str:
    return f"{r.text} (about {r.module}; modules {', '.join(r.modules) or module_of(r.module)})"


def _resolved(d: ModuleDraft, current: Module | ModuleDraft | None) -> tuple[ModuleDraft, str]:
    """`d` as a whole module: its edits applied to the current code, and summary and params kept if left empty."""
    code = d.code
    if not code:
        if current is None or not d.edits:
            return d, f"module {d.name} needs its whole code" + ("" if current is None else " or edits")
        code = current.code
        for i, e in enumerate(d.edits, 1):
            if (n := code.count(e.find)) != 1:
                where = "isn't in" if n == 0 else f"appears {n} times in"
                return (
                    d,
                    f"edit {i} of {d.name}: its find text {where} the current code; quote it exactly, or send code",
                )
            code = code.replace(e.find, e.replace, 1)
    summary = d.summary or (current.summary if current else "")
    params = d.params or (current.params if current and not d.code else [])  # whole code declares its own
    return ModuleDraft(name=d.name, summary=summary, code=code, params=params), ""


@dataclass
class _Built:
    """An approved draft merged into the game."""

    modules: list[Module]
    scenarios: list[Scenario]
    controls: str
    review: str


class _Work:
    """What one Generate cost."""

    def __init__(self) -> None:
        self.written = 0  # characters of code the writer returned, over all attempts
        self.attempts = 0


async def build_game(
    manifest: WorldManifest,
    previous: dict | None,
    plan: str,
    writer: Any,
    reviewer: Any,
    classifier: Any = None,
) -> WorldManifest:
    """The manifest with the previous game carried over, changed only as much as anything new asks for."""
    started = time.monotonic()
    game = WorldManifest.model_validate(previous).game if previous else None
    game = game if game and game.modules and game.contract == CONTRACT else GameModule(contract=CONTRACT)
    work = _Work()
    with counting() as tokens:
        try:
            if not game.modules:
                game = await _rebuild(game, manifest, plan, writer, reviewer, work, first=True)
            else:
                game = await _change(game, manifest, plan, writer, reviewer, classifier, work)
        except NodeError as e:  # e.g. no Chrome on the worker: publish the world, and try again next Generate
            log.warning("play test couldn't run: %s", e)
            game = game.model_copy(update={"problem": f"the play test couldn't run: {e}", "last_build": {}})
    stats = {**game.last_build, "seconds": round(time.monotonic() - started, 1), "tokens": tokens}
    stats |= {"written_chars": work.written, "attempts": work.attempts}
    return manifest.model_copy(update={"game": game.model_copy(update={"last_build": stats})})


def _valid(r: Request, manifest: WorldManifest) -> bool:
    """Whether a request's mechanic still exists (or it's about the whole game)."""
    return r.module in (GAME, "walking") or any(m.id == r.module for m in manifest.mechanics)


def _wanted(manifest: WorldManifest) -> list[str]:
    return [mechanic_key(m) for m in manifest.mechanics] + [r.key for r in manifest.requests if _valid(r, manifest)]


async def _rebuild(
    game: GameModule, manifest: WorldManifest, plan: str, writer: Any, reviewer: Any, work: _Work, first: bool
) -> GameModule:
    """Every module written from scratch: the first build, or a pivot."""
    wanted = _wanted(manifest)
    pending = [k for k in wanted if k not in game.built]
    asks = [FIRST_BUILD] + [_ask(m) for m in manifest.mechanics]
    asks += [_request_ask(r) for r in manifest.requests if _valid(r, manifest)]
    required = {module_of(m.id) for m in manifest.mechanics} - {CORE}  # walking is the fixed core
    # core stays the fixed one unless a request needs what its settings can't do
    base = [fixed_core()]
    built, verdict = await _write(base, required | {CORE}, required, asks, manifest, plan, writer, reviewer, [], work)
    if built is None:
        # without a game yet everything is tried again next Generate; a failed pivot isn't
        failed = {} if first else {k: verdict for k in pending if not k.startswith("mechanic: ")}
        return game.model_copy(
            update={"failed": game.failed | failed, "problem": verdict, "last_build": {"kind": "rebuild"}}
        )
    return game.model_copy(
        update={
            "version": game.version + 1,
            "modules": built.modules,
            "controls": built.controls,
            "built": [FIRST_BUILD, *wanted],
            "scenarios": built.scenarios,
            "failed": {},
            "changes": [FIRST_BUILD] if first else ["rebuilt the whole game for: " + "; ".join(pending)],
            "review": built.review,
            "problem": None,
            "last_build": {"kind": "rebuild"},
        }
    )


async def _change(
    game: GameModule,
    manifest: WorldManifest,
    plan: str,
    writer: Any,
    reviewer: Any,
    classifier: Any,
    work: _Work,
) -> GameModule:
    """Only what's new: settings for tunes, the named modules for edits and adds, dropped modules for removals."""
    names = {m.name for m in game.modules}
    done = set(game.built) | set(game.failed)
    requests = [r for r in manifest.requests if _valid(r, manifest) and r.key not in done]
    requests = [r if r.kind else await _classify(r, game, manifest, classifier) for r in requests]
    params = {(m.name, p.name) for m in game.modules for p in m.params}
    requests = [_stale(r, params) for r in requests]
    if any(r.kind == "rebuild" for r in requests):
        return await _rebuild(game, manifest, plan, writer, reviewer, work, first=False)
    mechanics = {m.id for m in manifest.mechanics}
    added = [m for m in manifest.mechanics if module_of(m.id) not in names and mechanic_key(m) not in game.failed]
    present = [mechanic_key(m) for m in manifest.mechanics if module_of(m.id) in names and mechanic_key(m) not in done]
    added_parts = {
        n
        for r in manifest.requests
        if r.kind == "add" and r.key in game.built and _valid(r, manifest)
        for n in r.modules
    }
    # an older game's dialogue module goes too: the runtime's story system replaced it
    removed = sorted(n for n in names if n != CORE and n not in mechanics | added_parts)
    tunes = [r for r in requests if r.kind == "tune"]
    code = [r for r in requests if r.kind in ("edit", "add")]
    if not (requests or added or removed):
        return game.model_copy(update={"built": game.built + present, "problem": None, "last_build": {"kind": "none"}})

    base = [_tuned(m, tunes) for m in game.modules if m.name not in removed]
    base_scenarios = [s for s in game.scenarios if s.module not in removed]
    failed: dict[str, str] = {}
    problem = None
    if code or added:
        kind = "add" if added or any(r.kind == "add" for r in code) else "edit"
        scope = {n for r in code for n in r.modules} | {module_of(m.id) for m in added}
        new = scope - names
        asks = [_request_ask(r) for r in code + tunes] + [_ask(m) for m in added]
        built, verdict = await _write(base, scope, new, asks, manifest, plan, writer, reviewer, base_scenarios, work)
        if built is not None:
            shipped = [r.key for r in code + tunes] + [mechanic_key(m) for m in added]
            return _ship(game, built, present + shipped, shipped + [f"removed {n}" for n in removed], kind)
        failed = {r.key: verdict for r in code} | {mechanic_key(m): verdict for m in added}
        problem = verdict
    if not (tunes or removed):
        return game.model_copy(
            update={"built": game.built + present, "failed": game.failed | failed, "problem": problem}
            | {"last_build": {"kind": kind}}
        )
    # settings and removals only: a play test of what they touch, no review
    tuned = {s.module for r in tunes for s in r.settings}
    test = await _playtest(base, manifest, [s for s in base_scenarios if not tuned or s.module in tuned])
    if test["problems"]:
        why = "the play test failed: " + "; ".join(test["problems"])
        return game.model_copy(
            update={
                "built": game.built + present,
                "failed": game.failed | failed | {r.key: why for r in tunes},
                "problem": why,
                "last_build": {"kind": "tune"},
            }
        )
    built = _Built(base, base_scenarios, game.controls, game.review)
    shipped = [r.key for r in tunes]
    game = game.model_copy(update={"failed": game.failed | failed})
    result = _ship(game, built, present + shipped, shipped + [f"removed {n}" for n in removed], "tune")
    return result.model_copy(update={"problem": problem})


def _ship(game: GameModule, built: _Built, keys: list[str], changes: list[str], kind: str) -> GameModule:
    return game.model_copy(
        update={
            "version": game.version + 1,
            "modules": built.modules,
            "controls": built.controls,
            "built": game.built + keys,
            "scenarios": built.scenarios,
            "changes": changes,
            "review": built.review,
            "problem": None,
            "last_build": {"kind": kind},
        }
    )


def _stale(r: Request, params: set[tuple[str, str]]) -> Request:
    """A tune whose params an edit since replaced becomes an edit of those modules."""
    if r.kind != "tune" or all((s.module, s.param) in params for s in r.settings):
        return r
    return r.model_copy(update={"kind": "edit", "modules": sorted({s.module for s in r.settings}), "settings": []})


def _tuned(module: Module, tunes: list[Request]) -> Module:
    values = {s.param: s.value for r in tunes for s in r.settings if s.module == module.name}
    if not values:
        return module
    params = [Param(**{**p.model_dump(), "value": values.get(p.name, p.value)}) for p in module.params]
    return module.model_copy(update={"params": params})


async def _classify(r: Request, game: GameModule, manifest: WorldManifest, classifier: Any) -> Request:
    if classifier is not None:
        return await classify(r, game, manifest.mechanics, classifier)
    home = module_of(r.module)
    kind = "edit" if home in {m.name for m in game.modules} else "add"
    return r.model_copy(update={"kind": kind, "modules": [home]})


def _order(modules: list[Module]) -> list[Module]:
    """The order the runtime loads them in: core, then the mechanics."""
    return sorted(modules, key=lambda m: m.name != CORE)


def _kept(new: list[Scenario], old: list[Scenario]) -> list[Scenario]:
    """The newest PER_MODULE scenarios of each module."""
    kept: list[Scenario] = []
    for s in new + old:
        if sum(k.module == s.module for k in kept) < PER_MODULE and s.name not in {k.name for k in kept}:
            kept.append(s)
    return kept


async def _write(
    base: list[Module],
    scope: set[str],
    new: set[str],
    asks: list[str],
    manifest: WorldManifest,
    plan: str,
    writer: Any,
    reviewer: Any,
    scenarios: list[Scenario],
    work: _Work,
) -> tuple[_Built | None, str]:
    """`base` with the modules in `scope` written or rewritten for `asks` and approved, or None and why not."""
    world = manifest.model_dump(mode="json", exclude={"game", "requests"})
    task = f"## The plan\n{plan}\n\n## The manifest\n{json.dumps(world)}\n\n"
    # the saved scenarios on the game as it is, run while the writer works, so review can tell regressions apart
    pending = asyncio.create_task(_baseline(base, manifest, scenarios)) if base else None
    before: dict = {}
    if pending and any(m.exposes is None for m in base):  # games built before exports were recorded: wait for them
        base, before = await pending
        pending = None
    if base:
        rewrite = [m for m in base if m.name in scope]
        task += f"## The game's modules\n{index(GameModule(modules=base))}\n\n"
        task += "".join(f"## Current code of {m.name}\n{m.code}\n\n" for m in rewrite if m.code)
        if any(m.name == CORE and not m.code for m in rewrite):
            task += FIXED_CORE_NOTE
        task += f"## Write or change only these modules: {', '.join(sorted(scope))}\n\n"
    else:
        task += f"Write every module: {', '.join(sorted(scope))}.\n\n"
    task += "## Asked for\n- " + "\n- ".join(asks)
    messages: list[BaseMessage] = [SystemMessage(prompts.GAME_CODE), HumanMessage(task)]
    problem = "no valid game was written"
    changed: dict[str, ModuleDraft] = {}  # written so far: a retry only returns the modules it fixes
    new_scenarios: list[Scenario] = []
    for _ in range(MAX_ATTEMPTS):
        work.attempts += 1
        try:
            draft: GameDraft = await structured(writer, GameDraft, loose=True).ainvoke(messages)
        except (OutputParserException, ValidationError):  # a malformed draft costs an attempt; API errors fail the job
            log.warning("invalid game draft", exc_info=True)
            problem = "the model's answer was malformed"
            continue
        except ModelRefusalError:
            return None, "the model declined to write it"
        work.written += sum(len(m.code) + sum(len(e.find) + len(e.replace) for e in m.edits) for m in draft.modules)
        written = {m.name for m in draft.modules}
        errors = [f"module {n} wasn't asked for: write only {', '.join(sorted(scope))}" for n in written - scope]
        errors += [f"module {n} is missing" for n in sorted(new - written - set(changed))]
        current = {m.name: m for m in base} | changed
        resolved = [_resolved(m, current.get(m.name)) for m in draft.modules if m.name in scope]
        errors += [why for _, why in resolved if why]
        good = {m.name: m for m, why in resolved if not why}  # kept even if another module's edit failed
        changed |= good
        failed = {m.name for m, why in resolved if why}
        new_scenarios = [s for s in draft.scenarios if s.module in scope - failed] + new_scenarios
        if errors:
            problem = "; ".join(errors)
            feedback = "Fix this:\n- " + "\n- ".join(errors)
            if failed:
                feedback += f" Send the scenarios for {', '.join(sorted(failed))} again with the fixed changes."
        else:
            draft = draft.model_copy(update={"modules": list(changed.values())})
            modules = _order(
                [m for m in base if m.name not in changed]
                + [Module(**m.model_dump(exclude={"edits"})) for m in changed.values()]
            )
            kept = _kept(new_scenarios, scenarios)
            test = await _playtest(modules, manifest, kept)
            modules = _exposing(modules, test.get("exposes", {}))
            if test["problems"]:
                problem = "the play test failed: " + "; ".join(test["problems"])
                feedback = "The play test found problems:\n- " + "\n- ".join(test["problems"])
            else:
                if pending:
                    before, pending = (await pending)[1], None
                review = await _review(draft, asks, plan, world["mechanics"], test["scenarios"], reviewer, base, before)
                if review.approved:
                    return _Built(modules, kept, draft.controls, review.feedback), review.feedback
                problem = "the reviewer didn't approve it: " + review.feedback
                feedback = "The reviewer didn't approve it. Fix this:\n" + review.feedback
        log.warning("game attempt failed: %s", problem)
        feedback += " Return only the modules you change; the others from your earlier answer are kept."
        # only the newest code goes back, not every earlier attempt, so each retry costs about the same as the first
        latest = changed | {m.name: m for m in draft.modules if m.name in failed}
        draft = draft.model_copy(update={"modules": list(latest.values()), "scenarios": new_scenarios})
        messages = [*messages[:2], AIMessage(draft.model_dump_json()), HumanMessage(feedback)]
    return None, problem


async def _baseline(
    base: list[Module], manifest: WorldManifest, scenarios: list[Scenario]
) -> tuple[list[Module], dict]:
    """`base` with what each module puts on `game`, and each saved scenario's state, before the change."""
    try:
        test = await _playtest(base, manifest, scenarios)
    except NodeError:
        log.warning("baseline play test failed", exc_info=True)
        return base, {}
    states = {r["name"]: (r.get("steps"), r["state"]) for r in test.get("scenarios", [])}
    return _exposing(base, test.get("exposes", {}), probe=True), states


def _exposing(modules: list[Module], exposes: dict, probe: bool = False) -> list[Module]:
    """`modules` with what the play test saw each put on `game`; a probe leaves unseen ones to try again."""
    return [
        m.model_copy(update={"exposes": exposes.get(m.name, m.exposes if probe else m.exposes or {})}) for m in modules
    ]


async def _playtest(modules: list[Module], manifest: WorldManifest, scenarios: list[Scenario]) -> dict:
    payload = {
        "game": {"modules": [m.model_dump() for m in modules]},
        "manifest": manifest.model_dump(mode="json", exclude={"game", "requests"}),
        "scenarios": [s.model_dump() for s in scenarios[:MAX_SCENARIOS]],
    }
    return await asyncio.to_thread(run_node, "playtest.mjs", json.dumps(payload), PLAYTEST_SECONDS)


async def _review(
    draft: GameDraft,
    asks: list[str],
    plan: str,
    mechanics: list[dict],
    results: list[dict],
    reviewer: Any,
    base: list[Module],
    before: dict | None = None,
) -> Review:
    """The reviewer's verdict on the modules the draft wrote, from what was asked and each scenario's result."""
    code = "\n\n".join(f"### {m.name}\n{m.summary}\n```js\n{m.code}\n```" for m in draft.modules)
    unchanged = index(GameModule(modules=[m for m in base if m.name not in {d.name for d in draft.modules}]))
    text = f"## The plan\n{plan}\n\n## What was asked\n- " + "\n- ".join(asks)
    text += f"\n\n## Mechanics\n{json.dumps(mechanics)}\n\n## Controls\n{draft.controls}\n\n"
    text += f"## Unchanged modules (approved before), with what they share\n{unchanged}\n\n" if unchanged else ""
    text += f"## Code of the modules written or changed\n{code}\n\n## Play test"
    content: list[str | dict] = [{"type": "text", "text": text}]
    for r in results:
        content.append(
            {"type": "text", "text": f"Scenario '{r['name']}': expect {r['expect']}. State: {json.dumps(r['state'])}"}
        )
        steps, state = (before or {}).get(r["name"], (None, None))
        if state is not None and steps == r.get("steps"):  # the same scenario, run before this change
            was = json.dumps(state)
            content.append({"type": "text", "text": f"Its state before this change: {was}"})
        content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + r["screenshot"]}})
    messages = [SystemMessage(prompts.GAME_REVIEW), HumanMessage(content=content)]
    try:
        return await structured(reviewer, Review).ainvoke(messages)
    except (OutputParserException, ValidationError, ModelRefusalError) as e:
        return Review(approved=False, feedback=f"the review couldn't be read ({type(e).__name__}); try again")
