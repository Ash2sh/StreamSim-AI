from __future__ import annotations

import random
import re
import time
import uuid
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from core.event_bus import EventBus
from core.features.base import BaseFeature
from core.state import ActivePoll, StreamState

_WORD_RE = re.compile(r"\w+", re.UNICODE)
_ORDINAL_MAP: dict[int, tuple[str, ...]] = {
    0: ("1", "#1", "first", "option 1", "первый", "первое", "первую", "вариант 1", "за 1"),
    1: ("2", "#2", "second", "option 2", "второй", "второе", "вторую", "вариант 2", "за 2"),
    2: ("3", "#3", "third", "option 3", "третий", "третье", "третью", "вариант 3", "за 3"),
    3: ("4", "#4", "fourth", "option 4", "четвертый", "четвертое", "четвертую", "вариант 4", "за 4"),
}
_ORDINAL_PATTERNS: dict[int, tuple[re.Pattern[str], ...]] = {
    idx: tuple(re.compile(rf"(?<!\w){re.escape(cue)}(?!\w)") for cue in cues)
    for idx, cues in _ORDINAL_MAP.items()
}


def match_poll_option(text: str, options: list[str]) -> Optional[int]:
    """Match live chat/speech text to a poll option index via option keywords or EN/RU vote cues."""
    clean = (text or "").strip().casefold()
    if not clean or not options:
        return None

    text_tokens = set(_WORD_RE.findall(clean))
    scores = [0.0 for _ in options]
    for idx, opt in enumerate(options):
        opt_low = (opt or "").strip().casefold()
        if not opt_low:
            continue
        if len(opt_low) >= 3 and re.search(rf"(?<!\w){re.escape(opt_low)}(?!\w)", clean):
            scores[idx] += 3.0
        else:
            opt_tokens = [t for t in _WORD_RE.findall(opt_low) if len(t) >= 3]
            overlap = sum(1 for t in opt_tokens if t in text_tokens)
            if overlap > 0:
                scores[idx] += 1.5 * overlap

        for pat in _ORDINAL_PATTERNS.get(idx, ()):
            if pat.search(clean):
                scores[idx] += 2.0

    best = max(scores)
    if best <= 0.0:
        return None
    winners = [i for i, s in enumerate(scores) if s == best]
    return winners[0] if len(winners) == 1 else None


class PollEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    question: str = Field(..., min_length=1, max_length=120)
    options: list[str] = Field(default_factory=list)
    duration_sec: int = 45


