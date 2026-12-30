from __future__ import annotations

import random
from pathlib import Path

from core.cast import CastManager
from core.chat_effects import (
    build_greeting_wave,
    build_mood_echo_tokens,
    maybe_inject_typo,
    sample_organic_delay,
)


def test_sample_organic_delay_is_non_metronome_and_scaled() -> None:
    rng = random.Random(42)
    delays = [sample_organic_delay(hype=35, queue_len=3, chat_chaos=0.6, delay_scale=1.0, rng=rng) for _ in range(30)]
    assert len({round(d, 4) for d in delays}) >= 10
    assert all(d > 0.0 for d in delays)

    scaled = sample_organic_delay(hype=35, queue_len=3, chat_chaos=0.6, delay_scale=0.01, rng=random.Random(42))
    assert scaled < delays[0]


def test_build_mood_echo_tokens_matches_vibe_and_keeps_emotes_exact() -> None:
    funny = build_mood_echo_tokens("funny", rng=random.Random(1))
    tryhard = build_mood_echo_tokens("tryhard", rng=random.Random(1))
    chaotic = build_mood_echo_tokens("chaotic", rng=random.Random(1))
    chill = build_mood_echo_tokens("chill", rng=random.Random(1))

    assert any(t in funny for t in ("KEKW", "OMEGALUL", "LULW", "ICANT"))
    assert any(t in tryhard for t in ("PogChamp", "POGGERS", "GIGACHAD", "Clap", "EZ"))
    assert any(t in chaotic for t in ("monkaS", "OMEGALUL", "POGGERS"))
    assert any(t in chill for t in ("catJAM", "pepeJAM", "Clap"))

    ru_funny = build_mood_echo_tokens("funny", language="ru", rng=random.Random(1))
    assert any(any("а" <= ch <= "я" for ch in t.lower()) for t in ru_funny)
    assert "вайб" not in ru_funny


def test_maybe_inject_typo_transposes_plain_word_and_skips_emotes_mentions() -> None:
    rng = random.Random(7)
    emotes = {"KEKW", "PogChamp"}

    # Short words / emotes / @mentions are NOT mangled
    assert maybe_inject_typo("KEKW @alice hi!", emotes=emotes, rng=rng) is None

    # 5+ char plain word gets transposed + *correction
    res = maybe_inject_typo("that dodge was insane KEKW", emotes=emotes, rng=rng)
    assert res is not None
    typo_text, correction = res
    assert typo_text != "that dodge was insane KEKW"
    assert "KEKW" in typo_text
    assert correction.startswith("*")
    assert correction[1:] in ("dodge", "insane")


def test_build_greeting_wave_uses_live_cast_without_hardcoded_names(tmp_data_dir: Path) -> None:
    cast = CastManager()
    wave_en = build_greeting_wave(cast, language="en", include_streamers=False)
    wave_ru = build_greeting_wave(cast, language="ru", include_streamers=False)

    assert 3 <= len(wave_en) <= 4
    assert 3 <= len(wave_ru) <= 4
    old_hardcoded = {"kaizer_mod", "dante_btw", "ariavibes", "ryuu_fps", "mochi_irl"}
    assert all(m["user"] not in old_hardcoded for m in wave_en)
    assert sum(1 for m in wave_en if m["user"] in cast.viewers) >= 2
