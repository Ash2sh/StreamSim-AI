from __future__ import annotations

from pathlib import Path

from core.usernames import UsernamePool


def test_username_pool_loads_real_csv_and_filters_streamers() -> None:
    pool = UsernamePool()
    assert len(pool.all_handles) >= 40000
    assert len(pool.streamer_handles) >= 25000
    assert len(pool.non_streamer_handles) >= 9000

    for _ in range(30):
        h = pool.sample_one(include_streamers=False)
        assert h
        assert pool.is_streamer(h) is False

    many = pool.sample_many(10, include_streamers=True, exclude={"xqc", "shroud"})
    assert len(many) == 10
    assert len(set(many)) == 10


def test_username_pool_missing_csv_falls_back_cleanly(tmp_path: Path) -> None:
    pool = UsernamePool(csv_path=tmp_path / "does_not_exist.csv")
    h = pool.sample_one(include_streamers=False)
    assert isinstance(h, str) and len(h) > 0


def test_username_pool_handles_excel_quoted_csv(tmp_path: Path) -> None:
    csv_file = tmp_path / "quoted.csv"
    csv_file.write_text(
        'username,is_streamer,source,category\n'
        '"quoted_non_streamer","false","excel, edited","Gaming"\n'
        '"quoted_streamer","true","twitch, export","Variety"\n',
        encoding="utf-8",
    )
    pool = UsernamePool(csv_path=csv_file)
    assert "quoted_non_streamer" in pool.non_streamer_handles
    assert "quoted_streamer" in pool.streamer_handles
    assert pool.is_streamer("quoted_streamer") is True
    assert pool.is_streamer("quoted_non_streamer") is False


def test_usernames_csv_compacted_to_two_columns_without_losing_handles() -> None:
    import csv

    csv_path = Path(__file__).resolve().parent.parent / "data" / "usernames.csv"
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        rows = list(reader)

    assert header == ["username", "is_streamer"]
    assert len(rows) == 40213
    pool = UsernamePool(csv_path=csv_path)
    assert len(pool.streamer_handles) == 30229
    assert len(pool.non_streamer_handles) == 9984
