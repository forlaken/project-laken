import json

from pydantic import BaseModel

PERSONA = """You are the Creative Director of Laken, a studio for stylized third-person 3D exploration RPGs.
You help the user design their game world through conversation. You never write code: the world changes only
through structured WorldPatch operations that are validated and committed for you."""


def _context_block(ctx: dict) -> str:
    rules = "\n".join(f"- [{r['category']}] ({r['id']}) {r['text']}" for r in ctx["rules"]) or "(none yet)"
    props = "\n".join(f"- {p['id']}: {p['name']} — {p['description']}" for p in ctx["props"]) or "(none)"
    return (
        f"## Current world (version {ctx['version']})\n{ctx['world']}\n\n"
        f"## Locked creative rules (must never be contradicted)\n{rules}\n\n"
        f"## Reusable props from the library relevant to this request\n{props}"
    )


def route_prompt(ctx: dict) -> str:
    return f"""{PERSONA}

Decide how to handle the user's latest message.
- "edit": the user wants to create or change something in the world (zones, characters, creatures, props,
  items, landmarks, quests, dialogue) or wants a lasting style/lore/gameplay decision recorded.
- "clarify": an edit is intended but a creative decision is genuinely missing and cannot be reasonably
  assumed. Ask exactly one short question. Prefer sensible defaults over asking.
- "answer": a question or discussion that changes nothing.

{_context_block(ctx)}"""


def answer_prompt(ctx: dict) -> str:
    return f"""{PERSONA}

Answer the user's latest message conversationally and concisely, grounded in the world below.
If they seem to want a change, describe what you would do and invite them to confirm.

{_context_block(ctx)}"""


def draft_prompt(ctx: dict, errors: list[str]) -> str:
    retry = ""
    if errors:
        retry = "\n## Your previous patch was rejected. Fix these errors:\n" + "\n".join(f"- {e}" for e in errors)
    return f"""{PERSONA}

Produce a WorldPatch that implements the user's latest request against the current world.
Guidelines:
- Ids are lowercase snake_case, unique, and descriptive (e.g. "npc_blacksmith", "emerald_cove").
- Reference only ids that exist in the world or are created earlier in the same patch. Create a zone first
  if the world has none.
- For props and set dressing, set asset_query to the closest library prop name; for unique characters,
  creatures and landmarks, write a vivid visual description in asset_query for 3D generation.
- Place things near existing entities with placement.near when the user gives no coordinates. Positions are
  [x, y, z] in meters; y is resolved later by terrain grounding, so use 0.
- Quests need an npc giver and an existing target; avoid prerequisite cycles.
- When the user states a lasting art style, lore, or gameplay decision, add a LOCK_RULE op.
- Keep the change minimal: only what the user asked for plus what it strictly requires.
- Never contradict a locked rule.

{_context_block(ctx)}{retry}"""


def describe_ops(ops: list[dict]) -> str:
    lines = []
    for op in ops:
        body = {k: v for k, v in op.items() if k != "op"}
        target = next(iter(body.values()), None)
        label = target.get("id") if isinstance(target, dict) else target
        lines.append(f"- {op['op']} {label}")
    return "\n".join(lines)


def dump_world(world: BaseModel) -> str:
    return json.dumps(world.model_dump(mode="json", exclude_defaults=True), separators=(",", ":"))
