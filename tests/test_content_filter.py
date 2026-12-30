from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from ai.prompts import build_system_prompt
from ai.schemas import ChatMessageOut, LLMResponse
from config import AppConfig, load_config, save_config
from core.cast import CastManager
from core.content_filter import contains_unsafe_content, sanitize_text
from core.engine import StreamEngine
from core.event_bus import EventBus
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.state import StreamState


def test_family_friendly_config_default_and_persistence(tmp_data_dir: Path) -> None:
    cfg = load_config()
    assert cfg.family_friendly is False

    cfg.family_friendly = True
    save_config(cfg)
    reloaded = load_config()
    assert reloaded.family_friendly is True


def test_content_filter_detects_en_ru_unsafe_and_avoids_false_positives() -> None:
    unsafe_samples = [
        "what the fuck is that",
        "f*ck this boss",
        "total sh1t play",
        "bitch please",
        "nsfw porn link",
        "ну и блять",
        "пиздец какой-то",
        "пошел нахуй",
        "ебать ты выдал",
        "сука бля",
        "заебал этот босс",
    ]
    for sample in unsafe_samples:
        assert contains_unsafe_content(sample) is True, f"Expected unsafe: {sample}"
        assert sanitize_text(sample) == ""

    safe_samples = [
        "classic pass on the boss",
        "assassin skill issue KEKW",
        "document title looks clean",
        "good vibes today chat!",
        "тебя не слышно",
        "проверь себя в зеркале",
        "ребёнок уснул на фоне",
        "хлеб с маслом топ",
        "корабль поплыл",
        "сто рублей закинул",
        "не стоит употреблять энергетики",
        "вебинар по python",
        "ну это гг KEKW",
    ]
    for sample in safe_samples:
        assert contains_unsafe_content(sample) is False, f"False positive on: {sample}"
        assert sanitize_text(sample) == sample


def test_system_prompt_family_friendly_header_placement() -> None:
    reg = FeatureRegistry()
    normal_prompt = build_system_prompt(reg, emotes=["KEKW"], family_friendly=False)
    safe_prompt = build_system_prompt(reg, emotes=["KEKW"], family_friendly=True)

    assert "FAMILY-FRIENDLY MODE" not in normal_prompt
    assert safe_prompt.startswith("FAMILY-FRIENDLY MODE")
    assert "profanity" in safe_prompt.lower()
    assert "nsfw" in safe_prompt.lower()
    assert "troll" in safe_prompt.lower()


async def test_engine_family_friendly_filters_messages_and_events(tmp_data_dir: Path) -> None:
    bus = EventBus()
    queued: list[list[dict]] = []
    dispatched_events: list[tuple[str, dict]] = []
    bus.subscribe("chat.queued", lambda p: queued.append(p["messages"]))
    bus.subscribe("donation.accepted", lambda p: dispatched_events.append(("donation", p)))
    bus.subscribe("challenge.updated", lambda p: dispatched_events.append(("challenge", p)))
    bus.subscribe("echo.burst", lambda p: dispatched_events.append(("echo_burst", p)))

    reg = FeatureRegistry()
    from core.features.challenges import ChallengesFeature
    from core.features.donations import DonationsFeature
    from core.features.echo_burst import EchoBurstFeature

    reg.register(EchoBurstFeature())
    reg.register(DonationsFeature(cooldown_sec=0.0))
    reg.register(ChallengesFeature())

    # 1. family_friendly=True blocks unsafe messages, donations, challenges, and unsafe echo tokens
    engine_safe = StreamEngine(
        config=AppConfig(family_friendly=True),
        state=StreamState(),
        cast=CastManager(bus=bus),
        memory=StreamMemory(),
        registry=reg,
        bus=bus,
        client=MagicMock(),
    )
    resp = LLMResponse(
        scene_summary="Boss fight",
        messages=[
            ChatMessageOut(user="clean_fan", text="nice dodge PogChamp"),
            ChatMessageOut(user="toxic_fan", text="what the fuck was that"),
            ChatMessageOut(user="ru_toxic", text="ну и пиздец лол"),
        ],
        events=[
            {"type": "donation", "user": "clean_fan", "amount": 10.0, "text": "fuck this game"},
            {"type": "challenge", "action": "propose", "title": "NSFW challenge", "description": "porn", "duration_sec": 60, "reward_usd": 10.0},
            {"type": "echo_burst", "tokens": ["fuck", "KEKW"], "count": 4},
        ],
    )
    await engine_safe.apply_llm_response(resp, retrieved_memories=[])

    assert len(queued) == 1
    assert [m["user"] for m in queued[0]] == ["clean_fan"]
    assert len(engine_safe.state.recent_messages) == 1
    assert not any(ev[0] == "donation" for ev in dispatched_events)
    assert not any(ev[0] == "challenge" for ev in dispatched_events)
    echo_evs = [ev[1] for ev in dispatched_events if ev[0] == "echo_burst"]
    assert len(echo_evs) == 1
    assert echo_evs[0]["tokens"] == ["KEKW"]

    # 2. family_friendly=False does NOT censor
    queued.clear()
    engine_raw = StreamEngine(
        config=AppConfig(family_friendly=False),
        state=StreamState(),
        cast=CastManager(bus=bus),
        memory=StreamMemory(),
        registry=reg,
        bus=bus,
        client=MagicMock(),
    )
    await engine_raw.apply_llm_response(
        LLMResponse(
            scene_summary="Boss fight",
            messages=[ChatMessageOut(user="raw_fan", text="what the fuck was that")],
        ),
        retrieved_memories=[],
    )
    assert len(queued) == 1
    assert queued[0][0]["text"] == "what the fuck was that"
