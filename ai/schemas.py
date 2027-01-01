from __future__ import annotations

from enum import Enum
import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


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

    @model_validator(mode="before")
    @classmethod
    def _infer_should_update(cls, data: Any) -> Any:
        if isinstance(data, dict) and "should_update" not in data:
            if str(data.get("category", "")).strip() or str(data.get("topic", "")).strip():
                return {**data, "should_update": True}
        return data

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

    @model_validator(mode="before")
    @classmethod
    def _infer_should_save(cls, data: Any) -> Any:
        if isinstance(data, dict) and "should_save" not in data:
            if str(data.get("summary", "")).strip():
                return {**data, "should_save": True}
        return data


_LEAKED_OPENS_THREAD_RE = re.compile(
    r'[\s,;(\["\']*["\']?opens_thread["\']?\s*[:=]\s*(true|false)[\s,;\])"\']*',
    re.IGNORECASE,
)
_PUNCT_SPACE_RE = re.compile(r"\s+([?!.,])")


class ChatMessageOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    user: str
    tier: ViewerTier = ViewerTier.NEWCOMER
    archetype: Optional[Archetype] = None
    badges: list[str] = Field(default_factory=list)
    color: str = ""
    text: str
    opens_thread: bool = False

    @model_validator(mode="before")
    @classmethod
    def _strip_leaked_metadata(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        cleaned = dict(data)
        raw_text = cleaned.get("text")
        if raw_text is None:
            cleaned["text"] = ""
            return cleaned
        text = str(raw_text)
        matches = _LEAKED_OPENS_THREAD_RE.findall(text)
        if matches:
            text = _LEAKED_OPENS_THREAD_RE.sub(" ", text).strip()
            text = _PUNCT_SPACE_RE.sub(r"\1", text).rstrip(",; ").strip()
            cleaned["text"] = text
            if any(m.lower() == "true" for m in matches) and not cleaned.get("opens_thread"):
                cleaned["opens_thread"] = True
        return cleaned

    @field_validator("badges", mode="before")
    @classmethod
    def _coerce_badges(cls, v: Any) -> list[str]:
        return list(v) if isinstance(v, list) else []

    @field_validator("color", mode="before")
    @classmethod
    def _coerce_color(cls, v: Any) -> str:
        return str(v) if isinstance(v, str) else ""

    @field_validator("opens_thread", mode="before")
    @classmethod
    def _coerce_opens_thread(cls, v: Any) -> bool:
        return bool(v) if v is not None else False

    @field_validator("tier", mode="before")
    @classmethod
    def _coerce_tier(cls, v: Any) -> ViewerTier:
        try:
            return ViewerTier(v)
        except ValueError:
            return ViewerTier.NEWCOMER

    @field_validator("archetype", mode="before")
    @classmethod
    def _coerce_archetype(cls, v: Any) -> Optional[Archetype]:
        if v is None:
            return None
        try:
            return Archetype(v)
        except ValueError:
            return Archetype.HYPE


class LLMResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    skip: bool = False
    scene_summary: str = ""
    hype_delta: int = Field(default=0, ge=-50, le=50)
    stream_context_update: StreamContextUpdate = Field(default_factory=StreamContextUpdate)
    interaction_updates: list[InteractionUpdate] = Field(default_factory=list)
    memorable_moment: MemorableMoment = Field(default_factory=MemorableMoment)
    messages: list[ChatMessageOut] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _coerce_null_optionals(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        cleaned = dict(data)
        if cleaned.get("scene_summary") is None:
            cleaned["scene_summary"] = ""
        if cleaned.get("hype_delta") is None:
            cleaned["hype_delta"] = 0
        if cleaned.get("stream_context_update") is None:
            cleaned["stream_context_update"] = {}
        if cleaned.get("memorable_moment") is None:
            cleaned["memorable_moment"] = {}
        for list_key in ("interaction_updates", "messages", "events"):
            val = cleaned.get(list_key)
            if val is None:
                cleaned[list_key] = []
            elif isinstance(val, dict):
                cleaned[list_key] = [val]
        return cleaned


class WSMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: str
    payload: dict[str, Any] = Field(default_factory=dict)
