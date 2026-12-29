import hashlib
import math
import re

from langchain_core.embeddings import Embeddings
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda


class ScriptedLLM:
    """Stands in for a chat model: returns queued answers and structured outputs per schema."""

    def __init__(self, structured: dict[type, list] | None = None, answers: list[str] | None = None):
        self.structured = {k: list(v) for k, v in (structured or {}).items()}
        self.answers = list(answers or [])
        self.calls: list[tuple[str, list]] = []

    def with_structured_output(self, schema: dict, **_):
        model = next(m for m in self.structured if m.__name__ == schema["title"])

        async def run(messages):
            self.calls.append((model.__name__, messages))
            item = self.structured[model].pop(0)
            if isinstance(item, Exception):
                raise item
            return item.model_dump(mode="json") if isinstance(item, model) else item

        return RunnableLambda(run)

    async def ainvoke(self, messages, **_):
        self.calls.append(("answer", messages))
        return AIMessage(self.answers.pop(0))


class HashEmbedding(Embeddings):
    """Bag-of-words hashed into a fixed-size vector, so word overlap gives similarity without numpy or an API."""

    def __init__(self, size: int = 64):
        self.size = size

    def embed_query(self, text: str) -> list[float]:
        v = [0.0] * self.size
        for word in re.findall(r"[a-z]+", text.lower()):
            v[int(hashlib.md5(word.encode()).hexdigest(), 16) % self.size] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(t) for t in texts]
