from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from core.event_bus import EventBus
from core.features.polls import PollsFeature, match_poll_option
from core.state import StreamState


def test_polls_feature_starts_validates_and_enforces_cooldown() -> None:
    async def _run() -> None:
        bus = EventBus()
        state = StreamState()
        state.is_live = True
        state.viewers = 120
        events: list[dict] = []
        bus.subscribe("ws.broadcast", lambda p: events.append(p))

        feat = PollsFeature(cooldown_sec=90.0, wrapup_hold_sec=8.0)

        # Reject < 2 unique options
        await feat.handle({"question": "Go?", "options": ["Only one"]}, state, bus)
        assert state.active_poll is None

        # Start valid poll (clamps duration to [30, 60] and deduplicates options)
        await feat.handle(
            {
                "question": "Left or Right?",
                "options": ["Left", "Right", "left", "Middle"],
                "duration_sec": 15,
            },
            state,
            bus,
        )
        assert state.active_poll is not None
        assert state.active_poll.options == ["Left", "Right", "Middle"]
        assert state.active_poll.duration_sec == 30.0
        assert any(e.get("type") == "poll_update" for e in events)

        ctx = feat.get_context_state(state)
        assert ctx["status"] == "active"
        assert ctx["question"] == "Left or Right?"
        assert "Left" in ctx["options"]

        # Ignore second poll while active
        await feat.handle({"question": "Second?", "options": ["A", "B"]}, state, bus)
        assert state.active_poll.question == "Left or Right?"

        # Simulate completion -> cooldown blocks immediate restart
        state.active_poll = None
        state.last_poll_ended_at = 1_000_000_000_000.0  # far future -> definitely on cooldown
        await feat.handle({"question": "Too soon?", "options": ["A", "B"]}, state, bus)
        assert state.active_poll is None
        assert feat.get_context_state(state)["cooldown_ready"] is False

    asyncio.run(_run())


def test_polls_feature_tick_simulates_votes_resolves_winner_and_clears() -> None:
    async def _run() -> None:
        bus = EventBus()
        state = StreamState()
        state.is_live = True
        state.viewers = 80
        events: list[dict] = []
        bus.subscribe("ws.broadcast", lambda p: events.append(p))

        feat = PollsFeature(cooldown_sec=60.0, wrapup_hold_sec=0.05)
        await feat.handle({"question": "Boss or Loot?", "options": ["Boss", "Loot"], "duration_sec": 30}, state, bus)
        assert state.active_poll is not None

        # Run a tick while active -> votes should increase
        await feat.on_tick(state, bus)
        assert sum(state.active_poll.votes) > 0
        assert events[-1]["type"] == "poll_update"
        assert events[-1]["payload"]["ended"] is False

        # Force expiration -> resolves winner
        state.active_poll.votes = [12, 34]
        state.active_poll.started_at -= 35.0
        await feat.on_tick(state, bus)
        assert state.active_poll is not None
        assert state.active_poll.ended is True
        assert state.active_poll.winner_index == 1
        assert state.last_poll_ended_at > 0
        poll_updates = [e for e in events if e.get("type") == "poll_update"]
        assert poll_updates[-1]["payload"]["ended"] is True
        assert poll_updates[-1]["payload"]["winner_index"] == 1

        # Wait past wrapup_hold_sec -> next tick clears poll and broadcasts poll_clear
        await asyncio.sleep(0.08)
        await feat.on_tick(state, bus)
        assert state.active_poll is None
        assert events[-1]["type"] == "poll_clear"

    asyncio.run(_run())


def test_polls_widget_js_renders_and_clears_without_touching_chat_feed() -> None:
    widget_js = (Path(__file__).resolve().parent.parent / "overlay" / "web" / "widgets" / "polls.js").read_text(
        encoding="utf-8"
    )
    node_script = """
const handlers = {};
const pollSlot = {
  innerHTML: "",
  classList: {
    _set: new Set(["hidden"]),
    add(c) { this._set.add(c); },
    remove(c) { this._set.delete(c); },
    toggle(c, force) { if (force) this._set.add(c); else this._set.delete(c); },
    contains(c) { return this._set.has(c); }
  }
};
const chatFeed = { children: [] };
global.document = {
  getElementById(id) {
    if (id === "poll-slot") return pollSlot;
    if (id === "chat-feed") return chatFeed;
    return null;
  }
};
global.window = {
  OverlayWidgets: {
    register(name, fn) { handlers[name] = fn; },
    escapeHtml(s) {
      return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    }
  }
};
""" + widget_js + """
handlers["poll_update"]({
  poll_id: "p1",
  question: "Left or Right?",
  options: ["Left", "Right"],
  votes: [10, 30],
  percentages: [25, 75],
  total_votes: 40,
  remaining_sec: 18,
  ended: false,
  winner_index: null
});
const activeHtml = pollSlot.innerHTML;
const visibleWhileActive = !pollSlot.classList.contains("hidden");

handlers["poll_update"]({
  poll_id: "p1",
  question: "Left or Right?",
  options: ["Left", "Right"],
  votes: [10, 30],
  percentages: [25, 75],
  total_votes: 40,
  remaining_sec: 0,
  ended: true,
  winner_index: 1
});
const endedHtml = pollSlot.innerHTML;

handlers["poll_clear"]({});
const hiddenAfterClear = pollSlot.classList.contains("hidden");

console.log(JSON.stringify({
  visibleWhileActive,
  hasQuestion: activeHtml.includes("Left or Right?"),
  hasScaleX: activeHtml.includes("scaleX(0.75)"),
  hasWinnerClass: endedHtml.includes("is-winner"),
  hiddenAfterClear,
  chatFeedUntouched: chatFeed.children.length === 0
}));
"""
    proc = subprocess.run(["node", "-"], input=node_script, capture_output=True, text=True, check=True)
    res = json.loads(proc.stdout.strip())
    assert res == {
        "visibleWhileActive": True,
        "hasQuestion": True,
        "hasScaleX": True,
        "hasWinnerClass": True,
        "hiddenAfterClear": True,
        "chatFeedUntouched": True,
    }


def test_match_poll_option_and_chat_reactive_voting() -> None:
    opts = ["Boss", "Loot"]
    assert match_poll_option("go for Boss right now!", opts) == 0
    assert match_poll_option("definitely 2, grab the loot", opts) == 1
    assert match_poll_option("второй вариант точно", opts) == 1
    assert match_poll_option("за 1 голосую!", opts) == 0
    assert match_poll_option("just chilling here", opts) is None

    async def _run() -> None:
        bus = EventBus()
        state = StreamState()
        state.is_live = True
        state.viewers = 100
        feat = PollsFeature(cooldown_sec=90.0)
        await feat.handle({"question": "Boss or Loot?", "options": opts, "duration_sec": 45}, state, bus)

        # Chat and streamer strongly rally for Loot (index 1)
        for msg in ("2", "loot!", "второй вариант", "go loot", "за 2"):
            feat.record_signal(state, msg, weight=1.5, cast_direct_vote=True)
        feat.record_signal(state, "okay chat says loot, let's go loot", weight=2.0)

        for _ in range(8):
            await feat.on_tick(state, bus)

        assert state.active_poll is not None
        assert state.active_poll.votes[1] > state.active_poll.votes[0]

    asyncio.run(_run())
