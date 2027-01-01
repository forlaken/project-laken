"""The Creative Director as a LangGraph state machine."""

import asyncio
import hashlib
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import RetryPolicy, interrupt
from pydantic import BaseModel, Field, ValidationError

from laken_agent.graph.structured import _slug, structured

from ..changes import classify
from ..memory.semantic import SemanticMemory
from ..world.apply import PatchError, apply_patch
from ..world.brief import BriefFields, CreativeBrief, DraftArea, PlanTurn, WorldDraft
from ..world.focus import focus_world
from ..world.repo import WorldRepo
from ..world.schema import (
    AddEntity,
    AddRequest,
    Behavior,
    Entity,
    Mechanic,
    Placement,
    Request,
    SetMechanic,
    WorldPatch,
    WorldState,
)
from ..world.topics import Topic, describe, members
from . import progress, prompts

HISTORY_WINDOW = 20
APPROVALS = {"y", "yes", "approve", "approved", "ok", "confirm", "do it"}


class EditDraft(WorldPatch):
    plan: BriefFields | None = Field(
        None,
        description="Only if this change alters something the game plan describes: those plan fields rewritten to "
        "match (lists in full). Otherwise null.",
    )


class RouteDecision(BaseModel):
    intent: Literal["answer", "edit", "clarify"]
    clarifying_question: str | None = None


class AgentState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    project_id: str
    brief: dict
    mode: Literal["plan", "build", "edit"]
    context: dict
    route: dict
    draft: dict | None
    errors: list[str]
    attempts: int
    outcome: dict | None
    topic: dict | None  # set in topic chats, see world/topics.py
    adds: list[str]  # new mechanics an edit adds, confirmed before they're saved
    thread_id: str


@dataclass
class AgentDeps:
    llm: Any
    repo: WorldRepo
    memory: SemanticMemory
    on_commit: Callable[[str, int, WorldPatch], Awaitable[None]] | None = None
    max_draft_attempts: int = 3
    fast_llm: Any = None  # sorts change requests by kind (changes.py); the director's model without one
    current_game: Callable[[str], Awaitable[Any]] | None = None  # the project's latest generated game


def _last_human_text(messages: list[AnyMessage]) -> str:
    for m in reversed(messages):
        if isinstance(m, HumanMessage):
            # str(): langchain-core returns a str subclass that google-genai serializes as {}
            return str(m.text)
    return ""


def _is_approval(answer: Any) -> bool:
    if isinstance(answer, dict):
        return _is_approval(answer.get("approved"))
    if isinstance(answer, str):
        return answer.strip().lower() in APPROVALS
    return answer is True


# Transient provider errors (5xx, rate limits, timeouts) are retried per node; interrupts are never retried.
log = logging.getLogger(__name__)


def _transient(exc: Exception) -> bool:
    # Provider SDKs wrap 5xx/429 in their own exception types; schema and lookup errors are never worth retrying.
    return not isinstance(exc, (ValidationError, OutputParserException, LookupError, TypeError, NotImplementedError))


SOFT_LOCK = re.compile(r".* requires flag '([^']+)', but no quest or dialogue choice sets it \(soft-lock\)$")


def without_requirements(patch: WorldPatch, flags: set[str]) -> WorldPatch:
    """The patch without conditions on `flags`: a start line or reaction that only exists for one goes; a quest or
    choice gated on one just stops being gated, so whatever it sets or unlocks stays reachable."""

    def clean(v, key=""):
        if isinstance(v, list):
            gated = key in ("start_when", "reactions")
            return [clean(x) for x in v if not (gated and isinstance(x, dict) and flags & set(x.get("requires") or []))]
        if isinstance(v, dict):
            out = {k: clean(x, k) for k, x in v.items()}
            if isinstance(v.get("requires"), list):
                out["requires"] = [f for f in v["requires"] if f not in flags]
            return out
        return v

    def reachable(d: dict) -> dict:
        """The dialogue without lines no start can lead to any more, so what they set stops counting as set."""
        nexts = {n["id"]: [c.get("next") for c in n.get("choices", [])] for n in d.get("nodes", [])}
        todo, seen = [d.get("start_node"), *(w["node"] for w in d.get("start_when", []))], set()
        while todo:
            if (n := todo.pop()) in nexts and n not in seen:
                seen.add(n)
                todo += nexts[n]
        return {**d, "nodes": [n for n in d.get("nodes", []) if n["id"] in seen]}

    out = clean(patch.model_dump(mode="json", exclude_unset=True))
    out["ops"] = [{**op, "dialogue": reachable(op["dialogue"])} if "dialogue" in op else op for op in out["ops"]]
    return WorldPatch.model_validate(out)


DANGLING = re.compile(r"entity '([^']+)' references unknown dialogue '([^']+)'$")