class PollsFeature(BaseFeature):
    event_type = "poll"

    def __init__(self, cooldown_sec: float = 90.0, wrapup_hold_sec: float = 8.0) -> None:
        self.cooldown_sec = max(10.0, float(cooldown_sec))
        self.wrapup_hold_sec = max(0.02, float(wrapup_hold_sec))
        self._bias_weights: dict[str, list[float]] = {}
        self._signal_boosts: dict[str, list[float]] = {}

    def prompt_instruction(self) -> str:
        return (
            '- "poll": {"type": "poll", "question": "Left or Right?", "options": ["Left", "Right"], "duration_sec": 45} '
            "— when the streamer asks chat to vote/choose between 2-4 options and no poll is active (respect cooldown), "
            "launch a real Twitch poll with 2-4 concise options."
        )

    def get_context_state(self, state: StreamState) -> dict[str, Any]:
        now = time.time()
        poll = state.active_poll
        if poll is not None:
            return {
                "status": "ended" if poll.ended else "active",
                "question": poll.question,
                "options": list(poll.options),
                "remaining_sec": 0 if poll.ended else max(0, int(round(poll.duration_sec - (now - poll.started_at)))),
            }
        since = round(now - state.last_poll_ended_at, 1) if state.last_poll_ended_at else 999.0
        return {
            "status": "none",
            "cooldown_ready": since >= self.cooldown_sec,
            "seconds_since_last": since,
        }

    async def handle(self, event: dict[str, Any], state: StreamState, bus: EventBus) -> None:
        if state.active_poll is not None:
            return
        now = time.time()
        if state.last_poll_ended_at and (now - state.last_poll_ended_at) < self.cooldown_sec:
            return

        parsed = PollEvent.model_validate(event)
        question = " ".join(parsed.question.split()).strip()
        if not question:
            return

        deduped: list[str] = []
        seen: set[str] = set()
        for raw_opt in parsed.options:
            opt = " ".join(str(raw_opt or "").split()).strip()[:48]
            if opt and opt.casefold() not in seen:
                seen.add(opt.casefold())
                deduped.append(opt)
            if len(deduped) >= 4:
                break
        if len(deduped) < 2:
            return

        dur = float(max(30, min(60, int(parsed.duration_sec))))
        poll_id = uuid.uuid4().hex[:8]
        poll = ActivePoll(
            poll_id=poll_id,
            question=question,
            options=deduped,
            votes=[0 for _ in deduped],
            started_at=now,
            duration_sec=dur,
        )
        state.active_poll = poll
        # Clear any stale weights from prior polls (e.g. after reset_context()) before storing new poll weights
        self._bias_weights.clear()
        self._signal_boosts.clear()
        # Subtle organic option weights so polls don't end in robotic exact ties
        self._bias_weights[poll_id] = [random.uniform(0.75, 1.35) for _ in deduped]
        self._signal_boosts[poll_id] = [0.0 for _ in deduped]
        await bus.publish("ws.broadcast", {"type": "poll_update", "payload": poll.to_dict(now=now)})

    def record_signal(
        self,
        state: StreamState,
        text: str,
        weight: float = 1.0,
        cast_direct_vote: bool = False,
    ) -> Optional[int]:
        """Bias active poll voting toward options championed in live chat or streamer speech."""
        poll = state.active_poll
        if poll is None or poll.ended or not text:
            return None
        idx = match_poll_option(text, poll.options)
        if idx is None or idx >= len(poll.options):
            return None
        boosts = self._signal_boosts.setdefault(poll.poll_id, [0.0 for _ in poll.options])
        boosts[idx] = min(12.0, boosts[idx] + max(0.2, float(weight)))
        if cast_direct_vote:
            poll.votes[idx] += 1
        return idx

    async def on_tick(self, state: StreamState, bus: EventBus) -> None:
        poll = state.active_poll
        if poll is None:
            return
        now = time.time()

        if poll.ended:
            if (now - poll.resolved_at) >= self.wrapup_hold_sec:
                state.active_poll = None
                self._bias_weights.pop(poll.poll_id, None)
                self._signal_boosts.pop(poll.poll_id, None)
                await bus.publish("ws.broadcast", {"type": "poll_clear", "payload": {"poll_id": poll.poll_id}})
            return

        elapsed = now - poll.started_at
        if elapsed >= poll.duration_sec:
            poll.ended = True
            poll.resolved_at = now
            state.last_poll_ended_at = now
            max_votes = max(poll.votes) if poll.votes else 0
            poll.winner_index = poll.votes.index(max_votes) if poll.votes else 0
            winner_label = poll.options[poll.winner_index]
            await bus.publish("ws.broadcast", {"type": "poll_update", "payload": poll.to_dict(now=now)})
            await bus.publish(
                "ws.broadcast",
                {
                    "type": "system_toast",
                    "payload": {"message": f"Poll ended: {winner_label} wins ({max_votes} votes)!"},
                },
            )
            return

        # Simulate organic viewer voting burst weighted by real chat/speech consensus
        base_weights = self._bias_weights.get(poll.poll_id) or [1.0 for _ in poll.options]
        boosts = self._signal_boosts.get(poll.poll_id) or [0.0 for _ in poll.options]
        weights = [max(0.25, base_weights[i] + boosts[i]) for i in range(len(poll.options))]
        voter_budget = max(2, min(14, int(round(max(20, state.viewers) * 0.04))))
        picks = random.choices(range(len(poll.options)), weights=weights, k=random.randint(1, voter_budget))
        for idx in picks:
            poll.votes[idx] += 1
        if poll.poll_id in self._signal_boosts:
            self._signal_boosts[poll.poll_id] = [round(b * 0.94, 4) for b in boosts]
        await bus.publish("ws.broadcast", {"type": "poll_update", "payload": poll.to_dict(now=now)})
