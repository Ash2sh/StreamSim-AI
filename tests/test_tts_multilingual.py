from __future__ import annotations

import asyncio
from pathlib import Path

import edge_tts

from media.tts import TTSGenerator, VOICE_POOL, VOICE_POOL_RU, has_cyrillic, select_tts_voice


def test_has_cyrillic_and_select_tts_voice() -> None:
    assert has_cyrillic("Привет чат, спасибо за донат!") is True
    assert has_cyrillic("Дякую за стрім!") is True
    assert has_cyrillic("GG nice play PogChamp") is False
    assert has_cyrillic("Mixed Привет world") is True

    assert select_tts_voice("Привет чат!", voice_style="male_energetic") == VOICE_POOL_RU["male_energetic"]
    assert select_tts_voice("Привет чат!", voice_style="female_hype") == VOICE_POOL_RU["female_hype"]
    assert select_tts_voice("Hello chat!", voice_style="male_energetic") == VOICE_POOL["male_energetic"]
    assert select_tts_voice("Hello chat!", voice_style="female_hype") == VOICE_POOL["female_hype"]

    # Explicit voice_override: direct neural voice preserved, style override adapts to script
    assert select_tts_voice("Привет чат!", voice_override="en-US-AriaNeural") == "en-US-AriaNeural"
    assert select_tts_voice("Привет чат!", voice_override="female_warm") == VOICE_POOL_RU["female_warm"]


def test_tts_generator_synthesizes_russian_with_ru_voice_and_real_edge_tts_contract(tmp_path: Path) -> None:
    calls: list[tuple[str, str]] = []

    async def fake_saver(text: str, voice: str, out_path: Path, rate: str = "+0%", pitch: str = "+0Hz") -> None:
        calls.append((text, voice))
        out_path.write_bytes(b"ID3fakemp3data")

    gen = TTSGenerator(saver=fake_saver, temp_dir=tmp_path)
    out = asyncio.run(gen.synthesize("Спасибо за стрим, ты лучший!", voice_style="female_sassy"))
    assert out is not None and out.exists()
    assert calls == [("Спасибо за стрим, ты лучший!", VOICE_POOL_RU["female_sassy"])]

    # Real edge_tts.Communicate contract check (constructor + voice/rate/pitch)
    comm = edge_tts.Communicate(text="Привет чат!", voice=VOICE_POOL_RU["male_energetic"], rate="+0%", pitch="+0Hz")
    assert "BrianMultilingualNeural" in comm.tts_config.voice


def test_tts_generator_unlinks_zero_byte_temp_file(tmp_path: Path) -> None:
    created: list[Path] = []

    async def empty_saver(_text: str, _voice: str, out_path: Path, rate: str = "+0%", pitch: str = "+0Hz") -> None:
        out_path.write_bytes(b"")
        created.append(out_path)

    gen = TTSGenerator(saver=empty_saver, temp_dir=tmp_path)
    res = asyncio.run(gen.synthesize("hello chat"))
    assert res is None
    assert len(created) == 1
    assert not created[0].exists()