def without_dialogue_refs(patch: WorldPatch, refs: set[tuple[str, str]]) -> WorldPatch:
    """The patch without the given entities' references to dialogues that don't exist."""

    def clean(v):
        if isinstance(v, list):
            return [clean(x) for x in v]
        if isinstance(v, dict):
            out = {k: clean(x) for k, x in v.items()}
            if (out.get("id") or out.get("entity_id"), out.get("dialogue_graph_id")) in refs:
                del out["dialogue_graph_id"]
            return out
        return v

    return WorldPatch.model_validate(clean(patch.model_dump(mode="json", exclude_unset=True)))


STRAY = re.compile(r"entity '([^']+)' behavior goes to '([^']+)', not an entity in its zone$")


def without_stops(patch: WorldPatch, stops: set[tuple[str, str]]) -> WorldPatch:
    """The patch without routine stops at places outside the person's zone or not built, e.g. in a town drafted
    beside theirs: they stay where they are instead, and a patrol left with under 2 stops idles."""

    def fix(routine: dict, who: str) -> dict:
        out = {**routine}
        if (who, out.get("at")) in stops:
            del out["at"]
        if "route" in out:
            out["route"] = [p for p in out["route"] if (who, p) not in stops]
            if out.get("activity") == "patrol" and len(out["route"]) < 2:
                out["activity"], out["route"] = "idle", []
        return out

    def clean(v):
        if isinstance(v, list):
            return [clean(x) for x in v]
        if not isinstance(v, dict):
            return v
        out = {k: clean(x) for k, x in v.items()}
        who = out.get("id") or out.get("entity_id")
        if isinstance(b := out.get("behavior"), dict) and who:
            b = fix(b, who)
            for key in ("schedule", "reactions"):
                if key in b:
                    b[key] = [fix(r, who) for r in b[key]]
            out["behavior"] = b
        return out

    return WorldPatch.model_validate(clean(patch.model_dump(mode="json", exclude_unset=True)))


GEMINI_RETRY = RetryPolicy(max_attempts=3, initial_interval=1.0, retry_on=_transient)


KIND_LABELS = {
    "tune": "a tune: only its settings change, no code is written (about a minute)",
    "edit": "an edit: only the {modules} part is rewritten (a few minutes)",
    "add": "an add: a new {modules} part is written for it (a few minutes)",
    "rebuild": "a rebuild: the whole game is written again (5-15 minutes); Generate asks you to confirm first",
}


def _next_generate(requests: list[Request]) -> str:
    """What the next Generate will do for each request just saved."""
    if not requests:
        return ""
    lines = []
    for r in requests:
        label = KIND_LABELS.get(r.kind or "", "built with the game's first version").format(
            modules=", ".join(r.modules)
        )
        lines.append(f'- "{r.text}": {label}.' + (f" {r.note}" if r.note and r.kind else ""))
    return "\n\nOn the next Generate:\n" + "\n".join(lines)


def _plan_summary(brief: CreativeBrief) -> str:
    """The known parts of the plan, shown when the user asks to build before having seen a summary."""
    known = "\n".join(line for line in brief.render().splitlines() if not line.endswith(": (unknown)"))
    return f"Here's the plan before I build it:\n{known}\n\nAnything to add or change, or shall I build it?"


GO_AHEAD = re.compile(
    r"\s*((ok(ay)?|yes|yep|sure|great|perfect|looks good|sounds good)[\s,.!]*)*(please\s+)?(go ahead( and)?\s+)?"
    r"(let'?s\s+)?(build|make|generate|start|go)(\s+(it|the (game|world)|now|please|for it|ahead))*[\s.!]*",
    re.IGNORECASE,
)


def plan_key(brief: CreativeBrief) -> str:
    """Names the plan and world draft a build follows, so steps kept from one build are only reused for it."""
    draft = brief.draft or WorldDraft(areas=[])
    return hashlib.sha256((brief.render() + draft.model_dump_json()).encode()).hexdigest()[:16]


def has_mechanic(world: WorldState, name: str) -> bool:
    """Whether the world has the plan's mechanic `name`, also when the model named it its own way."""
    want = _words(name)
    return any(_within(m.id, want) or _within(m.name, want) for m in world.mechanics.values())


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.lower())


def _within(text: str, want: list[str]) -> bool:
    """Whether `text` has the words `want` in a row."""
    have = _words(text)
    return bool(want) and any(have[i : i + len(want)] == want for i in range(len(have) - len(want) + 1))


# What every game's fixed systems already run: a mechanic named only with these would be a second copy of them
_BUILT_IN_WORDS = (
    "walk walking run running talk talking dialogue dialog conversation conversations chat chatting "
    "quest quests questing daily routine routines schedule schedules npc npcs shop shops shopping buy "
    "buying sell selling trade trading item items good goods inventory money currency coin coins economy "
    "save saving load loading progress travel travelling traveling fast clock day night cycle and "
    "or with the of"
)
BUILT_IN = set(_BUILT_IN_WORDS.split())
CLOCK = {"clock", "day", "night", "cycle"}


