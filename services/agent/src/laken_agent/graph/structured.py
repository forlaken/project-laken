"""Structured output for Gemini.

Gemini's response schema doesn't support `$ref`/`$defs`, `const`, `oneOf` or discriminators, which Pydantic emits for
nested models and tagged unions. LangChain drops `$defs` silently, so the model never sees the op shapes. We inline
the schema ourselves, then validate the returned JSON with Pydantic.
"""

from typing import Any

from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel

_DROP = {"$defs", "discriminator", "title", "default"}
# Number bounds and list lengths: Gemini rejects schemas with many of them as having "too many states".
_BOUNDS = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minItems", "maxItems"}


def gemini_schema(model: type[BaseModel], loose: bool = False) -> dict[str, Any]:
    """`model`'s JSON schema in the form Gemini accepts; `loose` leaves out bounds, which Pydantic still checks."""
    drop = _DROP | _BOUNDS if loose else _DROP
    root = model.model_json_schema()
    defs = root.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(n) for n in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return walk(defs[node["$ref"].rsplit("/", 1)[-1]])
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key in drop:
                continue
            if key == "const":
                out["enum"] = [value]
            elif key == "oneOf":
                out["anyOf"] = walk(value)
            elif key == "properties":
                out[key] = {name: walk(prop) for name, prop in value.items()}
            else:
                out[key] = walk(value)
        if "enum" in out and "type" not in out:
            out["type"] = "string"
        return out

    schema = walk(root)
    schema["title"] = model.__name__
    return schema


def structured[M: BaseModel](llm: Any, model: type[M], loose: bool = False) -> Runnable:
    """`llm.with_structured_output` that works for nested/union models on Gemini and returns a validated `model`.

    Pass `loose` for large nested models: Gemini then isn't told the bounds, and Pydantic rejects answers outside them.
    """
    raw = llm.with_structured_output(gemini_schema(model, loose), method="json_schema")
    return raw | RunnableLambda(lambda data: data if isinstance(data, model) else model.model_validate(data))
