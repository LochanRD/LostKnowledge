"""Pipeline runner: picks pending work, throttles, retries, and recovers from crashes.

Each stage handler has two halves:

- ``prepare(video)``: slow / network work, done *outside* any DB transaction so
  other writers (e.g. a future scraper ingesting saves) are never blocked.
- ``apply(conn, video, payload)``: DB writes, run inside one transaction together
  with the stage's status change, so a crash never leaves a half-written video.
"""

from __future__ import annotations

import random
import sqlite3
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from lostknowledge.db import transaction, utcnow
from lostknowledge.models import Stage, StageState
from lostknowledge.pipeline.errors import ErrorKind, StageError

PIPELINE_ORDER = [Stage.METADATA, Stage.MEDIA, Stage.TRANSCRIBE, Stage.INDEX]


class Handler(Protocol):
    stage: Stage
    network: bool

    def prepare(self, video: sqlite3.Row) -> Any: ...
    # Optional: `probe(video)`, a cheap reachability check used by the canary instead of prepare().
    def apply(self, conn: sqlite3.Connection, video: sqlite3.Row, payload: Any) -> list[Stage]: ...


@dataclass
class RunConfig:
    base_delay: float = 2.0         # seconds between network requests
    jitter: float = 0.5             # ± fraction of the delay
    max_penalty: float = 30.0       # cap on rate-limit slowdown multiplier
    max_attempts: int = 5           # transient failures before giving up on a video
    backoff_base_s: int = 60        # retry after 1m, 4m, 16m, 64m...
    transient_streak: int = 10      # this many transient failures in a row -> stop the run
    unavailable_streak: int = 8     # this many "10204" in a row -> run the canary check


class CircuitOpen(Exception):
    """Stop the run: TikTok looks like it is blocking or failing everything."""


class StopRequested(Exception):
    """The caller asked the run to stop (e.g. the Stop button in the web UI)."""


@dataclass
class RunStats:
    done: dict[str, int] = field(default_factory=dict)
    unavailable: int = 0
    permanent: int = 0
    retry_later: int = 0
    gave_up: int = 0
    login_required: int = 0
    stopped: str | None = None

    def bump_done(self, stage: Stage) -> None:
        self.done[stage.value] = self.done.get(stage.value, 0) + 1


Log = Callable[[str], None]
# progress(stage, done, total): called when a stage starts (done=0) and after each video
Progress = Callable[[Stage, int, int], None]


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