def built_in(name: str) -> bool:
    """Whether a mechanic named `name` is one of the fixed systems, e.g. 'Buying items' or 'Saving/loading'."""
    words = _words(name)
    if CLOCK & set(words):  # 'time' is the clock only beside clock words: 'Day/night time cycle', not 'Time travel'
        words = [w for w in words if w != "time"]
    return bool(words) and all(w in BUILT_IN for w in words)


def plan_mechanics(world: WorldState, draft: WorldDraft) -> list[WorldPatch]:
    """The draft's mechanics the core step left out, added by code from the draft so a build never fails on one."""
    ops, ids = [], set(world.mechanics)
    for m in draft.mechanics:
        if built_in(m.name) or has_mechanic(world, m.name):
            continue
        base = _slug(m.name)[:60]
        mid = next(i for i in (base, *(f"{base}_{n}" for n in range(2, 99))) if i not in ids)
        ids.add(mid)
        ops.append(SetMechanic(op="SET_MECHANIC", mechanic=Mechanic(id=mid, name=m.name, spec=m.spec)))
    if not ops:
        return []
    log.info(
        "build core: %d mechanics added from the draft", len(ops), extra={"repaired": [o.mechanic.name for o in ops]}
    )
    return [WorldPatch(summary="The plan's mechanics", ops=ops)]


# Gaps a step keeps after its retries: built as they are, or filled by code, rather than failing the build.
SOFT = re.compile(r"^(the draft's |quest '[^']+' is only talking and walking)")


def fixable(errors: list[str]) -> bool:
    """Errors a step can end with: repaired, filled or lived with by code."""
    return all(SOFT_LOCK.match(e) or DANGLING.match(e) or STRAY.match(e) or SOFT.match(e) for e in errors)


def _people(before: WorldState, after: WorldState, area: DraftArea) -> list[tuple[Any, Entity | None]]:
    """The area's people in the draft, each with the npc the step added for them, or None if it left them out."""
    npcs = [e for i, e in after.entities.items() if e.type == "npc" and i not in before.entities]
    matched: dict[int, Entity] = {}

    def claim(i: int, want: list[str]) -> None:
        npc = next((e for e in npcs if _within(e.name, want) or _within(e.id, want)), None)
        if npc is not None:
            npcs.remove(npc)
            matched[i] = npc

    # named characters first, so a townsperson with the same role isn't taken for them
    for i, p in enumerate(area.people):
        if p.character:
            claim(i, _words(p.character))
    for i, p in enumerate(area.people):
        if i not in matched:
            claim(i, _words(p.role))
    return [(p, matched.get(i)) for i, p in enumerate(area.people)]


def plan_gaps(before: WorldState, after: WorldState, area: Entity, drafted: DraftArea) -> list[str]:
    """What an area step left out of the draft: its people, their routines and its shops' stock."""
    errors = []
    for p, npc in _people(before, after, drafted):
        if npc is None:
            errors.append(
                f"the draft's {p.character or p.role} in '{area.name}' has no npc: ADD_ENTITY one with behavior "
                f"following their routine: {p.routine}"
            )
        elif npc.behavior is None:
            errors.append(f"the draft's {p.role} '{npc.id}' has no behavior: give it their routine: {p.routine}")
    new = {i for i in after.entities if i not in before.entities}
    stocked = [s for i, s in after.shops.items() if i not in before.shops and s.keeper in new and s.stock]
    unmatched = []
    for place in (p for p in drafted.places if p.kind == "shop"):
        want = _words(place.name)
        shop = next((s for s in stocked if _within(s.name, want) or _within(s.id, want)), None)
        if shop is None:
            unmatched.append(place)
        else:
            stocked.remove(shop)
    # a shop the model named its own way still counts
    errors += [
        f"the draft's shop '{place.name}' in '{area.name}' has no SET_SHOP with stock: SET_GOOD what it sells "
        f"({place.sells or place.description}) and SET_SHOP with its keeper npc and that stock"
        for place in unmatched[len(stocked) :]
    ]
    return errors


