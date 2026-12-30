"""The creative brief: what the planning interview must learn before the first world is built."""

from typing import Literal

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
    summarized: bool = Field(False, description="True if your reply presents the complete plan summary")
    reply: str = Field(description="Your conversational reply to the user")


class CreativeBrief(BriefFields):
    status: Literal["interviewing", "review", "built"] = "interviewing"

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
