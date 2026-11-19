from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Optional

import typer

from lostknowledge import db
from lostknowledge.config import Config
from lostknowledge.importer import import_export
from lostknowledge.lock import AlreadyRunning, sync_lock
from lostknowledge.models import SaveList, Stage
from lostknowledge.sources.export import ExportFormatError
from lostknowledge.status import get_status

app = typer.Typer(
    help="LostKnowledge: a local, searchable archive of your saved TikToks.",
    no_args_is_help=True,
    add_completion=False,
)

HomeOpt = Annotated[
    Optional[Path],
    typer.Option("--home", envvar="LK_HOME", help="Data directory (default: ~/.lostknowledge)."),
]
ListOpt = Annotated[
    Optional[list[SaveList]],
    typer.Option("--list", "-l", help="Only these lists (repeatable): favorites, likes."),
]


def _open(home: Path | None):
    cfg = Config.load(home)
    cfg.ensure_dirs()
    return cfg, db.connect(cfg.db_path)


@app.command("import")
def import_cmd(
    path: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="Export .zip or .json")],
    force: Annotated[bool, typer.Option(help="Re-import even if this file was imported before.")] = False,
    home: HomeOpt = None,
) -> None:
    """Import favorites and likes from a TikTok data export."""
    cfg, conn = _open(home)
    try:
        out = import_export(cfg, conn, path, force=force)
    except ExportFormatError as e:
        typer.secho(f"Error: {e}", fg="red", err=True)
        raise typer.Exit(1)

    if out.already_imported:
        typer.echo(f"Already imported ({out.source_ref[:12]}). Nothing to do; use --force to re-run.")
        return

    r, rep = out.result, out.report
    for name, n in sorted(rep.counts.items()):
        typer.echo(f"  {name:<10} {n:>6}")
    typer.echo(f"New videos: {r.new_videos}   New saves: {r.new_saves}   "
               f"(from {r.captures} entries)")
    for reason, n in sorted(rep.skipped.items()):
        typer.secho(f"  skipped {n}: {reason}", fg="yellow")
    for w in rep.warnings:
        typer.secho(f"Note: {w}", fg="yellow")
    typer.echo("Next: `lk sync` to fetch captions and authors (resumable; Ctrl-C any time).")