def fill_people(before: WorldState, patch: WorldPatch, area: Entity, drafted: DraftArea) -> WorldPatch:
    """The draft's people an area step kept leaving out or without a routine, added by code so none goes missing."""
    after = apply_patch(before, patch)
    ops, ids, added = list(patch.ops), set(after.entities), []
    places = [e for i, e in after.entities.items() if e.type == "landmark" and i not in before.entities]

    def home(routine: str) -> str:
        return next((e.id for e in places if _within(routine, _words(e.name))), area.id)

    for p, npc in _people(before, after, drafted):
        if npc is not None and npc.behavior is not None:
            continue
        behavior = Behavior(activity="wander", at=home(p.routine), radius=8)
        if npc is None:
            base = f"{area.id}_{_slug(p.character or p.role)}"[:60]
            nid = next(i for i in (base, *(f"{base}_{n}" for n in range(2, 99))) if i not in ids)
            ids.add(nid)
            name = p.character or p.role[:1].upper() + p.role[1:]
            person = Entity(
                id=nid,
                zone_id=area.zone_id,
                type="npc",
                name=name,
                description=p.routine,
                placement=Placement(near=behavior.at),
                behavior=behavior,
            )
            ops.append(AddEntity(op="ADD_ENTITY", entity=person))
            added.append(name)
        else:
            ops = [
                AddEntity(op="ADD_ENTITY", entity=o.entity.model_copy(update={"behavior": behavior}))
                if isinstance(o, AddEntity) and o.entity.id == npc.id
                else o
                for o in ops
            ]
            added.append(npc.name)
    if added:
        log.warning("build %s: people added from the draft %s", area.id, added, extra={"repaired": added})
    return patch.model_copy(update={"ops": ops})


