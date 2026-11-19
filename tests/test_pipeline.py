import json
from datetime import UTC, datetime, timedelta

import pytest

from lostknowledge.importer import import_export
from lostknowledge.pipeline.errors import ErrorKind, StageError, classify_ytdlp_error
from lostknowledge.pipeline.index import IndexStage
from lostknowledge.pipeline.metadata import MetadataStage, extract_fields
from lostknowledge.pipeline.runner import RunConfig, Runner, retry_failed

T0 = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
FAV_NEW, FAV_MID, FAV_OLD, LIKE_ONLY = (
    "7000000000000000001", "7000000000000000002", "6000000000000000003", "7000000000000000004")


def info(vid, desc="hello world #cooking #tips", author="chef"):
    return {"id": vid, "description": desc, "title": desc[:20], "uploader": author, "channel": author.title(),
            "track": "song", "artist": "band", "duration": 30, "timestamp": 1700000000,
            "formats": [{"url": "https://signed/expiring"}]}


class FakeFetch:
    """Maps video_id -> dict (success) or StageError (failure) or list of outcomes."""
    def __init__(self, outcomes=None, default=None):
        self.outcomes = outcomes or {}
        self.default = default
        self.calls = []

    def __call__(self, url):
        vid = url.rstrip("/").rsplit("/", 1)[-1]
        self.calls.append(vid)
        out = self.outcomes.get(vid, self.default if self.default is not None else info(vid))
        if isinstance(out, list):
            out = out.pop(0) if len(out) > 1 else out[0]
        if isinstance(out, BaseException):
            raise out
        return out


@pytest.fixture
def imported(cfg, conn, export_path):
    import_export(cfg, conn, export_path)
    return conn


def make_runner(conn, cfg, fetch, now=T0, **rc):
    clock = {"now": now}
    r = Runner(conn, [MetadataStage(cfg.raw_dir, fetch), IndexStage()],
               RunConfig(base_delay=0, **rc), sleep=lambda s: None, now=lambda: clock["now"])
    return r, clock


