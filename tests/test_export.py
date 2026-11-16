import json
import zipfile
from datetime import UTC, datetime

import pytest

from lostknowledge.sources.export import ExportFormatError, ExportSource, read_export_bytes


def captures(doc):
    src = ExportSource(json.dumps(doc).encode())
    return src, list(src.iter_captures())


def test_parses_real_shape(export_doc):
    src, caps = captures(export_doc)
    assert src.report.counts == {"favorites": 3, "likes": 2}
    assert src.report.skipped == {"no video id in link": 1, "missing link": 1}
    assert src.report.collection_names == ["Recipes", "Travel"]
    fav = [c for c in caps if c.list == "favorites"]
    assert fav[0].video_id == "7000000000000000001"
    assert fav[0].saved_at == datetime(2026, 11, 2, 23, 1, 10, tzinfo=UTC)
    assert {c.source for c in caps} == {"export"}
    assert all(c.source_ref == src.source_ref for c in caps)


def test_sounds_are_ignored(export_doc):
    _, caps = captures(export_doc)
    assert all("music" not in c.url for c in caps)


def test_full_export_nesting_and_key_variants():
    doc = {"Your Activity": {"Favorite Videos": {"favorite_video_list": [
        {"DATE": "2024-01-01T00:00:00", "VideoLink": "https://www.tiktok.com/@a/video/7111111111111111111"}
    ]}}}
    src, caps = captures(doc)
    assert [c.video_id for c in caps] == ["7111111111111111111"]
    assert caps[0].saved_at == datetime(2024, 1, 1, tzinfo=UTC)


def test_bad_date_keeps_capture_without_date():
    doc = {"FavoriteVideoList": [{"Date": "yesterday", "Link": "https://www.tiktokv.com/share/video/7111111111111111111/"}]}
    src, caps = captures(doc)
    assert caps[0].saved_at is None
    assert "unparseable date (kept without date)" in src.report.skipped


def test_unknown_format_raises_with_keys():
    with pytest.raises(ExportFormatError, match="Profile"):
        ExportSource(json.dumps({"Profile": {}, "Comment": {}}).encode())


def test_invalid_json_raises():
    with pytest.raises(ExportFormatError, match="not valid JSON"):
        ExportSource(b"{nope")


def test_null_list_is_empty():
    src, caps = captures({"Favorite Videos": {"FavoriteVideoList": None}})
    assert caps == []


def test_like_cap_warning():
    likes = [{"date": "2026-01-01 00:00:00", "link": f"https://www.tiktokv.com/share/video/{7000000000000000000 + i}/"}
             for i in range(6000)]
    src, _ = captures({"Like List": {"ItemFavoriteList": likes}})
    assert any("6000" in w for w in src.report.warnings)


def test_reads_zip(tmp_path, export_path):
    z = tmp_path / "TikTok_Data_1.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(export_path, "user_data_tiktok.json")
    assert read_export_bytes(z) == export_path.read_bytes()


def test_hash_is_of_json_not_container(tmp_path, export_path):
    z = tmp_path / "e.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(export_path, "user_data_tiktok.json")
    assert ExportSource.from_path(z).source_ref == ExportSource.from_path(export_path).source_ref
