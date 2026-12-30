from __future__ import annotations

from pathlib import Path

from core.cast import CastManager
from core.mood import MoodTracker
from core.state import StreamState
from core.voice_triggers import match_voice_trigger


def test_mood_tracker_bounds_updates_decay_and_temperature_modulation() -> None:
    mood = MoodTracker()
    assert 0.0 <= mood.energy <= 1.0
    assert 0.0 <= mood.warmth <= 1.0
    assert 0.0 <= mood.chaos <= 1.0

    # Hype + shouting + spike push energy & chaos up
    mood.on_tick(hype_delta=25, voice_volume="shouting", desktop_audio="spike", has_donation=True)
    assert mood.energy > 0.5
    assert mood.chaos > 0.4
    assert mood.warmth > 0.4
    assert mood.mood_label() in ("chaotic", "hype", "warm", "chill", "focused")

    # Temperature stays within +/- 0.08 of base_temp
    base = 0.85
    mod_t = mood.suggested_temperature(base)
    assert abs(mod_t - base) <= 0.08 + 1e-6

    # Decay trends gently back toward baseline
    before_e = mood.energy
    for _ in range(10):
        mood.decay()
    assert mood.energy < before_e

    ctx = mood.to_context_dict()
    assert set(ctx.keys()) == {"label", "energy", "warmth", "chaos"}


def test_voice_triggers_mic_check_poll_and_pause_ru_en(tmp_data_dir: Path) -> None:
    cast = CastManager()
    state = StreamState()

    # 1. RU & EN mic check
    r_ru = match_voice_trigger("ребят, меня слышно?", cast=cast, language="ru")
    assert r_ru is not None and r_ru.kind == "mic_check"
    assert 3 <= len(r_ru.messages) <= 4
    assert r_ru.skip_llm is True

    r_en = match_voice_trigger("can you hear me chat?", cast=cast, language="en")
    assert r_en is not None and r_en.kind == "mic_check"
    assert 3 <= len(r_en.messages) <= 4

    # 2. Quick A/B poll
    p_ru = match_voice_trigger("1 или 2 выбираем", cast=cast, language="ru")
    assert p_ru is not None and p_ru.kind == "poll"
    assert 4 <= len(p_ru.messages) <= 6

    p_en = match_voice_trigger("left or right?", cast=cast, language="en")
    assert p_en is not None and p_en.kind == "poll"
    assert 4 <= len(p_en.messages) <= 6

    # 3. Reading pause & resume
    pause_ru = match_voice_trigger("пауза чат, дайте почитать", cast=cast, language="ru")
    assert pause_ru is not None and pause_ru.kind == "pause"
    assert pause_ru.pause_chat is True

    pause_en = match_voice_trigger("hold on let me read this", cast=cast, language="en")
    assert pause_en is not None and pause_en.kind == "pause"
    assert pause_en.pause_chat is True

    resume_en = match_voice_trigger("okay resume chat", cast=cast, language="en")
    assert resume_en is not None and resume_en.kind == "resume"
    assert resume_en.pause_chat is False

    # State pause TTL
    state.set_chat_paused(True, ttl_sec=0.05)
    assert state.is_chat_paused() is True
    import time as _time
    _time.sleep(0.07)
    assert state.is_chat_paused() is False

    # Normal speech should NOT trigger
    assert match_voice_trigger("я сейчас пойду на босса", cast=cast, language="ru") is None