class Runner:
    def __init__(
        self,
        conn: sqlite3.Connection,
        handlers: Iterable[Handler],
        config: RunConfig | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        log: Log = lambda _msg: None,
        rng: random.Random | None = None,
        planner: Callable[[Stage], int] | None = None,
        should_stop: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ):
        self.conn = conn
        self.handlers = {h.stage: h for h in handlers}
        self.cfg = config or RunConfig()
        self.sleep = sleep
        self.now = now
        self.log = log
        self.rng = rng or random.Random()
        self.planner = planner
        self.should_stop = should_stop
        self.progress = progress
        self._finishing = False  # final indexing after a stop ignores further stop requests
        self.stats = RunStats()
        self._penalty = 1.0
        self._last_network: float | None = None
        self._transient_streak = 0
        self._unavailable_streak: list[str] = []
        self._last_good: str | None = None

    # ---- public -------------------------------------------------------------

    def recover(self) -> int:
        """Reset work left 'running' by a crashed or killed run. Call with the sync lock held."""
        cur = self.conn.execute(
            "UPDATE stage_status SET state = ?, updated_at = ? WHERE state = ?",
            (StageState.PENDING, utcnow(), StageState.RUNNING),
        )
        return cur.rowcount

    def run(
        self,
        stages: Iterable[Stage] | None = None,
        *,
        lists: list[str] | None = None,
        limit: int | None = None,
    ) -> RunStats:
        wanted = [s for s in PIPELINE_ORDER if s in self.handlers and (stages is None or s in set(stages))]
        # Indexing is instant and local, so keep search current after every stage and on any
        # stop, instead of only at the very end (a long run stopped midway would leave
        # nothing searchable).
        index = Stage.INDEX in wanted
        try:
            for stage in wanted:
                self._run_stage(stage, lists, limit)
                if index and stage is not Stage.INDEX:
                    self._run_stage(Stage.INDEX, lists, None)
        except CircuitOpen as e:
            self.stats.stopped = str(e)
        except KeyboardInterrupt:
            self.stats.stopped = "interrupted"
        except StopRequested:
            self.stats.stopped = "stopped"
        if self.stats.stopped and index:
            self._finishing = True
            try:
                self._run_stage(Stage.INDEX, lists, None)
            except KeyboardInterrupt:
                pass  # second Ctrl-C: really quit; the next sync indexes the rest
        return self.stats

    # ---- work selection -----------------------------------------------------

    def _pending_count(self, stage: Stage, lists: list[str] | None) -> int:
        sql, args = self._work_query(stage, lists, select="COUNT(*)")
        return self.conn.execute(sql, args).fetchone()[0]

    def _work_query(self, stage: Stage, lists: list[str] | None, select: str, limit: int | None = None):
        args: list[Any] = [stage.value, StageState.PENDING.value, _iso(self.now())]
        list_filter = ""
        if lists:
            list_filter = f"AND list IN ({','.join('?' * len(lists))})"
        # Favorites before likes; newest saves first (most likely still online, most relevant).
        sql = f"""
            SELECT {select} FROM stage_status s
            JOIN (
              SELECT video_id,
                     MIN(CASE list WHEN 'favorites' THEN 0 ELSE 1 END) AS prio,
                     MAX(saved_at) AS last_saved
              FROM saves WHERE 1=1 {list_filter} GROUP BY video_id
            ) sv USING (video_id)
            WHERE s.stage = ? AND s.state = ?
              AND (s.next_attempt_at IS NULL OR s.next_attempt_at <= ?)
        """
        args = (list(lists) if lists else []) + args
        if select != "COUNT(*)":
            sql += " ORDER BY sv.prio, sv.last_saved DESC, s.video_id"
            if limit:
                sql += f" LIMIT {int(limit)}"
        return sql, args

    def _next_batch(self, stage: Stage, lists: list[str] | None, n: int = 200) -> list[str]:
        sql, args = self._work_query(stage, lists, select="s.video_id", limit=n)
        return [r[0] for r in self.conn.execute(sql, args)]

    # ---- execution ----------------------------------------------------------

    def _run_stage(self, stage: Stage, lists: list[str] | None, limit: int | None) -> None:
        handler = self.handlers[stage]
        if self.planner and (n := self.planner(stage)):
            self.log(f"{stage}: queued {n} new")
        total = self._pending_count(stage, lists)
        if limit and stage is not Stage.INDEX:  # indexing is instant and local; never limit it
            total = min(total, limit)
        if not total:
            return
        self.log(f"{stage}: {total} to process")
        self._report(stage, 0, total)
        processed = 0
        while processed < total:
            batch = self._next_batch(stage, lists, n=min(200, total - processed))
            if not batch:
                break
            for video_id in batch:
                if self.should_stop and not self._finishing and self.should_stop():
                    raise StopRequested
                if self._process(handler, video_id, processed + 1, total):
                    processed += 1
                    self._report(stage, processed, total)
                if processed >= total:
                    break
        self._check_unavailable_streak(handler, final=True)

    def _report(self, stage: Stage, done: int, total: int) -> None:
        if self.progress:
            try:
                self.progress(stage, done, total)
            except Exception:  # a broken progress display must never break the sync
                pass

    def _claim(self, stage: Stage, video_id: str) -> sqlite3.Row | None:
        with transaction(self.conn):
            cur = self.conn.execute(
                "UPDATE stage_status SET state = ?, attempts = attempts + 1, updated_at = ? "
                "WHERE video_id = ? AND stage = ? AND state = ?",
                (StageState.RUNNING, utcnow(), video_id, stage, StageState.PENDING),
            )
            if not cur.rowcount:
                return None
            return self.conn.execute(
                "SELECT v.*, s.attempts FROM videos v JOIN stage_status s USING (video_id) "
                "WHERE v.video_id = ? AND s.stage = ?",
                (video_id, stage),
            ).fetchone()

    def _process(self, handler: Handler, video_id: str, i: int, total: int) -> bool:
        video = self._claim(handler.stage, video_id)
        if video is None:
            return False
        try:
            if handler.network:
                self._throttle()
            payload = handler.prepare(video)
            with transaction(self.conn):
                next_stages = handler.apply(self.conn, video, payload)
                self._set_state(handler.stage, video_id, StageState.DONE)
                for s in next_stages:
                    self._enqueue(s, video_id)
        except KeyboardInterrupt:
            self._release(handler.stage, video_id)
            raise
        except StageError as e:
            self._on_error(handler, video, e, i, total)
            return True
        except Exception as e:  # a bug in a handler must not kill the whole run
            err = StageError(ErrorKind.TRANSIENT, f"{type(e).__name__}: {e}"[:500])
            self._on_error(handler, video, err, i, total)
            return True

        self.stats.bump_done(handler.stage)
        if handler.network:
            self._penalty = max(1.0, self._penalty * 0.8)
            self._transient_streak = 0
            self._unavailable_streak.clear()
            self._last_good = video_id
        if handler.stage is not Stage.INDEX:
            self.log(f"[{i}/{total}] {handler.stage} ok {video_id} {video['author'] or ''}".rstrip())
        return True

    def _on_error(self, handler: Handler, video: sqlite3.Row, e: StageError, i: int, total: int) -> None:
        stage, vid = handler.stage, video["video_id"]
        if e.kind is ErrorKind.OFFLINE:
            # Not the video's fault: don't burn an attempt, and don't grind through the queue offline.
            self._release(stage, vid)
            raise CircuitOpen(f"{e}. Nothing was lost; run `lk sync` again once you're back online.")
        if e.kind is ErrorKind.LOGIN_REQUIRED:
            self._mark_unavailable(stage, vid, e, video_gone=False)
            self.stats.login_required += 1
            self.log(f"[{i}/{total}] {stage} login required {vid}: {e}")
            return
        if e.kind is ErrorKind.TRANSIENT:
            self._transient_streak += 1
            if e.rate_limited:
                self._penalty = min(self.cfg.max_penalty, self._penalty * 2)
            if video["attempts"] >= self.cfg.max_attempts:
                self._set_state(stage, vid, StageState.FAILED, e)
                self.stats.gave_up += 1
                self.log(f"[{i}/{total}] {stage} gave up {vid}: {e}")
            else:
                delay = self.cfg.backoff_base_s * 4 ** (video["attempts"] - 1)
                self._set_state(stage, vid, StageState.PENDING, e,
                                next_at=_iso(self.now() + timedelta(seconds=delay)))
                self.stats.retry_later += 1
                self.log(f"[{i}/{total}] {stage} retry later {vid}: {e}")
            if self._transient_streak >= self.cfg.transient_streak:
                raise CircuitOpen(
                    f"{self._transient_streak} failures in a row; TikTok may be rate-limiting or down. "
                    "Try again later; nothing was lost."
                )
            return

        self._mark_unavailable(stage, vid, e, video_gone=handler.network)
        if e.kind is ErrorKind.UNAVAILABLE:
            self.stats.unavailable += 1
            self._unavailable_streak.append(vid)
            self._check_unavailable_streak(handler)
        else:
            self.stats.permanent += 1
            self._unavailable_streak.clear()
        self.log(f"[{i}/{total}] {stage} {'unavailable' if handler.network else 'failed'} {vid}: {e}")

    def _check_unavailable_streak(self, handler: Handler, final: bool = False) -> None:
        """Many 'unavailable' in a row: either lots of deleted videos, or a real block.

        Re-fetch a video that worked earlier (the canary). If it fails too,
        the 'unavailable' results can't be trusted: put them back and stop.
        """
        streak = self._unavailable_streak
        if not streak or (len(streak) < self.cfg.unavailable_streak and not (final and len(streak) >= 3)):
            return
        canary_ok = False
        if self._last_good:
            canary = self.conn.execute("SELECT * FROM videos WHERE video_id = ?", (self._last_good,)).fetchone()
            try:
                self._throttle()
                getattr(handler, "probe", handler.prepare)(canary)
                canary_ok = True
            except StageError:
                canary_ok = False
        if canary_ok:
            self.log(f"canary ok: {len(streak)} videos really are unavailable")
            streak.clear()
            return
        n = len(streak)
        for vid in streak:
            self._release(handler.stage, vid, reset_availability=True)
        self.stats.unavailable -= n
        streak.clear()
        raise CircuitOpen(
            f"{n} videos in a row reported unavailable and a known-good video failed too; "
            "TikTok is probably blocking requests from this network. They were re-queued; try later."
        )

    def _throttle(self) -> None:
        delay = self.cfg.base_delay * self._penalty
        delay *= 1 + self.rng.uniform(-self.cfg.jitter, self.cfg.jitter)
        if self._last_network is not None:
            wait = delay - (time.monotonic() - self._last_network)
            if wait > 0:
                self.sleep(wait)
        self._last_network = time.monotonic()

    # ---- state writes -------------------------------------------------------

    def _set_state(self, stage: Stage, vid: str, state: StageState,
                   err: StageError | None = None, next_at: str | None = None) -> None:
        self.conn.execute(
            "UPDATE stage_status SET state = ?, last_error = ?, error_kind = ?, next_attempt_at = ?, "
            "updated_at = ? WHERE video_id = ? AND stage = ?",
            (state, str(err) if err else None, err.kind.value if err else None, next_at,
             utcnow(), vid, stage),
        )

    def _mark_unavailable(self, stage: Stage, vid: str, e: StageError, video_gone: bool = True) -> None:
        """Permanent failure. Only network stages say anything about the video being gone from TikTok."""
        with transaction(self.conn):
            self._set_state(stage, vid, StageState.FAILED, e)
            if not video_gone:
                return
            self.conn.execute(
                "UPDATE videos SET availability = 'unavailable', updated_at = ? WHERE video_id = ?",
                (utcnow(), vid),
            )

    def _release(self, stage: Stage, vid: str, reset_availability: bool = False) -> None:
        """Undo a claim: back to pending without counting the attempt."""
        with transaction(self.conn):
            self.conn.execute(
                "UPDATE stage_status SET state = ?, attempts = MAX(attempts - 1, 0), last_error = NULL, "
                "error_kind = NULL, updated_at = ? WHERE video_id = ? AND stage = ?",
                (StageState.PENDING, utcnow(), vid, stage),
            )
            if reset_availability:
                self.conn.execute(
                    "UPDATE videos SET availability = 'unknown' WHERE video_id = ?", (vid,))

    def _enqueue(self, stage: Stage, vid: str) -> None:
        self.conn.execute(
            """INSERT INTO stage_status (video_id, stage, state, updated_at) VALUES (?, ?, ?, ?)
               ON CONFLICT (video_id, stage) DO UPDATE SET state = excluded.state, attempts = 0,
                 last_error = NULL, error_kind = NULL, next_attempt_at = NULL,
                 updated_at = excluded.updated_at""",
            (vid, stage, StageState.PENDING, utcnow()),
        )


