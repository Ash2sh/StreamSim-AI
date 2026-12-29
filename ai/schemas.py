from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ViewerTier(str, Enum):
    NEWCOMER = "newcomer"
    FAMILIAR = "familiar"
    REGULAR = "regular"
    MOD = "mod"


class Archetype(str, Enum):
    TROLL = "troll"
    HYPE = "hype"
    MOD = "mod"
    BACKSEATER = "backseater"
    SPAMMER = "spammer"
    WHOLESOME = "wholesome"
    CURIOUS = "curious"


class ChallengeAction(str, Enum):
    PROPOSE = "propose"
    COMPLETE = "complete"
    FAIL = "fail"


class StreamContext(BaseModel):
    model_config = ConfigDict(extra="ignore")

    category: str = "Just Chatting"
    topic: str = "Hanging out with chat"
    vibe: Literal["chill", "chaotic", "tryhard", "funny"] = "chill"


class StreamContextUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    should_update: bool = False
    category: str = ""
    topic: str = ""
    vibe: Literal["chill", "chaotic", "tryhard", "funny"] = "chill"

    @field_validator("vibe", mode="before")
    @classmethod
    def _coerce_vibe(cls, v: Any) -> str:
        allowed = {"chill", "chaotic", "tryhard", "funny"}
        return v if v in allowed else "chill"


class InteractionUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    user: str
    viewer_note: str = ""
    loyalty_boost: int = Field(default=2, ge=0, le=10)
    also_save_global_memory: bool = False
    global_summary: str = ""
    global_tags: list[str] = Field(default_factory=list)
    importance: int = Field(default=3, ge=1, le=5)


class MemorableMoment(BaseModel):
    model_config = ConfigDict(extra="ignore")

    should_save: bool = False
    summary: str = ""
    tags: list[str] = Field(default_factory=list)
    importance: int = Field(default=3, ge=1, le=5)


class ChatMessageOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    user: str
    tier: ViewerTier = ViewerTier.NEWCOMER
    archetype: Archetype = Archetype.HYPE
    badges: list[str] = Field(default_factory=list)
    color: str = "#9147FF"
    text: str
    opens_thread: bool = False

    @field_validator("tier", mode="before")
    @classmethod
    def _coerce_tier(cls, v: Any) -> ViewerTier:
        try:
            return ViewerTier(v)
        except ValueError:
            return ViewerTier.NEWCOMER

    @field_validator("archetype", mode="before")
    @classmethod
    def _coerce_archetype(cls, v: Any) -> Archetype:
        try:
            return Archetype(v)
        except ValueError:
            return Archetype.HYPE


class LLMResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    scene_summary: str = ""
    hype_delta: int = Field(default=0, ge=-50, le=50)
    stream_context_update: StreamContextUpdate = Field(default_factory=StreamContextUpdate)
    interaction_updates: list[InteractionUpdate] = Field(default_factory=list)
    memorable_moment: MemorableMoment = Field(default_factory=MemorableMoment)
    messages: list[ChatMessageOut] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)


class WSMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: str
    payload: dict[str, Any] = Field(default_factory=dict)
