"""The Creative Director as a LangGraph state machine."""

import logging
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

from laken_agent.graph.structured import structured

from ..changes import classify
from ..memory.semantic import SemanticMemory
from ..world.apply import PatchError, apply_patch
from ..world.brief import BriefFields, CreativeBrief, PlanTurn
from ..world.repo import WorldRepo
from ..world.schema import AddRequest, Request, WorldPatch, WorldState
from ..world.topics import Topic, describe, scope_errors
from . import prompts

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
        return {
            "brief": brief.model_dump(mode="json"),
            "mode": "plan" if planning else "edit",
            "context": {
                "version": version,
                "world": prompts.dump_world(world),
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

    async def plan(state: AgentState) -> dict:
        pid = state["project_id"]
        brief = CreativeBrief.model_validate(state["brief"])
        turn = await structured(deps.llm, PlanTurn).ainvoke(
            [SystemMessage(prompts.plan_prompt(brief)), *history(state)]
        )
        summary_shown = brief.status == "review"
        brief = brief.merge(turn)
        complete = not brief.missing()
        # Build only once every required item is known and the user has seen the summary.
        if complete and turn.ready_to_build and summary_shown:
            await deps.repo.save_brief(pid, brief)
            context = {**state["context"], "props": await search_props(brief.render())}
            return {"brief": brief.model_dump(mode="json"), "mode": "build", "context": context}
        reply = turn.reply
        # When the user asks to build too early, the model's reply would claim a build that isn't happening.
        if turn.ready_to_build and not complete:
            reply = f"Before I build, I still need {', '.join(brief.missing())}. Tell me, or I can pick something."
        elif complete and turn.ready_to_build and not (summary_shown or turn.summarized):
            reply = _plan_summary(brief)
        reviewed = complete and (summary_shown or turn.summarized or reply != turn.reply)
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

    async def answer(state: AgentState) -> dict:
        msg = await deps.llm.ainvoke([SystemMessage(prompts.answer_prompt(state["context"])), *history(state)])
        return {"messages": [AIMessage(str(msg.text))]}

    async def draft_patch(state: AgentState) -> dict:
        attempts = state.get("attempts", 0) + 1
        errors = state.get("errors", [])
        brief = CreativeBrief.model_validate(state.get("brief") or {})
        if state.get("mode") == "build":
            model, system = (
                WorldPatch,
                SystemMessage(prompts.build_prompt(state["context"], brief, errors)),
            )
        else:
            model, system = (
                EditDraft,
                SystemMessage(prompts.draft_prompt(state["context"], brief, errors)),
            )
        try:
            patch = await structured(deps.llm, model).ainvoke([system, *history(state)])
        except (
            OutputParserException,
            ValidationError,
        ) as e:  # malformed model output is fed back as a validation error
            return {"draft": None, "attempts": attempts, "errors": [f"output did not match the WorldPatch schema: {e}"]}
        return {"draft": patch.model_dump(mode="json"), "attempts": attempts, "errors": []}

    def _out_of_scope(state: AgentState, world: WorldState, built: WorldState, patch: WorldPatch) -> list[str]:
        """In a topic chat's edits, one error per op outside its topic."""
        topic = state.get("topic")
        if not topic or state.get("mode") != "edit":
            return []
        return scope_errors(Topic.model_validate(topic), world, built, patch)

    async def validate(state: AgentState) -> dict:
        if state.get("draft") is None:
            return {}
        _, world = await deps.repo.get_state(state["project_id"])
        patch = WorldPatch.model_validate(state["draft"])
        try:
            built = apply_patch(world, patch)
        except PatchError as e:
            return {"errors": e.errors}
        errors = _out_of_scope(state, world, built, patch)
        if state.get("mode") == "build":
            if not any(e.type == "hero" for e in built.entities.values()):
                errors.append("the first build needs a hero entity for the player character")
            if not built.quests:
                errors.append("the first build needs the main quest (ADD_QUEST)")
        return {"errors": errors}

    def after_validate(state: AgentState) -> str:
        if state.get("errors"):
            return "draft_patch" if state["attempts"] < deps.max_draft_attempts else "respond"
        if WorldPatch.model_validate(state["draft"]).destructive_ops:
            return "confirm"
        return "commit"

    async def confirm(state: AgentState) -> dict:
        patch = WorldPatch.model_validate(state["draft"])
        reply = interrupt(
            {
                "type": "confirm",
                "summary": patch.summary,
                "destructive_ops": [op.model_dump(mode="json") for op in patch.destructive_ops],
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
            if errors := _out_of_scope(state, world, after, patch):
                return {"outcome": {"status": "failed", "errors": errors}}
            requests = await sort_requests(pid, patch, after)
            version = await deps.repo.commit_patch(pid, patch)
        except PatchError as e:
            return {"outcome": {"status": "failed", "errors": e.errors}}
        built = {}
        if state.get("mode") == "build":
            brief = CreativeBrief.model_validate(state["brief"]).model_copy(update={"status": "built"})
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
