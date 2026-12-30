from __future__ import annotations

from dataclasses import dataclass


def _clamp(val: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(val)))


@dataclass
class MoodTracker:
    """Lightweight multi-axis (energy, warmth, chaos) stream mood state."""

    energy: float = 0.35
    warmth: float = 0.50
    chaos: float = 0.25

    def reset(self) -> None:
        self.energy = 0.35
        self.warmth = 0.50
        self.chaos = 0.25

    def on_tick(
        self,
        *,
        hype_delta: int = 0,
        voice_volume: str = "normal",
        desktop_audio: str = "normal",
        has_donation: bool = False,
        message_count: int = 0,
    ) -> None:
        if hype_delta > 0:
            self.energy = _clamp(self.energy + min(0.18, hype_delta * 0.008))
            self.chaos = _clamp(self.chaos + min(0.14, hype_delta * 0.005))
        elif hype_delta < 0:
            self.energy = _clamp(self.energy + max(-0.10, hype_delta * 0.005))

        if voice_volume == "shouting":
            self.energy = _clamp(self.energy + 0.16)
            self.chaos = _clamp(self.chaos + 0.14)
        elif voice_volume == "loud":
            self.energy = _clamp(self.energy + 0.08)
        elif voice_volume == "whisper":
            self.energy = _clamp(self.energy - 0.06)
            self.warmth = _clamp(self.warmth + 0.08)

        if desktop_audio == "spike":
            self.energy = _clamp(self.energy + 0.14)
            self.chaos = _clamp(self.chaos + 0.10)
        elif desktop_audio == "loud_action":
            self.energy = _clamp(self.energy + 0.06)
        elif desktop_audio == "music":
            self.warmth = _clamp(self.warmth + 0.05)

        if has_donation:
            self.warmth = _clamp(self.warmth + 0.12)
            self.energy = _clamp(self.energy + 0.08)

        if message_count <= 2:
            self.decay(rate=0.04)

    def decay(self, rate: float = 0.05) -> None:
        r = max(0.01, min(0.5, float(rate)))
        self.energy += (0.35 - self.energy) * r
        self.warmth += (0.50 - self.warmth) * r
        self.chaos += (0.25 - self.chaos) * r

    def mood_label(self) -> str:
        if self.chaos >= 0.62 and self.energy >= 0.55:
            return "chaotic"
        if self.energy >= 0.65:
            return "hype"
        if self.warmth >= 0.65 and self.chaos < 0.45:
            return "warm"
        if self.energy <= 0.30:
            return "chill"
        return "focused"

    def suggested_temperature(self, base_temp: float) -> float:
        offset = ((self.chaos - 0.25) * 0.08) + ((self.energy - 0.35) * 0.04) - ((self.warmth - 0.50) * 0.03)
        offset = max(-0.08, min(0.08, offset))
        return round(max(0.0, min(1.5, float(base_temp) + offset)), 3)

    def to_context_dict(self) -> dict[str, object]:
        return {
            "label": self.mood_label(),
            "energy": round(self.energy, 2),
            "warmth": round(self.warmth, 2),
            "chaos": round(self.chaos, 2),
        }