def build_graph(deps: AgentDeps, checkpointer=None):
    def history(state: AgentState) -> list[AnyMessage]:
        return state["messages"][-HISTORY_WINDOW:]

    async def search_props(query: str) -> list[dict]:
        try:
            props = await deps.memory.search_props(query, k=8) if query else []
        except Exception:  # prop suggestions are optional context
            log.warning("prop search failed; continuing without prop suggestions", exc_info=True)
            props = []
        return [p.model_dump(include={"id", "name", "description"}) for p in props]

    async def load_context(state: AgentState) -> dict:
        pid = state["project_id"]
        query = _last_human_text(state["messages"])
        version, world = await deps.repo.get_state(pid)
        # Projects that already have a world (e.g. built before planning existed) skip the interview.
        has_world = bool(world.zones or world.entities)
        brief = await deps.repo.get_brief(pid) or CreativeBrief(status="built" if has_world else "interviewing")
        planning = brief.status != "built" and not has_world
        rules = [] if planning else await deps.memory.relevant_rules(pid, query)
        topic = state.get("topic")
        about = Topic.model_validate(topic) if topic else None
        focus_ids = (members(world, about.id) if about.kind == "entity" else {about.id}) if about else set()
        asked = " ".join(str(m.text) for m in history(state) if isinstance(m, HumanMessage))
        return {
            "brief": brief.model_dump(mode="json"),
            "mode": "plan" if planning else "edit",
            "context": {
                "version": version,
                "world": prompts.dump_world(world) if planning else focus_world(world, asked, focus_ids),
                "rules": [r.model_dump() for r in rules],
                "props": [] if planning else await search_props(query),
                "topic": describe(Topic.model_validate(topic), world) if topic and not planning else None,
            },
            "draft": None,
            "errors": [],
            "attempts": 0,
            "outcome": None,
        }

    def after_load(state: AgentState) -> str:
        return "plan" if state.get("mode") == "plan" else "route"

    async def draft_world(state: AgentState, brief: CreativeBrief) -> CreativeBrief:
        """The brief with its world draft drawn, or redrawn with the user's latest changes."""
        draft = await structured(deps.llm, WorldDraft, loose=True).ainvoke(
            [SystemMessage(prompts.world_draft_prompt(brief)), *history(state)]
        )
        return brief.model_copy(update={"draft": draft})

    async def plan(state: AgentState) -> dict:
        pid = state["project_id"]
        brief = CreativeBrief.model_validate(state["brief"])
        summary_shown = brief.status == "review"

        async def build(brief: CreativeBrief) -> dict:
            await deps.repo.save_brief(pid, brief)
            context = {**state["context"], "props": await search_props(brief.render())}
            return {"brief": brief.model_dump(mode="json"), "mode": "build", "context": context}

        said = state["messages"][-1].content if state["messages"] else ""
        if (
            summary_shown
            and brief.draft
            and not brief.missing()
            and isinstance(said, str)
            and GO_AHEAD.fullmatch(said.strip())
        ):
            return await build(brief)  # a plain go-ahead needs no model turn that could wander off it
        turn = await structured(deps.llm, PlanTurn).ainvoke(
            [SystemMessage(prompts.plan_prompt(brief)), *history(state)]
        )

        # A plain go-ahead builds the plan and draft as shown, not the model's rewording of them, which would
        # count as a change and redraw the draft instead of building.
        if turn.ready_to_build and turn.keeps_plan and summary_shown and brief.draft and not brief.missing():
            return await build(brief)
        before = brief.render()
        brief = brief.merge(turn)
        complete = not brief.missing()
        # Build only once every required item is known and the user has seen the summary and the world draft as
        # they stand: a turn that changes the plan or re-summarizes it shows the redrawn draft first.
        changed = brief.render() != before
        seen = summary_shown and brief.draft and not turn.summarized and not changed
        if complete and turn.ready_to_build and seen:
            return await build(brief)
        reply = turn.reply
        # When the user asks to build too early, the model's reply would claim a build that isn't happening.
        if turn.ready_to_build and not complete:
            reply = f"Before I build, I still need {', '.join(brief.missing())}. Tell me, or I can pick something."
        elif complete and turn.ready_to_build and not (seen or turn.summarized):
            reply = _plan_summary(brief)
        reviewed = complete and (summary_shown or turn.summarized or reply != turn.reply)
        if complete and (
            turn.summarized or reply != turn.reply or (summary_shown and (changed or turn.ready_to_build))
        ):
            brief = await draft_world(state, brief)
            reply += f"\n\n{brief.draft.render()}\n\nAnything to add or change, or shall I build it?"
        brief = brief.model_copy(update={"status": "review" if reviewed else "interviewing"})
        await deps.repo.save_brief(pid, brief)
        return {"messages": [AIMessage(reply)], "brief": brief.model_dump(mode="json")}

    def after_plan(state: AgentState) -> str:
        return "draft_patch" if state.get("mode") == "build" else END

    async def route(state: AgentState) -> dict:
        decision = await structured(deps.llm, RouteDecision).ainvoke(
            [SystemMessage(prompts.route_prompt(state["context"])), *history(state)]
        )
        return {"route": decision.model_dump()}

    def after_route(state: AgentState) -> str:
        r = state["route"]
        if r["intent"] == "clarify" and r.get("clarifying_question"):
            return "clarify"
        return "draft_patch" if r["intent"] == "edit" else "answer"

    async def clarify(state: AgentState) -> dict:
        question = state["route"]["clarifying_question"]
        reply = interrupt({"type": "clarify", "question": question})
        return {"messages": [AIMessage(question), HumanMessage(str(reply))]}

    def dump_draft(patch: WorldPatch) -> dict:
        """Only the fields the model wrote, so a partial update keeps what it leaves out once revalidated."""
        return patch.model_dump(mode="json", exclude_unset=True)

    async def answer(state: AgentState) -> dict:
        msg = await deps.llm.ainvoke([SystemMessage(prompts.answer_prompt(state["context"])), *history(state)])
        return {"messages": [AIMessage(str(msg.text))]}

    async def step(
        state: AgentState,
        world: WorldState,
        prompt: Callable[[dict, list[str]], str],
        check=None,
        name="step",
        fill: Callable[[WorldPatch], WorldPatch] | None = None,
    ):
        """One step of building the world: a patch drafted against `world`, redrafted with its errors."""
        errors: list[str] = []
        patch = None
        previous: str | None = None  # the last readable patch: a retry fixes it, not redrafts
        buildable = None  # the last patch whose only errors code can repair, fill or live with
        started = time.monotonic()
        for attempt in range(1, deps.max_draft_attempts + 1):
            if errors:
                log.info("build %s: attempt %d failed", name, attempt - 1, extra={"build_step": name, "errors": errors})
                progress.report(state["project_id"], name, f"fixing errors, try {attempt} of {deps.max_draft_attempts}")
            ctx = {**state["context"], "world": prompts.dump_world(world)}
            try:
                patch = await structured(deps.llm, WorldPatch).ainvoke(
                    [SystemMessage(prompt(ctx, errors) + prompts.previous_patch(previous)), *history(state)]
                )
                previous = patch.model_dump_json(exclude_unset=True)
                after = apply_patch(world, patch)
                errors = check(after) if check else []
            except (OutputParserException, ValidationError) as e:
                errors = [f"output did not match the WorldPatch schema: {e}"]
                previous = getattr(e, "reply", None)  # set only when the reply parsed
            except PatchError as e:
                errors = e.errors
            except ValueError as e:  # output JSON can't read at all, e.g. a runaway number thousands of digits long
                errors, previous = [f"output was not valid JSON: {str(e)[:200]}"], None
            if not errors:
                log.info("build %s: done in %.0fs, %d attempts", name, time.monotonic() - started, attempt)
                return patch, after
            if patch is not None and fixable(errors):
                buildable = (patch, errors)
        log.info("build %s: attempt %d failed", name, attempt, extra={"build_step": name, "errors": errors})
        if buildable and not fixable(errors):  # a retry for a gap broke the patch: build the one before it
            patch, errors = buildable
        unset: set[str] = set()
        dangling: set[tuple[str, str]] = set()
        stray: set[tuple[str, str]] = set()
        filled = False
        while (
            patch is not None
            and errors
            and all(SOFT_LOCK.match(e) or DANGLING.match(e) or STRAY.match(e) or SOFT.match(e) for e in errors)
        ):
            # Lines and reactions waiting on a flag nothing sets could never show, and a person pointing at a
            # dialogue that wasn't written has nothing to say: drop those, not the whole build. Dropping lines can
            # leave others nothing leads to, whose flags then go unset too: repeat until it settles.
            flags = {m[1] for m in map(SOFT_LOCK.match, errors) if m}
            refs = {(m[1], m[2]) for m in map(DANGLING.match, errors) if m}
            stops = {(m[1], m[2]) for m in map(STRAY.match, errors) if m}
            gaps = not filled and any(SOFT.match(e) for e in errors)
            if flags <= unset and refs <= dangling and stops <= stray and not gaps:
                break
            unset |= flags
            dangling |= refs
            stray |= stops
            patch = without_stops(without_dialogue_refs(without_requirements(patch, unset), dangling), stray)
            try:
                if gaps:  # the draft's people it kept leaving out are added by code; a shop it can't stock is kept bare
                    patch, filled = fill(patch) if fill else patch, True
                after = apply_patch(world, patch)
                errors = check(after) if check else []
                if all(SOFT.match(e) for e in errors) and (filled or not errors):
                    log.warning(
                        "build %s dropped flags nothing sets %s and missing dialogues %s",
                        name,
                        unset,
                        dangling,
                        extra={
                            "build_step": name,
                            "repaired": sorted(unset) + sorted(d for _, d in dangling) + sorted(p for _, p in stray),
                            "gaps": errors,
                        },
                    )
                    return patch, after
            except PatchError as e:
                errors = e.errors
        raise PatchError(errors)

    async def scaffold(state: AgentState) -> WorldPatch:
        """The approved plan and world draft built in steps: the map, then each area at once, then the quests."""
        brief = CreativeBrief.model_validate(state["brief"])
        _, world = await deps.repo.get_state(state["project_id"])

        draft = brief.draft or WorldDraft(areas=[])
        pid = state["project_id"]
        progress.plan(pid, [("core", "Map and hero"), ("quests", "Quests")])
        plan = plan_key(brief)
        saved = dict(brief.built_steps) if brief.built_steps.get("for") == plan else {"for": plan}

        async def kept(name: str, w: WorldState, run):
            """The step's patch from an earlier try at this same plan, else built now and kept for a retry."""
            if name in saved:
                try:
                    patch = WorldPatch.model_validate(saved[name])
                    after = apply_patch(w, patch)
                    log.info("build %s: kept from the last try", name)
                    progress.report(pid, name, "done")
                    return patch, after
                except (PatchError, ValidationError):
                    pass
            progress.report(pid, name, "working")
            patch, after = await run()
            progress.report(pid, name, "done")
            saved[name] = patch.model_dump(mode="json", exclude_unset=True)
            now = await deps.repo.get_brief(state["project_id"])
            if plan_key(now) == plan:  # not when the plan changed meanwhile, e.g. after a town beside it failed
                await deps.repo.save_brief(state["project_id"], now.model_copy(update={"built_steps": saved}))
            return patch, after

        def has_hero(w: WorldState) -> list[str]:
            errors = (
                [] if any(e.type == "hero" for e in w.entities.values()) else ["the first build needs a hero entity"]
            )
            areas = {e.name.lower() for e in w.entities.values() if e.type == "area"}
            errors += [f"no area entity named '{a.name}'" for a in draft.areas if a.name.lower() not in areas]
            return errors

        core_prompt = lambda c, e: prompts.scaffold_core_prompt(c, brief, e)
        before = world
        core, world = await kept("core", world, lambda: step(state, world, core_prompt, has_hero, "core"))
        copies = [o for o in core.ops if isinstance(o, SetMechanic) and built_in(o.mechanic.name)]
        if copies:  # a shop or clock module would draw a second purse and clock beside the fixed ones
            log.warning("build core: dropped built-in mechanics", extra={"repaired": [o.mechanic.name for o in copies]})
            core = core.model_copy(update={"ops": [o for o in core.ops if o not in copies]})
            world = apply_patch(before, core)
        areas = [op.entity for op in core.ops if isinstance(op, AddEntity) and op.entity.type == "area"]
        progress.plan(pid, [("core", "Map and hero"), *((a.id, a.name) for a in areas), ("quests", "Quests")])

        async def area(a, w):
            props = await search_props(f"{a.name} {a.description}")
            drafted = next((d for d in draft.areas if d.name.lower() == a.name.lower()), None)
            prompt = lambda c, e: prompts.scaffold_area_prompt({**c, "props": props}, brief, a.model_dump(), e, drafted)
            at = {**state, "context": {**state["context"], "props": props}}
            check = (lambda after: plan_gaps(w, after, a, drafted)) if drafted else None
            fill = (lambda p: fill_people(w, p, a, drafted)) if drafted else None
            return await kept(a.id, w, lambda: step(at, w, prompt, check, a.id, fill))

        patches = [core, *plan_mechanics(world, draft)]
        world = apply_patch(world, patches[-1]) if len(patches) > 1 else world
        for a, (patch, _) in zip(areas, await asyncio.gather(*(area(a, world) for a in areas))):
            try:
                world = apply_patch(world, patch)
            except PatchError as e:  # clashes with an area drafted beside it: draft it again on top of them
                log.info(
                    "build %s: clashes with the areas beside it", a.id, extra={"build_step": a.id, "errors": e.errors}
                )
                patch, world = await area(a, world)
            patches.append(patch)

        def has_quest(w: WorldState) -> list[str]:
            if not w.quests:
                return ["the first build needs the main quest (ADD_QUEST)"]
            wanted = 1 + len(draft.challenges)
            if len(w.quests) < wanted:
                return [f"{len(w.quests)} quests: add the main quest and one per challenge in the draft ({wanted})"]
            # The game plays the dialogue a person names, else one written for them.
            speakers = {e.id for e in w.entities.values() if e.dialogue_graph_id in w.dialogues}
            speakers |= {d.entity_id for d in w.dialogues.values()}
            return [
                f"quest '{q.id}' giver '{q.giver}' has no dialogue to set it up: SET_DIALOGUE one for them and "
                "UPDATE_ENTITY their dialogue_graph_id to it"
                for q in w.quests.values()
                if q.giver in w.entities and q.giver not in speakers
            ] + [
                f"quest '{q.id}' is only talking and walking: give it a step of real play, a collect to search for, "
                "a mechanic to use or an event to achieve"
                for q in w.quests.values()
                if q.steps and all(st.kind in ("talk", "reach") for st in q.steps)
            ]

        quests_prompt = lambda c, e: prompts.scaffold_quests_prompt(c, brief, e)
        quests, world = await kept("quests", world, lambda: step(state, world, quests_prompt, has_quest, "quests"))
        patches.append(quests)
        return WorldPatch(summary=core.summary, ops=[op for p in patches for op in p.ops])

    async def draft_patch(state: AgentState) -> dict:
        attempts = state.get("attempts", 0) + 1
        errors = state.get("errors", [])
        brief = CreativeBrief.model_validate(state.get("brief") or {})
        if state.get("mode") == "build":  # each step retries itself; a failed build is reported, not rebuilt
            try:
                patch = await scaffold(state)
            except PatchError as e:
                return {"draft": None, "attempts": deps.max_draft_attempts, "errors": e.errors}
            finally:
                progress.clear(state["project_id"])
            return {"draft": dump_draft(patch), "attempts": attempts, "errors": []}
        model, system = EditDraft, SystemMessage(prompts.draft_prompt(state["context"], brief, errors))
        try:
            patch = await structured(deps.llm, model).ainvoke([system, *history(state)])
        except (
            OutputParserException,
            ValidationError,
        ) as e:  # malformed model output is fed back as a validation error
            return {"draft": None, "attempts": attempts, "errors": [f"output did not match the WorldPatch schema: {e}"]}
        return {"draft": dump_draft(patch), "attempts": attempts, "errors": []}

    async def validate(state: AgentState) -> dict:
        result = await final_checks(state)
        if state.get("mode") == "build" and result.get("errors"):
            # the steps kept for a retry made a world these checks reject: a retry builds them again
            brief = await deps.repo.get_brief(state["project_id"])
            await deps.repo.save_brief(state["project_id"], brief.model_copy(update={"built_steps": {}}))
        return result

    async def final_checks(state: AgentState) -> dict:
        if state.get("draft") is None:
            return {}
        _, world = await deps.repo.get_state(state["project_id"])
        patch = WorldPatch.model_validate(state["draft"])
        try:
            built = apply_patch(world, patch)
        except PatchError as e:
            return {"errors": e.errors}
        if state.get("mode") != "build":
            return {"errors": [], "adds": [m.name for m in built.mechanics.values() if m.id not in world.mechanics]}
        errors = []
        if not any(e.type == "hero" for e in built.entities.values()):
            errors.append("the first build needs a hero entity for the player character")
        if not built.quests:
            errors.append("the first build needs the main quest (ADD_QUEST)")
        return {"errors": errors, "adds": []}

    def after_validate(state: AgentState) -> str:
        if state.get("errors"):
            return "draft_patch" if state["attempts"] < deps.max_draft_attempts else "respond"
        if WorldPatch.model_validate(state["draft"]).destructive_ops or state.get("adds"):
            return "confirm"
        return "commit"

    async def confirm(state: AgentState) -> dict:
        patch = WorldPatch.model_validate(state["draft"])
        reply = interrupt(
            {
                "type": "confirm",
                "summary": patch.summary,
                "destructive_ops": [op.model_dump(mode="json") for op in patch.destructive_ops],
                "adds": state.get("adds", []),
            }
        )
        return {} if _is_approval(reply) else {"outcome": {"status": "cancelled"}}

    def after_confirm(state: AgentState) -> str:
        return "respond" if state.get("outcome") else "commit"

    async def sort_requests(pid: str, patch: WorldPatch, built: WorldState) -> list[Request]:
        """Each new request with its kind, saved on its op; a failure leaves it for Generate to sort."""
        ops = [op for op in patch.ops if isinstance(op, AddRequest)]
        if not ops:
            return []
        try:
            game = await deps.current_game(pid) if deps.current_game else None
            for op in ops:
                request = Request(id=uuid.uuid4().hex[:8], module=op.module, text=op.text)
                op.classified = await classify(request, game, list(built.mechanics.values()), deps.fast_llm or deps.llm)
        except Exception:
            log.warning("sorting requests failed; Generate sorts them", exc_info=True)
        return [op.classified or Request(module=op.module, text=op.text) for op in ops]

    async def commit(state: AgentState) -> dict:
        pid = state["project_id"]
        patch = WorldPatch.model_validate(state["draft"])
        _, world = await deps.repo.get_state(pid)
        try:  # the world may have changed in another chat while a deletion waited for approval
            after = apply_patch(world, patch)
            requests = await sort_requests(pid, patch, after)
            version = await deps.repo.commit_patch(pid, patch.model_copy(update={"source": state.get("thread_id")}))
        except PatchError as e:
            return {"outcome": {"status": "failed", "errors": e.errors}}
        built = {}
        if state.get("mode") == "build":
            brief = CreativeBrief.model_validate(state["brief"]).model_copy(
                update={"status": "built", "built_steps": {}}
            )
            await deps.repo.save_brief(pid, brief)
            built = {"brief": brief.model_dump(mode="json")}
        elif plan := state["draft"].get("plan"):
            # the saved plan, not this chat's copy, which other chats may have changed since
            brief = await deps.repo.get_brief(pid) or CreativeBrief(status="built")
            brief = brief.merge(BriefFields.model_validate(plan))
            try:
                await deps.repo.save_brief(pid, brief)
                built = {"brief": brief.model_dump(mode="json")}
            except Exception:  # the patch is already saved; never re-run the commit
                log.warning("plan update failed after committing v%s", version, exc_info=True)
        _, world = await deps.repo.get_state(pid)
        try:
            await deps.memory.index_rules(pid, list(world.rules.values()))
        except Exception:  # the patch is already saved; never re-run the commit
            log.warning("rule indexing failed after committing v%s", version, exc_info=True)
        if deps.on_commit:
            await deps.on_commit(pid, version, patch)
        ops = prompts.describe_ops(patch.model_dump(mode="json")["ops"])
        sorted_requests = [r.model_dump(mode="json") for r in requests]
        outcome = {"status": "committed", "version": version, "summary": patch.summary, "ops": ops}
        return {"outcome": outcome | {"requests": sorted_requests}, **built}

    async def respond(state: AgentState) -> dict:
        outcome = state.get("outcome") or {"status": "failed", "errors": state.get("errors", [])}
        match outcome["status"]:
            case "committed" if state.get("mode") == "build":
                text = (
                    f"Your world is ready! {outcome['summary']}\n\n"
                    "Explore it, then tell me what you'd like to change or add next."
                )
            case "committed":
                text = f"Done. {outcome['summary']} (saved as version {outcome['version']})"
                text += _next_generate([Request.model_validate(r) for r in outcome.get("requests", [])])
            case "cancelled":
                text = "Okay, I left the world unchanged."
            case _ if state.get("mode") == "build":
                errors = "\n".join(f"- {e}" for e in outcome.get("errors", []))
                text = f"I hit a snag building the world from the plan:\n{errors}\nSay 'build it' to retry, or adjust the plan."
            case _:
                errors = "\n".join(f"- {e}" for e in outcome.get("errors", []))
                text = f"I couldn't turn that into a valid change:\n{errors}\nCould you rephrase or give more detail?"
        return {"messages": [AIMessage(text)], "outcome": outcome}

    g = StateGraph(AgentState)
    for name, fn in [
        ("load_context", load_context),
        ("plan", plan),
        ("route", route),
        ("clarify", clarify),
        ("answer", answer),
        ("draft_patch", draft_patch),
        ("validate", validate),
        ("confirm", confirm),
        ("commit", commit),
        ("respond", respond),
    ]:
        # commit writes a new version, so a retry would duplicate it.
        g.add_node(name, fn, retry_policy=None if name == "commit" else GEMINI_RETRY)
    g.add_edge(START, "load_context")
    g.add_conditional_edges("load_context", after_load, ["plan", "route"])
    g.add_conditional_edges("plan", after_plan, ["draft_patch", END])
    g.add_conditional_edges("route", after_route, ["clarify", "draft_patch", "answer"])
    g.add_edge("clarify", "load_context")
    g.add_edge("answer", END)
    g.add_edge("draft_patch", "validate")
    g.add_conditional_edges("validate", after_validate, ["draft_patch", "respond", "confirm", "commit"])
    g.add_conditional_edges("confirm", after_confirm, ["respond", "commit"])
    g.add_edge("commit", "respond")
    g.add_edge("respond", END)
    return g.compile(checkpointer=checkpointer)
