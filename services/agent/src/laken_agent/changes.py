"""Sorting change requests by the least work the next Generate needs to build them.

When a request is saved, a fast model compares it with the current game's modules (game.py) and their adjustable
params and gives it a kind:

- tune: only params change; Generate sets the new values and play-tests them, with no code written;
- edit: the named modules are rewritten, the rest stay as they are;
- add: a new module is written against the existing ones;
- rebuild: everything is written again (a pivot such as a different genre).

Requests saved before the game's first build have no kind: the first build includes them.
"""

import json
import logging
from typing import Any

from langchain_core.exceptions import ModelRefusalError, OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field, ValidationError

from .graph import prompts
from .graph.structured import structured
from .manifest import GameModule
from .world.schema import GAME, Mechanic, Request, RequestKind, Setting

CORE, DIALOGUE = "core", "dialogue"
log = logging.getLogger(__name__)


def module_of(target: str) -> str:
    """The game module a request's or mechanic's id belongs to: on-foot walking and game-wide requests are core."""
    return CORE if target in (GAME, "walking") else target


class Classification(BaseModel):
    kind: RequestKind
    modules: list[str] = Field(default=[], description="The modules to rewrite (edit) or write (add)")
    settings: list[Setting] = Field(default=[], description="For a tune: the new param values")
    note: str = Field(description="One short sentence for the user: what the next Generate will change")


def index(game: GameModule) -> str:
    """The game's modules, their summaries and params, for prompts."""
    lines = []
    for m in game.modules:
        lines.append(f"- {m.name}: {m.summary}")
        lines += [f"  - puts game.{k} = {v}" for k, v in (m.exposes or {}).items()]
        lines += [
            f"  - {p.name} = {p.value:g}{p.unit and ' ' + p.unit} [{p.min:g} to {p.max:g}]: {p.description}"
            for p in m.params
        ]
    return "\n".join(lines)


def settle(request: Request, c: Classification, game: GameModule) -> Request:
    """`request` with `c` applied, kept consistent with what the game has: a tune needs real params in range."""
    names = {m.name for m in game.modules}
    params = {(m.name, p.name): p for m in game.modules for p in m.params}
    settings = [
        s.model_copy(update={"value": min(p.max, max(p.min, s.value))})
        for s in c.settings
        if (p := params.get((s.module, s.param)))
    ]
    home = module_of(request.module)
    kind, modules = c.kind, list(dict.fromkeys(c.modules))
    if kind == "tune" and not settings:
        kind = "edit"
    if kind == "edit":
        modules = [m for m in modules if m in names] or ([home] if home in names else [])
        if not modules:
            kind = "add"
    if kind == "add":
        modules = modules or [home]
    if kind == "tune":
        modules = sorted({s.module for s in settings})
    return request.model_copy(
        update={"kind": kind, "modules": modules, "settings": settings if kind == "tune" else [], "note": c.note}
    )


async def classify(request: Request, game: GameModule | None, mechanics: list[Mechanic], llm: Any) -> Request:
    """`request` with its kind, from the current game; without a game yet, the first build includes it."""
    if not game or not game.modules:
        return request.model_copy(update={"kind": None, "note": "It's built with the game's first version."})
    home = module_of(request.module)
    if home not in {m.name for m in game.modules}:  # a mechanic the game doesn't have yet
        c = Classification(kind="add", modules=[home], note="Its mechanic is added to the game as a new part.")
        return settle(request, c, game)
    task = (
        f"## Modules\n{index(game)}\n\n## Mechanics\n"
        + json.dumps([m.model_dump() for m in mechanics])
        + f"\n\n## Request (about {request.module}, whose module is {home})\n{request.text}"
    )
    try:
        c = await structured(llm, Classification).ainvoke([SystemMessage(prompts.CLASSIFY), HumanMessage(task)])
    except (OutputParserException, ValidationError, ModelRefusalError):
        log.warning("couldn't classify %r", request.text, exc_info=True)
        c = Classification(kind="edit", modules=[home], note=f"The {home} part is rewritten.")
    return settle(request, c, game)
