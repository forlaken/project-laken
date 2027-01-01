import uuid
from datetime import UTC, datetime
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command
from pydantic import BaseModel

from ..world.topics import topic_of


class TurnResult(BaseModel):
    thread_id: str
    replies: list[str]
    phase: str | None = None
    interrupt: dict | None = None
    outcome: dict | None = None
    tokens: dict[str, dict[str, int]] = {}


class ChatMessage(BaseModel):
    role: str  # "user" or "director"
    text: str
    at: str | None = None  # when the user sent it; older messages have no time


class ChatHistory(BaseModel):
    messages: list[ChatMessage]
    interrupt: dict | None = None


class AgentRunner:
    """Runs one conversational turn and reports replies, pending interrupts, and commit outcomes."""

    def __init__(self, graph):
        self.graph = graph

    @staticmethod
    def _config(project_id: str, thread_id: str) -> dict:
        return {"configurable": {"thread_id": f"{project_id}:{thread_id}"}}

    async def _run(self, project_id: str, thread_id: str, payload: Any) -> TurnResult:
        config = self._config(project_id, thread_id)
        before = await self.graph.aget_state(config)
        seen = len(before.values.get("messages", [])) if before.values else 0
        await self.graph.ainvoke(payload, config)
        after = await self.graph.aget_state(config)
        new = after.values.get("messages", [])[seen:]
        pending = after.interrupts[0].value if after.interrupts else None
        return TurnResult(
            thread_id=thread_id,
            replies=[m.text for m in new if isinstance(m, AIMessage)],
            phase=(after.values.get("brief") or {}).get("status"),
            interrupt=pending,
            outcome=None if pending else after.values.get("outcome"),
        )

    async def send(self, project_id: str, message: str, thread_id: str | None = None) -> TurnResult:
        thread_id = thread_id or uuid.uuid4().hex[:12]
        topic = topic_of(thread_id)
        payload = {
            "project_id": project_id,
            "messages": [HumanMessage(message, additional_kwargs={"at": datetime.now(UTC).isoformat()})],
            "topic": topic and topic.model_dump(),
            "thread_id": thread_id,
        }
        return await self._run(project_id, thread_id, payload)

    async def resume(self, project_id: str, thread_id: str, value: Any) -> TurnResult:
        return await self._run(project_id, thread_id, Command(resume=value))

    async def history(self, project_id: str, thread_id: str) -> ChatHistory:
        """A chat's messages so far and the question or confirmation it is waiting on, if any."""
        state = await self.graph.aget_state(self._config(project_id, thread_id))
        said = [m for m in (state.values or {}).get("messages", []) if isinstance(m, HumanMessage | AIMessage)]
        return ChatHistory(
            messages=[
                ChatMessage(
                    role="user" if isinstance(m, HumanMessage) else "director",
                    text=m.text,
                    at=m.additional_kwargs.get("at"),
                )
                for m in said
            ],
            interrupt=state.interrupts[0].value if state.interrupts else None,
        )
