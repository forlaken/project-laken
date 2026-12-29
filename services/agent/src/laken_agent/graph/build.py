"""The Creative Director as a LangGraph state machine."""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import RetryPolicy, interrupt
from pydantic import BaseModel, ValidationError

from laken_agent.graph.structured import structured

from ..memory.semantic import SemanticMemory
from ..world.apply import PatchError, apply_patch
from ..world.repo import WorldRepo
from ..world.schema import WorldPatch
from . import prompts

HISTORY_WINDOW = 20
APPROVALS = {"y", "yes", "approve", "approved", "ok", "confirm", "do it"}


class RouteDecision(BaseModel):
    intent: Literal["answer", "edit", "clarify"]
    clarifying_question: str | None = None


class AgentState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    project_id: str
    context: dict
    route: dict
    draft: dict | None
    errors: list[str]
    attempts: int
    outcome: dict | None


@dataclass
class AgentDeps:
    llm: Any
    repo: WorldRepo
    memory: SemanticMemory
    on_commit: Callable[[str, int, WorldPatch], Awaitable[None]] | None = None
    max_draft_attempts: int = 3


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


def build_graph(deps: AgentDeps, checkpointer=None):
    def history(state: AgentState) -> list[AnyMessage]:
        return state["messages"][-HISTORY_WINDOW:]

    async def load_context(state: AgentState) -> dict:
        pid = state["project_id"]
        query = _last_human_text(state["messages"])
        version, world = await deps.repo.get_state(pid)
        rules = await deps.memory.relevant_rules(pid, query)
        try:
            props = await deps.memory.search_props(query, k=8) if query else []
        except Exception:  # prop suggestions are optional context
            log.warning("prop search failed; continuing without prop suggestions", exc_info=True)
            props = []
        return {
            "context": {
                "version": version,
                "world": prompts.dump_world(world),
                "rules": [r.model_dump() for r in rules],
                "props": [p.model_dump(include={"id", "name", "description"}) for p in props],
            },
            "draft": None,
            "errors": [],
            "attempts": 0,
            "outcome": None,
        }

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
        return {"messages": [msg]}

    async def draft_patch(state: AgentState) -> dict:
        attempts = state.get("attempts", 0) + 1
        system = SystemMessage(prompts.draft_prompt(state["context"], state.get("errors", [])))
        try:
            patch = await structured(deps.llm, WorldPatch).ainvoke([system, *history(state)])
        except (
            OutputParserException,
            ValidationError,
        ) as e:  # malformed model output is fed back as a validation error
            return {"draft": None, "attempts": attempts, "errors": [f"output did not match the WorldPatch schema: {e}"]}
        return {"draft": patch.model_dump(mode="json"), "attempts": attempts, "errors": []}

    async def validate(state: AgentState) -> dict:
        if state.get("draft") is None:
            return {}
        _, world = await deps.repo.get_state(state["project_id"])
        try:
            apply_patch(world, WorldPatch.model_validate(state["draft"]))
        except PatchError as e:
            return {"errors": e.errors}
        return {"errors": []}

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

    async def commit(state: AgentState) -> dict:
        pid = state["project_id"]
        patch = WorldPatch.model_validate(state["draft"])
        try:
            version = await deps.repo.commit_patch(pid, patch)
        except PatchError as e:
            return {"outcome": {"status": "failed", "errors": e.errors}}
        _, world = await deps.repo.get_state(pid)
        try:
            await deps.memory.index_rules(pid, list(world.rules.values()))
        except Exception:  # the patch is already saved; never re-run the commit
            log.warning("rule indexing failed after committing v%s", version, exc_info=True)
        if deps.on_commit:
            await deps.on_commit(pid, version, patch)
        return {"outcome": {"status": "committed", "version": version, "summary": patch.summary}}

    async def respond(state: AgentState) -> dict:
        outcome = state.get("outcome") or {"status": "failed", "errors": state.get("errors", [])}
        match outcome["status"]:
            case "committed":
                ops = prompts.describe_ops(state["draft"]["ops"])
                text = f"{outcome['summary']} (world v{outcome['version']})\n{ops}"
            case "cancelled":
                text = "Okay, I left the world unchanged."
            case _:
                errors = "\n".join(f"- {e}" for e in outcome.get("errors", []))
                text = f"I couldn't turn that into a valid change:\n{errors}\nCould you rephrase or give more detail?"
        return {"messages": [AIMessage(text)], "outcome": outcome}

    g = StateGraph(AgentState)
    for name, fn in [
        ("load_context", load_context),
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
    g.add_edge("load_context", "route")
    g.add_conditional_edges("route", after_route, ["clarify", "draft_patch", "answer"])
    g.add_edge("clarify", "load_context")
    g.add_edge("answer", END)
    g.add_edge("draft_patch", "validate")
    g.add_conditional_edges("validate", after_validate, ["draft_patch", "respond", "confirm", "commit"])
    g.add_conditional_edges("confirm", after_confirm, ["respond", "commit"])
    g.add_edge("commit", "respond")
    g.add_edge("respond", END)
    return g.compile(checkpointer=checkpointer)
