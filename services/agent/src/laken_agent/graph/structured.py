"""Structured output for Gemini.

Gemini's response schema doesn't support `$ref`/`$defs`, `const`, `oneOf` or discriminators, which Pydantic emits for
nested models and tagged unions. LangChain drops `$defs` silently, so the model never sees the op shapes. We inline
the schema ourselves, then validate the returned JSON with Pydantic, first fixing the slips code can fix safely.
"""

import json
import logging
import re
from typing import Any

from langchain_core.exceptions import OutputParserException
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)

_DROP = {"$defs", "discriminator", "title", "default"}
# Number bounds and list lengths: Gemini rejects schemas with many of them as having "too many states".
_BOUNDS = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minItems", "maxItems"}
# A field the model must always write though saved data may lack it: json_schema_extra={REQUIRED: True}.
REQUIRED = "gemini_required"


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
            if key in drop or key == REQUIRED:
                continue
            if key == "const":
                out["enum"] = [value]
            elif key == "oneOf":
                out["anyOf"] = walk(value)
            elif key == "properties":
                out[key] = {name: walk(prop) for name, prop in value.items()}
                must = [name for name, prop in value.items() if prop.get(REQUIRED)]
                if must:
                    out["required"] = list(dict.fromkeys([*node.get("required", []), *must]))
            elif key == "required" and "required" in out:
                continue
            else:
                out[key] = walk(value)
        if "enum" in out and "type" not in out:
            out["type"] = "string"
        return out

    schema = walk(root)
    schema["title"] = model.__name__
    return schema


ID = r"^[a-z][a-z0-9_]{1,63}$"
_LIMITS = {"greater_than", "greater_than_equal", "less_than", "less_than_equal"}
# A runaway number the model got stuck writing: JSON can't read it, or it's far outside any field's range.
_RUNAWAY = re.compile(r"(?<![\w.\"])-?\d{20,}(?:\.\d+)?(?:[eE][-+]?\d+)?")


class UnfitReply(OutputParserException):
    """A reply that parsed but doesn't fit the model; `reply` is its JSON, for a retry to fix."""

    def __init__(self, error: ValidationError, reply: str):
        super().__init__(str(error), llm_output=reply)
        self.reply = reply


def _slug(s: str) -> str:
    s = re.sub(r"[^a-z0-9_]+", "_", s.lower()).strip("_")
    if not s[:1].isalpha():
        s = f"x_{s}"
    return (s if len(s) > 1 else f"{s}_x")[:64]


# Text the player reads: a name that happens to equal a malformed id stays as written.
_PROSE = {"name", "title", "description", "text", "summary", "line", "lines", "reward", "spec", "asset_query"}


def _rename(v: Any, old: str, new: str) -> Any:
    if isinstance(v, str):
        return new if v == old else v
    if isinstance(v, list):
        return [_rename(x, old, new) for x in v]
    if isinstance(v, dict):
        return {k: x if k in _PROSE else _rename(x, old, new) for k, x in v.items()}
    return v


def _walk(data: Any, loc: tuple) -> list[tuple[Any, Any]]:
    """The containers along `loc` with the key into each; union tags in `loc` aren't keys and are skipped."""
    path, node = [], data
    for i, k in enumerate(loc):
        if isinstance(node, list) and isinstance(k, int) and 0 <= k < len(node) or isinstance(node, dict) and k in node:
            path.append((node, k))
            node = node[k]
        elif i == len(loc) - 1 and isinstance(node, dict):
            path.append((node, k))
    return path


def _fix(data: Any, err: dict, dropped: set[tuple], fixes: list[str]) -> Any | None:
    """`data` with the slip behind `err` fixed, or None if code can't fix it without guessing content."""
    loc, kind, value = tuple(err["loc"]), err["type"], err.get("input")
    where = ".".join(map(str, loc))
    path = _walk(data, loc)
    if not path:
        return None
    parent, key = path[-1]
    if kind == "string_pattern_mismatch" and err.get("ctx", {}).get("pattern") == ID and isinstance(value, str):
        fixes.append(f"{where}: id {value!r} renamed {_slug(value)!r}")
        return _rename(data, value, _slug(value))  # everywhere, so what refers to it still does
    if value is None and kind in ("float_type", "int_type") and isinstance(parent, dict) and key in parent:
        del parent[key]  # a runaway number read as null: its default, or the entry goes with it
        dropped.add(loc)
        fixes.append(f"{where}: unreadable number removed")
        return data
    number = isinstance(value, int | float) and not isinstance(value, bool)
    if number and (kind in _LIMITS or abs(value) >= 1e9) and isinstance(parent, dict) and key in parent:
        bound = err.get("ctx", {})
        if abs(value) < 1e9 and ("ge" in bound or "le" in bound):
            parent[key] = bound.get("ge", bound.get("le"))
            fixes.append(f"{where}: {value} set to {parent[key]}")
        else:  # left out: its default, or the entry goes with it below
            del parent[key]
            dropped.add(loc)
            fixes.append(f"{where}: out-of-range {str(value)[:20]} removed")
        return data
    if kind == "missing" and loc in dropped:
        # A required number we removed: drop the list entry it was in (a schedule slot, say), never a whole op.
        for container, index in reversed(path[:-1]):
            if isinstance(container, list) and not (isinstance(data, dict) and container is data.get("ops")):
                del container[index]
                fixes.append(f"{where}: entry removed")
                return data
    return None


def validate[M: BaseModel](model: type[M], data: Any) -> M:
    """`data` as a `model`, after fixing what code can: out-of-range numbers and ids that break the id pattern."""
    fixes: list[str] = []
    dropped: set[tuple] = set()
    for _ in range(200):
        try:
            out = model.model_validate(data)
        except ValidationError as e:
            for err in e.errors():
                if (fixed := _fix(data, err, dropped, fixes)) is not None:
                    data = fixed
                    break
            else:
                raise
            continue
        if fixes:
            log.info("fixed %d slips in the %s", len(fixes), model.__name__, extra={"repaired": fixes})
        return out
    return model.model_validate(data)


def _read(out: Any) -> Any:
    """The model's JSON: parsed, or read again from its text after dropping runaway numbers JSON can't read."""
    if not (isinstance(out, dict) and {"raw", "parsed", "parsing_error"} <= out.keys()):
        return out
    if out["parsed"] is not None or out["parsing_error"] is None:
        return out["parsed"]
    content = out["raw"].content
    text = content if isinstance(content, str) else "".join(p.get("text", "") for p in content if isinstance(p, dict))
    try:
        return json.loads(_RUNAWAY.sub("null", text))
    except ValueError:
        raise out["parsing_error"] from None


def structured[M: BaseModel](llm: Any, model: type[M], loose: bool = False) -> Runnable:
    """`llm.with_structured_output` that works for nested/union models on Gemini and returns a validated `model`.

    Pass `loose` for large nested models: Gemini then isn't told the bounds, and Pydantic rejects answers outside them.
    """
    raw = llm.with_structured_output(gemini_schema(model, loose), method="json_schema", include_raw=True)

    def check(out: Any) -> M:
        data = _read(out)
        if isinstance(data, model):
            return data
        try:
            return validate(model, data)
        except ValidationError as e:  # readable but wrong: keep the reply, so a retry can fix it
            raise UnfitReply(e, json.dumps(data, default=str)) from e

    return raw | RunnableLambda(check)
