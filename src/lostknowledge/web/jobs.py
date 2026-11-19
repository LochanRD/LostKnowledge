"""Run a sync in the background of the web server, with progress the UI can poll."""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from lostknowledge import db
from lostknowledge.config import Config
from lostknowledge.lock import AlreadyRunning, sync_lock
from lostknowledge.models import Stage
from lostknowledge.pipeline.runner import RunConfig, Runner
from lostknowledge.pipeline.setup import SetupError, SyncSetup, build_sync

SetupFactory = Callable[..., SyncSetup]

# The web UI is favorites-only, so its syncs are too.
LISTS = ["favorites"]

STAGE_LABELS = {
    Stage.METADATA: "Fetching details",
    Stage.MEDIA: "Downloading videos",
    Stage.TRANSCRIBE: "Transcribing",
    Stage.INDEX: "Updating search",
}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class JobState:
    state: str = "idle"            # idle | running | stopping | done | stopped | failed
    stage: str | None = None
    stage_label: str | None = None
    done: int = 0
    total: int = 0
    started_at: str | None = None
    finished_at: str | None = None
    message: str | None = None     # final summary or error
    notes: list[str] = field(default_factory=list)
    recent: list[str] = field(default_factory=list)
    results: dict[str, int] = field(default_factory=dict)


class SyncJob:
    """At most one background sync per server; the file lock also excludes `lk sync` in a terminal."""

    def __init__(self, cfg: Config, setup_factory: SetupFactory = build_sync,
                 run_config: RunConfig | None = None):
        self.cfg = cfg
        self.setup_factory = setup_factory
        self.run_config = run_config or RunConfig()
        self._mutex = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._state = JobState()
        self._recent: deque[str] = deque(maxlen=8)

    # ---- control ------------------------------------------------------------

    def start(self) -> bool:
        with self._mutex:
            if self._thread and self._thread.is_alive():
                return False
            self._stop.clear()
            self._recent.clear()
            self._state = JobState(state="running", started_at=_now())
            self._thread = threading.Thread(target=self._run, name="lk-sync", daemon=True)
            self._thread.start()
            return True

    def stop(self) -> None:
        with self._mutex:
            if self._state.state == "running":
                self._state.state = "stopping"
        self._stop.set()

    def join(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def snapshot(self) -> dict[str, Any]:
        with self._mutex:
            s = asdict(self._state)
        s["recent"] = list(self._recent)
        return s

    # ---- worker -------------------------------------------------------------

    def _set(self, **kw: Any) -> None:
        with self._mutex:
            for k, v in kw.items():
                setattr(self._state, k, v)

    def _progress(self, stage: Stage, done: int, total: int) -> None:
        self._set(stage=stage.value, stage_label=STAGE_LABELS.get(stage, stage.value), done=done, total=total)

    def _log(self, line: str) -> None:
        if line.startswith("["):  # per-video lines: "[3/120] metadata ok <id> <author>"
            self._recent.append(line)

    def _run(self) -> None:
        conn = db.connect(self.cfg.db_path)  # this thread's own connection
        try:
            with sync_lock(self.cfg.home):
                try:
                    setup = self.setup_factory(self.cfg, conn, None)
                except SetupError as e:
                    self._finish("failed", str(e))
                    return
                self._set(notes=[m for _, m in setup.notes])
                runner = Runner(conn, setup.handlers, self.run_config, planner=setup.planner,
                                should_stop=self._stop.is_set, progress=self._progress, log=self._log)
                runner.recover()
                stats = runner.run(lists=LISTS)
            results = {**stats.done, "unavailable": stats.unavailable + stats.permanent,
                       "retry_later": stats.retry_later, "login_required": stats.login_required}
            self._set(results=results)
            if stats.stopped == "stopped":
                self._finish("stopped", "Stopped. Everything finished so far is saved and searchable.")
            elif stats.stopped:
                self._finish("failed", stats.stopped)
            else:
                self._finish("done", "All caught up.")
        except AlreadyRunning:
            self._finish("failed", "A sync is already running in a terminal (`lk sync`). "
                                   "Wait for it to finish or stop it, then try again.")
        except Exception as e:  # never let the thread die silently
            self._finish("failed", f"{type(e).__name__}: {e}")
        finally:
            conn.close()

    def _finish(self, state: str, message: str) -> None:
        self._set(state=state, message=message, finished_at=_now())