def retry_failed(conn: sqlite3.Connection, stage: Stage | None = None, include_permanent: bool = False,
                 login_required_only: bool = False) -> int:
    kinds = [ErrorKind.TRANSIENT.value]
    if login_required_only:
        kinds = [ErrorKind.LOGIN_REQUIRED.value]
    elif include_permanent:
        kinds += [ErrorKind.PERMANENT.value, ErrorKind.UNAVAILABLE.value, ErrorKind.LOGIN_REQUIRED.value]
    args: list[Any] = [StageState.PENDING, utcnow(), StageState.FAILED, *kinds]
    sql = (f"UPDATE stage_status SET state = ?, attempts = 0, next_attempt_at = NULL, updated_at = ? "
           f"WHERE state = ? AND error_kind IN ({','.join('?' * len(kinds))})")
    if stage:
        sql += " AND stage = ?"
        args.append(stage.value)
    with transaction(conn):
        n = conn.execute(sql, args).rowcount
        if include_permanent:
            conn.execute(
                "UPDATE videos SET availability = 'unknown' WHERE availability = 'unavailable' AND video_id IN "
                "(SELECT video_id FROM stage_status WHERE state = 'pending')")
    return n


def plan_media(conn: sqlite3.Connection, lists: list[str]) -> int:
    """Queue downloads for videos in `lists` whose metadata is done and that have no media stage yet.

    Reconciling (rather than queuing inside the metadata stage) means changing
    `media.lists` in config.toml, or a video being added to favorites later,
    is picked up by the next `lk sync` automatically.
    """
    if not lists:
        return 0
    marks = ",".join("?" * len(lists))
    with transaction(conn):
        return conn.execute(
            f"""INSERT INTO stage_status (video_id, stage, state, updated_at)
                SELECT m.video_id, ?, ?, ? FROM stage_status m
                JOIN videos v USING (video_id)
                WHERE m.stage = ? AND m.state = ? AND v.availability != 'unavailable'
                  AND m.video_id IN (SELECT video_id FROM saves WHERE list IN ({marks}))
                  AND NOT EXISTS (SELECT 1 FROM stage_status x
                                  WHERE x.video_id = m.video_id AND x.stage = ?)""",
            (Stage.MEDIA, StageState.PENDING, utcnow(), Stage.METADATA, StageState.DONE,
             *lists, Stage.MEDIA),
        ).rowcount
