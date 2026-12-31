"""The parts of a big world a request is about, so the director's prompts stay about the same size as it grows."""

import json
import re
from collections.abc import Iterable

from .schema import WorldState

FULL_UP_TO = 24_000  # characters of world JSON sent whole: about 6k tokens
COMMON = {"the", "and", "for", "with", "make", "more", "less", "add", "can", "all", "too", "not", "its", "his", "her"}
SECTIONS = ("entities", "quests", "dialogues", "mechanics", "goods", "shops")


def _json(value) -> str:
    return json.dumps(value, separators=(",", ":"))


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2} - COMMON


def focus_world(world: WorldState, text: str, ids: Iterable[str] = ()) -> str:
    """The world as JSON: whole while it's small; once big, in full only for what `text` names or the chat is
    about (`ids`) and what references or is referenced by those, then one line per record left out."""
    data = world.model_dump(mode="json", exclude_defaults=True)
    full = _json(data)
    if len(full) <= FULL_UP_TO:
        return full
    records = {(s, k): _json(v) for s in SECTIONS for k, v in data.get(s, {}).items()}
    words = _words(text)
    seeds = set(ids) | {
        k
        for s in SECTIONS
        for k, v in data.get(s, {}).items()
        if _words(f"{k.replace('_', ' ')} {v.get('name', '')}") & words
    }
    seeds &= {k for _, k in records}
    if not seeds:  # nothing named: a question about the whole game
        return full
    quoted = {k: f'"{k}"' for _, k in records}
    keep = set(seeds)
    for (_, k), j in records.items():
        if k in seeds:
            keep |= {other for other, q in quoted.items() if q in j}  # what a seed references
        elif any(quoted[s] in j for s in seeds):
            keep.add(k)  # what references a seed
    shown = {key: v for key, v in data.items() if key not in SECTIONS}
    shown |= {s: {k: v for k, v in data.get(s, {}).items() if k in keep} for s in SECTIONS if data.get(s)}
    rest = [
        f"- {s[:-1]} {k}" + (f": {v['name']}" if v.get("name") else "")
        for s in SECTIONS
        for k, v in data.get(s, {}).items()
        if k not in keep
    ]
    return (
        f"{_json(shown)}\n\nAlso in the world, not shown in full because this request isn't about them (leave them "
        "as they are; reference their ids only if needed):\n" + "\n".join(rest)
    )