@app.command()
def sync(
    lists: ListOpt = None,
    limit: Annotated[Optional[int], typer.Option(help="Process at most N videos per stage.")] = None,
    stage: Annotated[Optional[list[Stage]], typer.Option(help="Only these stages (repeatable).")] = None,
    delay: Annotated[float, typer.Option(help="Seconds between TikTok requests.")] = 2.0,
    quiet: Annotated[bool, typer.Option("--quiet", "-q", help="Only print the summary.")] = False,
    home: HomeOpt = None,
) -> None:
    """Fetch details, download, transcribe and index pending videos. Safe to stop and resume.

    Stages run in order: metadata (all saves) → media → transcribe (lists set in
    config.toml, default favorites) → index.
    """
    from lostknowledge.pipeline.index import IndexStage
    from lostknowledge.pipeline.media import MediaStage
    from lostknowledge.pipeline.metadata import MetadataStage
    from lostknowledge.pipeline.runner import RunConfig, Runner, plan_media
    from lostknowledge.pipeline.transcribe import TranscribeStage, transcription_available
    from lostknowledge.settings import Settings, SettingsError

    cfg, conn = _open(home)
    try:
        settings = Settings.load(cfg.home)
    except SettingsError as e:
        typer.secho(f"Error in config: {e}", fg="red", err=True)
        raise typer.Exit(1)
    from lostknowledge.pipeline.ytdlp import CookieError, check_browser_cookies, parse_browser_spec

    try:
        cookies = parse_browser_spec(settings.cookies_from_browser)
    except ValueError as e:
        typer.secho(f"Error in config: tiktok.cookies_from_browser: {e}", fg="red", err=True)
        raise typer.Exit(1)
    if cookies and stage is not None and not {Stage.METADATA, Stage.MEDIA} & set(stage):
        cookies = None  # local-only run; don't touch the browser
    if cookies:
        try:
            logged_in = check_browser_cookies(cookies)
        except CookieError as e:
            typer.secho(f"Error: {e}\nFix access, or remove tiktok.cookies_from_browser from config.toml.",
                        fg="red", err=True)
            raise typer.Exit(1)
        if logged_in:
            typer.echo(f"Using your TikTok login from {cookies[0]}.")
        else:
            typer.secho(f"No TikTok login found in {cookies[0]}; age-restricted posts will still fail. "
                        "Log in to tiktok.com in that browser first.", fg="yellow")

    handlers = [MetadataStage(cfg.raw_dir, cookies=cookies),
                MediaStage(cfg.home, settings.media_max_res, cookies=cookies), IndexStage()]
    if transcription_available():
        handlers.append(TranscribeStage(cfg.home, settings.transcribe_model,
                                        settings.transcribe_device, settings.transcribe_language))
    elif stage is None or Stage.TRANSCRIBE in stage:
        typer.secho("Transcription is off: install it with `uv sync --extra transcribe`.", fg="yellow")

    def planner(s: Stage) -> int:
        return plan_media(conn, settings.media_lists) if s is Stage.MEDIA else 0

    try:
        with sync_lock(cfg.home):
            runner = Runner(
                conn,
                handlers,
                RunConfig(base_delay=delay),
                log=(lambda _m: None) if quiet else typer.echo,
                planner=planner,
            )
            if n := runner.recover():
                typer.echo(f"Recovered {n} item(s) left running by an interrupted sync.")
            stats = runner.run(stage, lists=[l.value for l in lists] if lists else None, limit=limit)
    except AlreadyRunning:
        typer.secho("Another `lk sync` is already running.", fg="yellow", err=True)
        raise typer.Exit(2)

    done = ", ".join(f"{k} {v}" for k, v in stats.done.items()) or "nothing"
    typer.echo(f"\nDone: {done}.  Unavailable: {stats.unavailable + stats.permanent}.  "
               f"Retry later: {stats.retry_later}.  Gave up: {stats.gave_up}."
               + (f"  Login required: {stats.login_required}." if stats.login_required else ""))
    if stats.login_required and not cookies:
        typer.secho("Some posts are age-restricted. To fetch them with your own TikTok login, set "
                    "tiktok.cookies_from_browser in config.toml, then run `lk retry --login-required`.",
                    fg="yellow")
    if stats.stopped:
        typer.secho(f"Stopped: {stats.stopped}", fg="yellow")
        if stats.stopped != "interrupted":
            raise typer.Exit(3)


