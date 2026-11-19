import type { Setup } from "../api";
import { estimateWork, formatNumber } from "../format";

interface Props {
  setup: Setup;
  onStart: () => void;
  onStop: () => void;
  onDismiss: () => void;
  dismissed: boolean;
}

/** Banner above the results: processing progress, or a prompt to process new favorites. */
export function SyncPanel({ setup, onStart, onStop, onDismiss, dismissed }: Props) {
  const job = setup.job;
  const active = job.state === "running" || job.state === "stopping";
  const unprocessed = setup.pending.metadata ?? 0;
  const remaining = Math.max(unprocessed, setup.pending.media ?? 0, setup.pending.transcribe ?? 0);

  if (active) {
    const pct = job.total ? Math.round((job.done / job.total) * 100) : 0;
    return (
      <section className="sync-panel" aria-live="polite">
        <div className="sync-row">
          <span className="spinner" aria-hidden />
          <div className="sync-text">
            <strong>{job.state === "stopping" ? "Stopping after the current video…" : job.stage_label ?? "Starting…"}</strong>
            {job.total > 0 && (
              <span className="muted"> {formatNumber(job.done)} of {formatNumber(job.total)}</span>
            )}
            <div className="muted small">
              Favorites show up below as they're processed. You can close this tab; stopping the server
              (Ctrl-C) pauses it, and it resumes where it left off.
            </div>
          </div>
          <button className="btn" onClick={onStop} disabled={job.state === "stopping"}>Stop</button>
        </div>
        <div className="progress" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
          <div style={{ width: `${pct}%` }} />
        </div>
        {job.notes.map((n) => <p key={n} className="muted small">{n}</p>)}
      </section>
    );
  }

  if (job.state === "failed" && !dismissed) {
    return (
      <section className="sync-panel error-panel" role="alert">
        <div className="sync-row">
          <div className="sync-text">
            <strong>Processing stopped</strong>
            <div className="small">{job.message}</div>
          </div>
          <button className="btn" onClick={onStart}>Try again</button>
          <button className="icon-btn" onClick={onDismiss} aria-label="Dismiss">✕</button>
        </div>
      </section>
    );
  }

  if (setup.needs_processing) {
    const est = estimateWork(remaining);
    return (
      <section className="sync-panel">
        <div className="sync-row">
          <div className="sync-text">
            <strong>
              {unprocessed > 0
                ? `${formatNumber(unprocessed)} favorites haven't been processed yet`
                : "Some favorites still need downloading or transcribing"}
            </strong>
            <div className="muted small">
              {job.state === "stopped" ? "Paused. " : ""}About {est.time} and {est.size}. Safe to stop and resume
              anytime.
            </div>
          </div>
          <button className="btn primary" onClick={onStart}>{job.state === "stopped" ? "Resume" : "Start processing"}</button>
        </div>
      </section>
    );
  }

  if (job.state === "done" && !dismissed) {
    const unavailable = job.results.unavailable ?? 0;
    return (
      <section className="sync-panel done-panel">
        <div className="sync-row">
          <div className="sync-text">
            <strong>All caught up.</strong>{" "}
            <span className="muted small">
              {unavailable > 0 && `${formatNumber(unavailable)} videos have been removed from TikTok; their captions are kept if we had them.`}
            </span>
          </div>
          <button className="icon-btn" onClick={onDismiss} aria-label="Dismiss">✕</button>
        </div>
      </section>
    );
  }
  return null;
}
