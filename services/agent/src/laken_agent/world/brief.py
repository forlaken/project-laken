"""The creative brief: what the planning interview must learn before the first world is built."""

from typing import Any, Literal

from pydantic import BaseModel, Field


class BriefFields(BaseModel):
    title: str | None = Field(None, description="Working title of the game")
    premise: str | None = Field(None, description="One or two sentence elevator pitch")
    genre_tone: str | None = Field(None, description="Genre and emotional tone, e.g. cozy fantasy, eerie mystery")
    art_style: str | None = Field(None, description="Visual style, e.g. watercolor, cel-shaded, low-poly")
    setting: str | None = Field(None, description="The world: era, geography, culture")
    starting_area: str | None = Field(None, description="Where the player begins and what it looks like")
    player_character: str | None = Field(None, description="Who the player is")
    main_quest: str | None = Field(None, description="The player's main goal or first quest")
    key_characters: list[str] = Field(
        default_factory=list,
        description="Important NPCs the player meets (never the player character), one short description each",
    )
    mechanics: str | None = Field(
        None, description="The core gameplay: what the player does beyond exploring and talking, e.g. shooting hoops"
    )
    lore: str | None = Field(None, description="Optional: history, myths, factions")
    inspirations: str | None = Field(None, description="Optional: games, films or books to draw from")
    mood: str | None = Field(None, description="Optional: music, weather, time of day, atmosphere")
    scope: str | None = Field(None, description="Optional: how big the first version should be")
    notes: list[str] = Field(default_factory=list, description="Optional: any other ideas the user wants included")


REQUIRED = {
    "premise": "the premise",
    "genre_tone": "the genre and tone",
    "art_style": "the art style",
    "setting": "the setting",
    "starting_area": "the starting area",
    "player_character": "who the player is",
    "main_quest": "the main goal or first quest",
    "key_characters": "at least one key character",
    "mechanics": "the core gameplay",
}


class PlanTurn(BriefFields):
    """One planning turn: what the user's latest message adds to the brief, plus the director's reply."""

    ready_to_build: bool = Field(False, description="True only if the user is telling you to go ahead and build")
    keeps_plan: bool = Field(
        False, description="True if the user's latest message only says to build, adding or changing nothing"
    )
    summarized: bool = Field(False, description="True if your reply presents the complete plan summary")
    reply: str = Field(description="Your conversational reply to the user")


class DraftPlace(BaseModel):
    name: str = Field(description="What the place is called on a sign, e.g. 'Tackle shop', 'Harbour inn'")
    kind: str = Field(description="shop, home, service, venue or landmark")
    description: str = Field(description="What it is and looks like, in one line")
    sells: str = Field(default="", description="Shops only: what it sells")


class DraftPerson(BaseModel):
    role: str = Field(description="What they do here, e.g. 'baker', 'dock worker'; this is how townsfolk are known")
    character: str | None = Field(
        None, description="Only for the plan's key characters: their name as the plan gives it. Null for townsfolk"
    )
    routine: str = Field(description="Their day: where they work, wander or walk, and when")


class DraftArea(BaseModel):
    name: str
    description: str
    places: list[DraftPlace] = []
    people: list[DraftPerson] = []


class DraftChallenge(BaseModel):
    name: str = Field(description="e.g. 'Lakeside time trial', 'Biggest catch contest'")
    mechanic: str = Field(description="The plan's mechanic it uses")
    summary: str = Field(description="The goal, the difficulty, where it happens, who runs it (by role) and the reward")


class MechanicSpec(BaseModel):
    name: str = Field(description="The mechanic as the plan names it")
    spec: str = Field(
        description="Its design as a game designer writes it for a shipped game: layout and size, rules, controls, "
        "AI, HUD, progression, failure and reset, rewards, and the world pieces it needs"
    )


class WorldDraft(BaseModel):
    """The built-out world the plan proposes: what the first build places, shown to the user to approve."""

    areas: list[DraftArea]
    mechanics: list[MechanicSpec] = []
    challenges: list[DraftChallenge] = []
    questions: list[str] = Field(
        default=[],
        description="Story decisions only the user should make that the world or a mechanic needs, e.g. 'Who runs "
        "the race, and why does the town hold it?'",
    )

    def render(self) -> str:
        lines = ["**The world**"]
        for a in self.areas:
            lines.append(f"\n*{a.name}*: {a.description}")
            if a.places:
                places = "; ".join(
                    p.name + (f" ({p.kind}, sells {p.sells})" if p.sells else f" ({p.kind})") for p in a.places
                )
                lines.append(f"- Places: {places}")
            for p in a.people:
                lines.append(f"- {p.character + ', ' if p.character else ''}{p.role}: {p.routine}")
        if self.mechanics:
            lines.append("\n**How each mechanic is built**")
            lines += [f"- {m.name}: {m.spec}" for m in self.mechanics]
        if self.challenges:
            lines.append("\n**Challenges**")
            lines += [f"- {c.name} ({c.mechanic}): {c.summary}" for c in self.challenges]
        if self.questions:
            lines.append("\n**Story decisions for you** (or tell me to pick)")
            lines += [f"- {q}" for q in self.questions]
        return "\n".join(lines)


class CreativeBrief(BriefFields):
    status: Literal["interviewing", "review", "built"] = "interviewing"
    draft: WorldDraft | None = None
    # a failed build's finished steps, so a retry resumes at the failed step; 'for' names the plan they built
    built_steps: dict[str, Any] = {}

    def missing(self) -> list[str]:
        return [label for field, label in REQUIRED.items() if not getattr(self, field)]

    def merge(self, update: BriefFields) -> "CreativeBrief":
        changes = {k: v for k, v in update.model_dump(include=set(BriefFields.model_fields)).items() if v}
        return self.model_copy(update=changes)

    def render(self) -> str:
        lines = []
        for field in BriefFields.model_fields:
            value = getattr(self, field)
            if isinstance(value, list):
                value = "; ".join(value)
            lines.append(f"- {field}: {value or '(unknown)'}")
        return "\n".join(lines)
