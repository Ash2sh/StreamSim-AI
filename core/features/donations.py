from __future__ import annotations

import json
import random
import time
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from config import resource_path
from core.event_bus import EventBus
from core.features.base import BaseFeature
from core.state import StreamState


class DonationEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    user: str = "Anonymous"
    amount: float = Field(default=5.0, ge=1.0, le=500.0)
    voice_style: str = "male_energetic"
    text: str = ""


def tier_for_amount(amount: float) -> str:
    if amount >= 50.0:
        return "tier3"
    if amount >= 15.0:
        return "tier2"
    return "tier1"


@lru_cache(maxsize=1)
def _load_gifs_manifest() -> dict[str, list[str]]:
    manifest_path = resource_path("overlay/web/assets/gifs/gifs_manifest.json")
    if manifest_path.exists():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): [str(u) for u in v] for k, v in data.items() if isinstance(v, list)}
        except Exception:
            pass
    return {}


def _pick_gif_for_tier(tier: str) -> str:
    choices = _load_gifs_manifest().get(tier, [])
    if choices:
        return random.choice(choices)
    return "/assets/emotes/Clap.webp"


class DonationsFeature(BaseFeature):
    event_type = "donation"

    def __init__(self, cooldown_sec: float = 20.0, cast: Any = None) -> None:
        self.cooldown_sec = cooldown_sec
        self.cast = cast

    def prompt_instruction(self) -> str:
        return (
            '- "donation": {"type": "donation", "user": "<viewer_username>", "amount": 15.0, '
            '"voice_style": "male_energetic|male_deep|male_calm|female_warm|female_hype|female_sassy", '
            '"text": "..."} — emit occasionally when something big happens; pick a variety of donors '
            'from known_viewers (~75-80% regulars/familiars, occasionally newcomers) and avoid picking '
            'feature_states.donation.last_donor back-to-back; respect cooldown.'
        )

    def get_context_state(self, state: StreamState) -> dict[str, Any]:
        since = time.time() - state.last_donation_at if state.last_donation_at else 999.0
        return {
            "donations_total": round(state.donations_total, 2),
            "cooldown_ready": since >= self.cooldown_sec,
            "last_donor": state.last_donation_user,
        }

    async def handle(self, event: dict[str, Any], state: StreamState, bus: EventBus) -> None:
        now = time.time()
        force = bool(event.get("_force", False))
        if not force and state.last_donation_at and (now - state.last_donation_at) < self.cooldown_sec:
            return
        parsed = DonationEvent.model_validate(event)
        voice_style = parsed.voice_style
        if self.cast is not None and hasattr(self.cast, "get_viewer"):
            existing = self.cast.get_viewer(parsed.user)
            if existing is not None and existing.voice_style:
                voice_style = existing.voice_style

        tier = tier_for_amount(parsed.amount)
        state.last_donation_at = now
        state.last_donation_user = parsed.user
        state.donations_total += parsed.amount
        state.adjust_hype(12 if tier == "tier3" else 6)

        await bus.publish(
            "donation.accepted",
            {
                "user": parsed.user,
                "amount": parsed.amount,
                "tier": tier,
                "voice_style": voice_style,
                "text": parsed.text,
                "gif_url": _pick_gif_for_tier(tier),
            },
        )
        await bus.publish("ws.broadcast", {"type": "state_update", "payload": state.to_ws_payload()})
