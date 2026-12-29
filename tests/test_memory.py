from __future__ import annotations

from pathlib import Path

from core.memory import StreamMemory


def test_memory_save_load_and_bm25_retrieval(tmp_data_dir: Path) -> None:
    mem = StreamMemory()
    mem.add_memory(
        summary="Streamer died to the first Goomba after bragging",
        tags=["mario", "goomba", "jinx"],
        importance=5,
    )
    mem.add_memory(
        summary="Beat Sans on the first try",
        tags=["undertale", "boss", "clutch"],
        importance=4,
    )
    mem.save()

    reloaded = StreamMemory()
    hits = reloaded.retrieve("mario goomba fail", top_k=2)
    assert len(hits) >= 1
    assert "Goomba" in hits[0]["summary"]


def test_memory_numpy_cosine_retrieval(tmp_data_dir: Path) -> None:
    mem = StreamMemory()
    mem.add_memory(
        summary="Spicy ramen challenge stream",
        tags=["food", "ramen"],
        importance=3,
        embedding=[1.0, 0.0, 0.0],
    )
    mem.add_memory(
        summary="Elden Ring Malenia victory",
        tags=["elden", "boss"],
        importance=3,
        embedding=[0.0, 1.0, 0.0],
    )

    hits = mem.retrieve("boss fight", query_embedding=[0.05, 0.99, 0.0], top_k=1)
    assert len(hits) == 1
    assert "Malenia" in hits[0]["summary"]


def test_memory_prunes_above_150_keeping_high_importance(tmp_data_dir: Path) -> None:
    mem = StreamMemory()
    mem.add_memory(summary="Core inside joke", tags=["lore"], importance=5)
    for i in range(160):
        mem.add_memory(summary=f"Minor event {i}", tags=["misc"], importance=1)

    assert len(mem.entries) <= 150
    summaries = {e.summary for e in mem.entries}
    assert "Core inside joke" in summaries


def test_memory_local_retrieval_matches_cyrillic_and_unicode(tmp_data_dir: Path) -> None:
    mem = StreamMemory()
    mem.add_memory(
        summary="Прошли уровень за две минуты",
        tags=["спидран"],
        importance=4,
    )
    mem.add_memory(
        summary="Стример пообещал пройти босса без урона",
        tags=["босс", "челлендж", "обещание"],
        importance=3,
    )
    mem.add_memory(
        summary="Café über challenge",
        tags=["café"],
        importance=3,
    )

    hits_ru = mem.retrieve("обещание босс без урона", top_k=1)
    assert len(hits_ru) == 1
    assert "пообещал" in hits_ru[0]["summary"]

    hits_upper = mem.retrieve("БОСС ЧЕЛЛЕНДЖ", top_k=1)
    assert len(hits_upper) == 1
    assert "босса" in hits_upper[0]["summary"]

    hits_uni = mem.retrieve("café", top_k=1)
    assert len(hits_uni) == 1
    assert "Café" in hits_uni[0]["summary"]


def test_memory_compound_tags_match_individual_tokens(tmp_data_dir: Path) -> None:
    mem = StreamMemory()
    mem.add_memory(summary="Unrelated filler", tags=["misc"], importance=5)
    mem.add_memory(summary="Cleared Malenia", tags=["no-hit", "boss fight", "без урона"], importance=2)

    assert "Malenia" in mem.retrieve("hit", top_k=1)[0]["summary"]
    assert "Malenia" in mem.retrieve("fight", top_k=1)[0]["summary"]
    assert "Malenia" in mem.retrieve("урона", top_k=1)[0]["summary"]


def test_memory_deduplicates_english_and_cyrillic_preserving_higher_importance(tmp_data_dir: Path) -> None:
    mem = StreamMemory()

    mem.add_memory("Streamer beat Malenia on first try", tags=["malenia", "boss"], importance=3)
    mem.add_memory("Streamer finally beat Malenia on the first try", tags=["malenia", "win"], importance=5)
    assert len(mem.entries) == 1
    assert mem.entries[0].importance == 5
    assert "win" in mem.entries[0].tags

    mem.add_memory("Стример прошёл босса без урона", tags=["босс", "без урона"], importance=2)
    mem.add_memory("Стример прошёл босса без урона с первой попытки", tags=["босс", "победа"], importance=4)
    assert len(mem.entries) == 2
    assert mem.entries[1].importance == 4
    assert "победа" in mem.entries[1].tags

    mem.add_memory("Streamer beat Radahn on first try", tags=["radahn", "boss"], importance=3)
    assert len(mem.entries) == 3