@app.command("search")
def search_cmd(
    query: Annotated[list[str], typer.Argument(help="Words to search for.")],
    lists: ListOpt = None,
    author: Annotated[Optional[str], typer.Option("--author", "-a", help="Filter by creator.")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n")] = 20,
    raw: Annotated[bool, typer.Option(help="Use raw FTS5 syntax (OR, NEAR, \"phrases\").")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
    home: HomeOpt = None,
) -> None:
    """Search saved videos by caption, hashtags, creator (and transcripts, once available)."""
    import sqlite3

    from lostknowledge.search import search

    _, conn = _open(home)
    try:
        hits = search(conn, " ".join(query), lists=[l.value for l in lists] if lists else None,
                      author=author, limit=limit, raw=raw)
    except sqlite3.OperationalError as e:
        typer.secho(f"Bad query: {e}", fg="red", err=True)
        raise typer.Exit(1)
    if as_json:
        typer.echo(json.dumps([h.__dict__ for h in hits], ensure_ascii=False, indent=2))
        return
    if not hits:
        typer.echo("No matches.")
        return
    cfg = Config.load(home)
    for i, h in enumerate(hits, 1):
        when = (h.saved_at or "")[:10]
        tag = "" if h.availability != "unavailable" else "  (unavailable)"
        at = f" · said at {int(h.at_seconds) // 60}:{int(h.at_seconds) % 60:02d}" if h.at_seconds is not None else ""
        typer.secho(f"{i:>2}. @{h.author or '?'}  · {when} · {', '.join(h.lists)}{at}{tag}", bold=True)
        typer.echo(f"    {h.snippet}")
        typer.secho(f"    {h.url}", fg="cyan")
        if h.media_path:
            typer.secho(f"    {cfg.home / h.media_path}", dim=True)


@app.command()
def show(video_id: str, home: HomeOpt = None) -> None:
    """Everything known about one video."""
    _, conn = _open(home)
    v = conn.execute("SELECT * FROM videos WHERE video_id = ?", (video_id,)).fetchone()
    if v is None:
        typer.secho("Not found.", fg="red", err=True)
        raise typer.Exit(1)
    for k in v.keys():
        if v[k] is not None:
            typer.echo(f"{k:>14}: {v[k]}")
    for s in conn.execute("SELECT list, source, saved_at FROM saves WHERE video_id = ?", (video_id,)):
        typer.echo(f"{'saved':>14}: {s['list']} via {s['source']} at {s['saved_at']}")
    for s in conn.execute("SELECT * FROM stage_status WHERE video_id = ? ORDER BY stage", (video_id,)):
        err = f" — {s['last_error']}" if s["last_error"] else ""
        typer.echo(f"{s['stage']:>14}: {s['state']} (attempts {s['attempts']}){err}")
    t = conn.execute("SELECT * FROM transcripts WHERE video_id = ?", (video_id,)).fetchone()
    if t:
        typer.echo(f"{'transcript':>14}: [{t['language'] or '?'}, {t['model']}]")
        typer.echo(f"{'':>16}{t['text'] or '(no speech)'}")


@app.command()
def retry(
    permanent: Annotated[bool, typer.Option(help="Also retry videos marked unavailable, private or login-required.")] = False,
    login_required: Annotated[bool, typer.Option(help="Only retry age-restricted posts (after setting up cookies).")] = False,
    stage: Annotated[Optional[Stage], typer.Option()] = None,
    home: HomeOpt = None,
) -> None:
    """Re-queue failed work for the next `lk sync`."""
    from lostknowledge.pipeline.runner import retry_failed

    _, conn = _open(home)
    n = retry_failed(conn, stage, include_permanent=permanent, login_required_only=login_required)
    typer.echo(f"Re-queued {n} item(s). Run `lk sync`.")


@app.command()
def reindex(home: HomeOpt = None) -> None:
    """Rebuild the search index from the database."""
    from lostknowledge.pipeline.index import reindex_all

    _, conn = _open(home)
    with db.transaction(conn):
        n = reindex_all(conn)
    typer.echo(f"Indexed {n} video(s).")


@app.command()
def status(home: HomeOpt = None) -> None:
    """Show what's in the archive and what's left to process."""
    cfg, conn = _open(home)
    s = get_status(conn, cfg.home)
    typer.echo(f"Archive: {cfg.home}  ({s.disk_bytes / 1e6:.1f} MB)")
    typer.echo(f"Videos:  {s.videos}   searchable: {s.searchable}   "
               + "   ".join(f"{k}: {v}" for k, v in sorted(s.availability.items())))
    if s.media_files or s.transcripts:
        typer.echo(f"Media:   {s.media_files} downloaded ({s.media_bytes / 1e9:.2f} GB)   "
                   f"transcripts: {s.transcripts}")
    for name, n in s.lists.items():
        typer.echo(f"  {name:<10} {n:>6}")
    if s.in_multiple_lists:
        typer.echo(f"  in multiple lists: {s.in_multiple_lists}")
    if s.oldest_save:
        typer.echo(f"Saved:   {s.oldest_save[:10]} → {s.newest_save[:10]}")
    if s.stages:
        typer.echo("Pipeline:")
        for stage, states in sorted(s.stages.items()):
            parts = ", ".join(f"{k} {v}" for k, v in sorted(states.items()))
            typer.echo(f"  {stage:<10} {parts}")
    typer.echo(f"Imports: {len(s.imports)}" + (f" (last: {s.imports[-1][1]} at {s.imports[-1][0]})" if s.imports else ""))


if __name__ == "__main__":
    app()
