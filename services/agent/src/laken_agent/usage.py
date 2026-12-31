"""Gemini token usage, counted per Generate job or director turn from each call's usage_metadata."""

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

log = logging.getLogger(__name__)
_tally: ContextVar[dict[str, dict[str, int]] | None] = ContextVar("gemini_usage", default=None)


class UsageCounter(BaseCallbackHandler):
    """Adds each call's tokens to the tally of the job or turn running it, and logs them."""

    run_inline = True

    def __init__(self, model: str):
        self.model = model

    def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        for gens in response.generations:
            for g in gens:
                u = getattr(getattr(g, "message", None), "usage_metadata", None)
                if u:
                    record(self.model, u)


def record(model: str, u: dict) -> None:
    cached = (u.get("input_token_details") or {}).get("cache_read", 0)
    reasoning = (u.get("output_token_details") or {}).get("reasoning", 0)
    log.info(
        "%s: %d in (%d cached), %d out (%d reasoning)",
        model,
        u.get("input_tokens", 0),
        cached,
        u.get("output_tokens", 0),
        reasoning,
    )
    tally = _tally.get()
    if tally is None:
        return
    t = tally.setdefault(model, {"calls": 0, "input": 0, "cached": 0, "output": 0, "reasoning": 0})
    t["calls"] += 1
    t["input"] += u.get("input_tokens", 0)
    t["cached"] += cached
    t["output"] += u.get("output_tokens", 0)
    t["reasoning"] += reasoning


@contextmanager
def counting():
    """Collects the tokens of every Gemini call made inside, per model."""
    tally: dict[str, dict[str, int]] = {}
    token = _tally.set(tally)
    try:
        yield tally
    finally:
        _tally.reset(token)
