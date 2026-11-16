import pytest

from lostknowledge.importer import import_export
from lostknowledge.pipeline.index import IndexStage, reindex_all
from lostknowledge.pipeline.metadata import MetadataStage
from lostknowledge.pipeline.runner import RunConfig, Runner
from lostknowledge.search import search, to_fts_query
from tests.test_pipeline import FakeFetch, info

CAPTIONS = {
    "7000000000000000001": ("Budget travel tips for Japan #travel #japan", "wanderer"),
    "7000000000000000002": ("Best ramen in Tokyo, budget friendly #food", "foodie"),
    "6000000000000000003": ("How I learned Python in 30 days #coding", "devguy"),
    "7000000000000000004": ("Japanese study routine #japanese", "sensei"),
}


@pytest.fixture
def db(cfg, conn, export_path):
    import_export(cfg, conn, export_path)
    fetch = FakeFetch({vid: info(vid, desc=d, author=a) for vid, (d, a) in CAPTIONS.items()})
    Runner(conn, [MetadataStage(cfg.raw_dir, fetch), IndexStage()], RunConfig(base_delay=0),
           sleep=lambda s: None).run()
    return conn


def ids(hits):
    return [h.video_id[-1] for h in hits]


def test_query_sanitizing():
    assert to_fts_query('budget "japan" OR (trav') == '"budget"* "japan"* "OR"* "trav"*'
    assert to_fts_query("  ") == ""


def test_all_words_must_match(db):
    assert ids(search(db, "budget japan")) == ["1"]
    assert sorted(ids(search(db, "budget"))) == ["1", "2"]


def test_prefix_and_stemming(db):
    assert sorted(ids(search(db, "japan"))) == ["1", "4"]   # japan*, japanese
    assert ids(search(db, "learning")) == ["3"]              # porter: learning ~ learned


def test_hashtag_and_author(db):
    assert ids(search(db, "coding")) == ["3"]
    assert ids(search(db, "sensei")) == ["4"]


def test_filters(db):
    assert sorted(ids(search(db, "japan", lists=["likes"]))) == ["1", "4"]
    assert ids(search(db, "japan", lists=["favorites"])) == ["1"]
    assert ids(search(db, "budget", author="@foodie")) == ["2"]


def test_hit_fields(db):
    h = search(db, "ramen")[0]
    assert "[ramen]" in h.snippet.lower()
    assert h.lists == ["favorites"] and h.saved_at.startswith("2024-06-15")


def test_garbage_query_returns_nothing(db):
    assert search(db, "!!! ???") == []


def test_reindex_all(db):
    db.execute("DELETE FROM search")
    assert reindex_all(db) == 4