def states(conn, stage="metadata"):
    return {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT video_id, state, error_kind FROM stage_status WHERE stage = ?", (stage,))}


# ---- error classification -----------------------------------------------------

@pytest.mark.parametrize("msg,kind", [
    ("ERROR: [TikTok] 678: Your IP address is blocked from accessing this post", ErrorKind.UNAVAILABLE),
    ("ERROR: [TikTok] 1: You do not have permission to view this post. Log into an account", ErrorKind.PERMANENT),
    ("ERROR: [TikTok] 1: Video not available, status code 10231", ErrorKind.PERMANENT),
    ("ERROR: Unable to download webpage: HTTP Error 429: Too Many Requests", ErrorKind.TRANSIENT),
    ("ERROR: Unable to download webpage: <urlopen error timed out>", ErrorKind.TRANSIENT),
    ("ERROR: [TikTok] 1: Unable to extract universal data for rehydration", ErrorKind.TRANSIENT),
    ("ERROR: Unable to download webpage: Failed to perform, curl: (6) Could not resolve host: www.tiktok.com "
     "(Could not contact DNS servers)", ErrorKind.OFFLINE),
    ("ERROR: <urlopen error [Errno 8] nodename nor servname provided, or not known>", ErrorKind.OFFLINE),
    ("ERROR: [TikTok] 1: This post may not be comfortable for some audiences. Log in for access. "
     "Use --cookies-from-browser", ErrorKind.LOGIN_REQUIRED),
])
def test_classify(msg, kind):
    assert classify_ytdlp_error(msg).kind is kind


def test_message_is_trimmed():
    e = classify_ytdlp_error("ERROR: [TikTok] 7111111111111111111: Video not available, status code 10240; "
                             "please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out")
    assert str(e) == "Video not available, status code 10240"


def test_ansi_codes_are_stripped():
    e = classify_ytdlp_error("\x1b[0;31mERROR:\x1b[0m [TikTok] 7111111111111111111: You do not have permission to view this post")
    assert e.kind is ErrorKind.PERMANENT
    assert str(e) == "You do not have permission to view this post"


def test_index_runs_after_each_stage_and_on_interrupt(cfg, imported):
    fetch = FakeFetch({FAV_OLD: KeyboardInterrupt()})
    stats = make_runner(imported, cfg, fetch)[0].run()
    assert stats.stopped == "interrupted"
    # the two videos fetched before Ctrl-C are already searchable
    assert stats.done == {"metadata": 2, "index": 2}
    assert imported.execute("SELECT COUNT(*) FROM search").fetchone()[0] == 2


def test_rate_limit_flag():
    assert classify_ytdlp_error("HTTP Error 429: Too Many Requests").rate_limited
    assert not classify_ytdlp_error("timed out").rate_limited


def test_extract_fields():
    f = extract_fields(info("1", desc="Easy pasta #cooking #tips #cooking"))
    assert f["caption"] == "Easy pasta #cooking #tips #cooking"
    assert f["hashtags"] == "cooking tips"
    assert f["music"] == "song – band"
    assert f["author"] == "chef" and f["author_name"] == "Chef"
    assert f["posted_at"].startswith("2023-11-14")


def test_extract_fields_falls_back_to_title():
    assert extract_fields({"title": "only title"})["caption"] == "only title"


# ---- happy path ------------------------------------------------------------------

def test_sync_fetches_indexes_and_saves_slim_raw(cfg, imported):
    fetch = FakeFetch()
    r, _ = make_runner(imported, cfg, fetch)
    stats = r.run()
    assert stats.done == {"metadata": 4, "index": 4}
    v = imported.execute("SELECT * FROM videos WHERE video_id = ?", (FAV_NEW,)).fetchone()
    assert v["author"] == "chef" and v["availability"] == "available" and v["hashtags"] == "cooking tips"
    raw = json.loads((cfg.raw_dir / f"{FAV_NEW}.info.json").read_text())
    assert "formats" not in raw and raw["id"] == FAV_NEW
    assert imported.execute("SELECT COUNT(*) FROM search").fetchone()[0] == 4


def test_order_is_favorites_newest_first_then_likes(cfg, imported):
    fetch = FakeFetch()
    make_runner(imported, cfg, fetch)[0].run()
    assert fetch.calls == [FAV_NEW, FAV_MID, FAV_OLD, LIKE_ONLY]


def test_list_filter_and_limit(cfg, imported):
    fetch = FakeFetch()
    r, _ = make_runner(imported, cfg, fetch)
    r.run(lists=["likes"], limit=1)
    assert fetch.calls == [FAV_NEW]  # in both lists; newest like
    r.run(lists=["likes"])
    assert fetch.calls == [FAV_NEW, LIKE_ONLY]


def test_rerun_is_noop(cfg, imported):
    fetch = FakeFetch()
    make_runner(imported, cfg, fetch)[0].run()
    stats = make_runner(imported, cfg, fetch)[0].run()
    assert stats.done == {} and len(fetch.calls) == 4


# ---- failures --------------------------------------------------------------------

def test_transient_backoff_then_success(cfg, imported):
    err = StageError(ErrorKind.TRANSIENT, "timed out")
    fetch = FakeFetch({FAV_NEW: [err, info(FAV_NEW)]})
    r, clock = make_runner(imported, cfg, fetch)
    stats = r.run(stages=["metadata"])
    assert stats.retry_later == 1
    row = imported.execute("SELECT * FROM stage_status WHERE video_id=? AND stage='metadata'", (FAV_NEW,)).fetchone()
    assert row["state"] == "pending" and row["next_attempt_at"] == (T0 + timedelta(seconds=60)).isoformat()
    # not due yet
    assert make_runner(imported, cfg, fetch, now=T0)[0].run(stages=["metadata"]).done == {}
    later = make_runner(imported, cfg, fetch, now=T0 + timedelta(minutes=2))[0].run(stages=["metadata"])
    assert later.done == {"metadata": 1}


def test_gives_up_after_max_attempts(cfg, imported):
    fetch = FakeFetch({FAV_NEW: StageError(ErrorKind.TRANSIENT, "boom")})
    t = T0
    for _ in range(3):
        make_runner(imported, cfg, fetch, now=t, max_attempts=3)[0].run(stages=["metadata"])
        t += timedelta(days=1)
    assert states(imported)[FAV_NEW] == ("failed", "transient")
    assert retry_failed(imported) == 1
    assert states(imported)[FAV_NEW][0] == "pending"


def test_permanent_marks_unavailable_and_skips_index(cfg, imported):
    fetch = FakeFetch({FAV_OLD: StageError(ErrorKind.PERMANENT, "private")})
    stats = make_runner(imported, cfg, fetch)[0].run()
    assert stats.permanent == 1
    assert states(imported)[FAV_OLD] == ("failed", "permanent")
    assert imported.execute("SELECT availability FROM videos WHERE video_id=?", (FAV_OLD,)).fetchone()[0] == "unavailable"
    assert FAV_OLD not in states(imported, "index")
    assert retry_failed(imported) == 0
    assert retry_failed(imported, include_permanent=True) == 1


def test_unexpected_exception_is_transient(cfg, imported):
    fetch = FakeFetch({FAV_NEW: ValueError("bug")})
    stats = make_runner(imported, cfg, fetch)[0].run(stages=["metadata"])
    assert stats.retry_later == 1 and stats.done == {"metadata": 3}


def test_transient_circuit_breaker(cfg, imported):
    fetch = FakeFetch(default=StageError(ErrorKind.TRANSIENT, "HTTP Error 503"))
    stats = make_runner(imported, cfg, fetch, transient_streak=2)[0].run()
    assert stats.stopped and "in a row" in stats.stopped
    assert len(fetch.calls) == 2


def _unavail():
    return StageError(ErrorKind.UNAVAILABLE, "10204")


def test_unavailable_streak_canary_ok_keeps_them_unavailable(cfg, imported):
    # newest works, next 3 are "10204"; canary (newest) still works -> they're really gone
    fetch = FakeFetch({FAV_MID: _unavail(), FAV_OLD: _unavail(), LIKE_ONLY: _unavail()})
    stats = make_runner(imported, cfg, fetch, unavailable_streak=3)[0].run(stages=["metadata"])
    assert stats.stopped is None and stats.unavailable == 3
    assert fetch.calls[-1] == FAV_NEW  # canary
    assert states(imported)[FAV_OLD] == ("failed", "unavailable")


def test_unavailable_streak_canary_fails_means_ip_block(cfg, imported):
    fetch = FakeFetch({FAV_NEW: [info(FAV_NEW), _unavail()], FAV_MID: _unavail(),
                       FAV_OLD: _unavail(), LIKE_ONLY: _unavail()})
    stats = make_runner(imported, cfg, fetch, unavailable_streak=3)[0].run(stages=["metadata"])
    assert "blocking" in stats.stopped and stats.unavailable == 0
    st = states(imported)
    assert all(st[v] == ("pending", None) for v in (FAV_MID, FAV_OLD, LIKE_ONLY))
    assert imported.execute("SELECT COUNT(*) FROM videos WHERE availability='unavailable'").fetchone()[0] == 0
    att = imported.execute("SELECT attempts FROM stage_status WHERE video_id=? AND stage='metadata'", (FAV_MID,)).fetchone()[0]
    assert att == 0


def test_unavailable_with_no_known_good_video_stops(cfg, imported):
    fetch = FakeFetch(default=_unavail())
    stats = make_runner(imported, cfg, fetch, unavailable_streak=3)[0].run(stages=["metadata"])
    assert "blocking" in stats.stopped


# ---- interruption & recovery ---------------------------------------------------------

def test_keyboard_interrupt_releases_claim(cfg, imported):
    fetch = FakeFetch({FAV_MID: KeyboardInterrupt()})
    stats = make_runner(imported, cfg, fetch)[0].run(stages=["metadata"])
    assert stats.stopped == "interrupted" and stats.done == {"metadata": 1}
    row = imported.execute("SELECT state, attempts FROM stage_status WHERE video_id=? AND stage='metadata'", (FAV_MID,)).fetchone()
    assert tuple(row) == ("pending", 0)


def test_recover_resets_stale_running(cfg, imported):
    imported.execute("UPDATE stage_status SET state='running' WHERE video_id=?", (FAV_NEW,))
    r, _ = make_runner(imported, cfg, FakeFetch())
    assert r.recover() == 1
    assert r.run(stages=["metadata"]).done == {"metadata": 4}


def test_failed_apply_rolls_back(cfg, imported, monkeypatch):
    r, _ = make_runner(imported, cfg, FakeFetch())
    ms = r.handlers["metadata"]
    def bad_apply(conn, video, f):
        conn.execute("UPDATE videos SET caption='half-written' WHERE video_id=?", (video["video_id"],))
        raise RuntimeError("disk full")
    monkeypatch.setattr(ms, "apply", bad_apply)
    r.run(stages=["metadata"], limit=1)
    assert imported.execute("SELECT caption FROM videos WHERE video_id=?", (FAV_NEW,)).fetchone()[0] is None
    assert states(imported)[FAV_NEW] == ("pending", "transient")


def test_limit_does_not_apply_to_index(cfg, imported):
    stats = make_runner(imported, cfg, FakeFetch())[0].run(limit=2)
    assert stats.done == {"metadata": 2, "index": 2}
    stats = make_runner(imported, cfg, FakeFetch())[0].run(stages=["index"], limit=1)
    assert stats.done == {}
    imported.execute("UPDATE stage_status SET state='pending' WHERE stage='index'")
    assert make_runner(imported, cfg, FakeFetch())[0].run(stages=["index"], limit=1).done == {"index": 2}


def test_offline_stops_without_burning_attempts(cfg, imported):
    offline = StageError(ErrorKind.OFFLINE, "No internet connection")
    fetch = FakeFetch({FAV_MID: offline})
    stats = make_runner(imported, cfg, fetch)[0].run()
    assert "No internet" in stats.stopped
    row = imported.execute("SELECT state, attempts FROM stage_status WHERE video_id=? AND stage='metadata'", (FAV_MID,)).fetchone()
    assert tuple(row) == ("pending", 0)
    assert fetch.calls == [FAV_NEW, FAV_MID]
    # the one fetched before going offline is still searchable
    assert imported.execute("SELECT COUNT(*) FROM search").fetchone()[0] == 1


def test_login_required_fails_fast_without_marking_gone(cfg, imported):
    fetch = FakeFetch({FAV_MID: StageError(ErrorKind.LOGIN_REQUIRED, "Age-restricted")})
    stats = make_runner(imported, cfg, fetch)[0].run()
    assert stats.login_required == 1 and stats.stopped is None
    assert states(imported)[FAV_MID] == ("failed", "login_required")
    assert fetch.calls.count(FAV_MID) == 1
    assert imported.execute("SELECT availability FROM videos WHERE video_id=?", (FAV_MID,)).fetchone()[0] == "unknown"
    assert retry_failed(imported) == 0
    assert retry_failed(imported, include_permanent=True) == 1


def test_should_stop_stops_between_videos_and_still_indexes(cfg, imported):
    fetch = FakeFetch()
    calls = {"n": 0}
    def should_stop():
        calls["n"] += 1
        return calls["n"] > 2  # allow two videos, then stop
    r = Runner(imported, [MetadataStage(cfg.raw_dir, fetch), IndexStage()], RunConfig(base_delay=0),
               sleep=lambda s: None, now=lambda: T0, should_stop=should_stop)
    stats = r.run()
    assert stats.stopped == "stopped"
    assert stats.done == {"metadata": 2, "index": 2}  # final indexing ran despite the stop
    assert len(fetch.calls) == 2


def test_progress_reports(cfg, imported):
    seen = []
    r = Runner(imported, [MetadataStage(cfg.raw_dir, FakeFetch()), IndexStage()], RunConfig(base_delay=0),
               sleep=lambda s: None, now=lambda: T0, progress=lambda s, d, t: seen.append((str(s), d, t)))
    r.run()
    assert seen[:5] == [("metadata", 0, 4), ("metadata", 1, 4), ("metadata", 2, 4), ("metadata", 3, 4), ("metadata", 4, 4)]
    assert ("index", 4, 4) in seen


def test_broken_progress_callback_is_ignored(cfg, imported):
    def boom(*a):
        raise RuntimeError("ui bug")
    r = Runner(imported, [MetadataStage(cfg.raw_dir, FakeFetch())], RunConfig(base_delay=0),
               sleep=lambda s: None, now=lambda: T0, progress=boom)
    assert r.run().done == {"metadata": 4}
