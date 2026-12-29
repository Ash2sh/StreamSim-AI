from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.event_bus import EventBus
from media.sound import MediaQueue
from media.tts import VOICE_POOL, TTSGenerator


def test_tts_voice_pool_has_6_distinct_voices() -> None:
    assert len(VOICE_POOL) == 6
    assert len(set(VOICE_POOL.values())) == 6


async def test_tts_timeout_returns_none_gracefully(tmp_path: Path) -> None:
    async def slow_save(_text: str, _voice: str, _out: Path) -> None:
        await asyncio.sleep(1.0)

    gen = TTSGenerator(timeout_sec=0.05, saver=slow_save, temp_dir=tmp_path)
    res = await gen.synthesize("hello chat", voice_style="male_energetic")
    assert res is None


async def test_media_queue_serializes_donations_and_cleans_up_temp_files(tmp_path: Path) -> None:
    bus = EventBus()
    ws_events: list[tuple[str, dict]] = []
    bus.subscribe("ws.broadcast", lambda p: ws_events.append((p["type"], p["payload"])))

    timeline: list[str] = []

    async def fake_sfx(_path: Path, _vol: float) -> None:
        timeline.append("sfx")

    async def fake_tts_synth(text: str, voice_style: str) -> Path:
        p = tmp_path / f"tts_{len(timeline)}.mp3"
        p.write_bytes(b"ID3fake")
        timeline.append(f"synth:{text}")
        return p

    async def fake_tts_play(path: Path, _vol: float) -> None:
        assert path.exists()
        timeline.append(f"play:{path.name}")

    mixer_mock = MagicMock()
    mq = MediaQueue(
        bus=bus,
        mixer_init=mixer_mock,
        sfx_player=fake_sfx,
        tts_synth=fake_tts_synth,
        tts_player=fake_tts_play,
        post_sfx_pause=0.01,
        post_tts_hold=0.01,
    )
    mixer_mock.assert_called_once()
    await mq.start()

    await mq.enqueue(
        {"id": "d1", "user": "Alice", "amount": 5.0, "tier": "tier1", "voice_style": "female_warm", "text": "first", "gif_url": "/g1.webp"}
    )
    await mq.enqueue(
        {"id": "d2", "user": "Bob", "amount": 55.0, "tier": "tier3", "voice_style": "male_deep", "text": "second", "gif_url": "/g2.webp"}
    )

    await mq.join()
    await mq.stop()

    # Strict serialization: d1 fully completes before d2 starts
    types = [t for t, _ in ws_events]
    assert types == ["donation_show", "donation_hide", "donation_show", "donation_hide"]
    # Temp MP3s must be deleted immediately after playback
    assert list(tmp_path.glob("*.mp3")) == []


async def test_media_queue_continues_when_tts_fails_or_times_out(tmp_path: Path) -> None:
    bus = EventBus()
    ws_events: list[tuple[str, dict]] = []
    bus.subscribe("ws.broadcast", lambda p: ws_events.append((p["type"], p["payload"])))

    async def fake_sfx(_path: Path, _vol: float) -> None:
        return None

    async def failing_synth(_text: str, _voice: str) -> Path | None:
        return None

    mq = MediaQueue(
        bus=bus,
        mixer_init=MagicMock(),
        sfx_player=fake_sfx,
        tts_synth=failing_synth,
        tts_player=AsyncMock(),
        post_sfx_pause=0.01,
        post_tts_hold=0.01,
    )
    await mq.start()
    await mq.enqueue(
        {"id": "d_err", "user": "Eve", "amount": 20.0, "tier": "tier2", "voice_style": "male_energetic", "text": "hi", "gif_url": "/g.webp"}
    )
    await mq.join()
    await mq.stop()

    assert [t for t, _ in ws_events] == ["donation_show", "donation_hide"]


async def test_tts_rate_pitch_override_and_disabled_flags(tmp_path: Path) -> None:
    captured_calls: list[tuple[str, str, str, str]] = []

    async def fake_saver(text: str, voice: str, out: Path, rate: str = "+0%", pitch: str = "+0Hz") -> None:
        captured_calls.append((text, voice, rate, pitch))
        out.write_bytes(b"ID3ok")

    gen = TTSGenerator(saver=fake_saver, temp_dir=tmp_path)
    p = await gen.synthesize("hi", voice_style="male_energetic", rate="+15%", pitch="-5Hz", voice_override="en-US-AriaNeural")
    assert p is not None and p.exists()
    p.unlink()
    assert captured_calls == [("hi", "en-US-AriaNeural", "+15%", "-5Hz")]

    bus = EventBus()
    sfx_mock = AsyncMock()
    tts_mock = AsyncMock()
    mq = MediaQueue(
        bus=bus,
        mixer_init=MagicMock(),
        sfx_player=sfx_mock,
        tts_synth=tts_mock,
        tts_player=AsyncMock(),
        sfx_enabled=False,
        tts_enabled=False,
        post_sfx_pause=0.01,
        post_tts_hold=0.01,
    )
    await mq.start()
    await mq.enqueue({"id": "d_muted", "user": "Bob", "amount": 5.0, "tier": "tier1", "text": "muted"})
    await mq.join()
    await mq.stop()
    sfx_mock.assert_not_called()
    tts_mock.assert_not_called()
