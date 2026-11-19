import { useEffect, useRef, useState } from "react";
import { getVideo, thumbUrl, videoUrl, type VideoDetail } from "../api";
import { formatDate, formatTime, highlightWords, queryWords } from "../format";

interface Props {
  id: string;
  query: string;
  startAt: number | null;
  onClose: () => void;
  onPrev: (() => void) | null;
  onNext: (() => void) | null;
}

export function VideoDialog({ id, query, startAt, onClose, onPrev, onNext }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const [detail, setDetail] = useState<VideoDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [time, setTime] = useState(0);

  useEffect(() => {
    const d = dialog.current;
    if (d && !d.open) d.showModal();
  }, []);

  useEffect(() => {
    const c = new AbortController();
    setDetail(null);
    setError(null);
    setTime(0);
    getVideo(id, c.signal)
      .then(setDetail)
      .catch((e: unknown) => !c.signal.aborted && setError(e instanceof Error ? e.message : String(e)));
    return () => c.abort();
  }, [id]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement) return;
      if (e.key === "ArrowLeft" && onPrev) onPrev();
      if (e.key === "ArrowRight" && onNext) onNext();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onPrev, onNext]);

  const seek = (t: number) => {
    const v = video.current;
    if (!v) return;
    v.currentTime = t;
    setTime(t); // update the transcript highlight now, not only when the video reports back
    void v.play().catch(() => {});
  };

  // Jump to where the search words are spoken. The position can arrive after the video
  // has loaded (e.g. opening a shared URL before results finish loading), so try both
  // when metadata loads and when `startAt` changes, once per video.
  const seekedFor = useRef<string | null>(null);
  const seekToStart = () => {
    const v = video.current;
    if (!v || startAt == null || seekedFor.current === id || v.readyState < 1) return;
    seekedFor.current = id;
    seek(startAt); // already the start of the transcript line where the words are spoken
  };
  useEffect(seekToStart, [startAt, id, detail]); // seekToStart reads the latest props/refs

  const words = queryWords(query);

  return (
    <dialog
      ref={dialog}
      className="video-dialog"
      onClose={onClose}
      onClick={(e) => e.target === dialog.current && onClose()} // click on backdrop
      aria-label="Video details"
    >
      <div className="dialog-inner">
        <div className="player">
          {detail?.has_video ? (
            <video
              key={id}
              ref={video}
              src={videoUrl(id)}
              poster={detail.has_thumb ? thumbUrl(id) : undefined}
              controls
              autoPlay
              playsInline
              onLoadedMetadata={seekToStart}
              onTimeUpdate={(e) => setTime(e.currentTarget.currentTime)}
              onSeeked={(e) => setTime(e.currentTarget.currentTime)}
            />
          ) : detail ? (
            <div className="no-video">
              {detail.has_thumb && <img src={thumbUrl(id)} alt="" />}
              <p>
                {detail.availability === "unavailable"
                  ? "This video was removed from TikTok."
                  : "No local copy of this video."}
              </p>
            </div>
          ) : (
            <div className="no-video skeleton" />
          )}
        </div>

        <div className="info">
          <header className="info-header">
            <div>
              <div className="info-author">@{detail?.author ?? "…"}</div>
              {detail?.author_name && <div className="muted small">{detail.author_name}</div>}
            </div>
            <div className="info-actions">
              <button className="icon-btn" onClick={() => onPrev?.()} disabled={!onPrev} aria-label="Previous result">‹</button>
              <button className="icon-btn" onClick={() => onNext?.()} disabled={!onNext} aria-label="Next result">›</button>
              <button className="icon-btn" onClick={onClose} aria-label="Close" autoFocus>✕</button>
            </div>
          </header>

          {error && <p className="error">Couldn't load this video: {error}</p>}

          {detail && (
            <>
              {detail.caption && (
                <p className="caption">
                  {highlightWords(detail.caption, words).map((p, i) =>
                    p.hit ? <mark key={i}>{p.text}</mark> : <span key={i}>{p.text}</span>,
                  )}
                </p>
              )}

              <dl className="facts">
                {detail.saves.map((s) => (
                  <div key={`${s.list}${s.source}`}>
                    <dt>Favorited</dt>
                    <dd>{formatDate(s.saved_at)}</dd>
                  </div>
                ))}
                {detail.posted_at && (
                  <div>
                    <dt>Posted</dt>
                    <dd>{formatDate(detail.posted_at)}</dd>
                  </div>
                )}
                {detail.music && (
                  <div>
                    <dt>Sound</dt>
                    <dd>{detail.music}</dd>
                  </div>
                )}
              </dl>

              <a className="tiktok-link" href={detail.url} target="_blank" rel="noreferrer noopener">
                Open on TikTok ↗
              </a>

              <section className="transcript" aria-label="Transcript">
                <h3>Transcript</h3>
                {!detail.transcript ? (
                  <p className="muted small">Not transcribed.</p>
                ) : !detail.transcript.segments.length ? (
                  <p className="muted small">No speech detected.</p>
                ) : (
                  <ol>
                    {detail.transcript.segments.map((s, i) => {
                      const active = time >= s.start && time < s.end;
                      return (
                        <li key={i}>
                          <button
                            className={`segment${active ? " active" : ""}`}
                            onClick={() => seek(s.start)}
                            disabled={!detail.has_video}
                            ref={(el) => {
                              if (active && el) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
                            }}
                          >
                            <span className="ts">{formatTime(s.start)}</span>
                            <span>
                              {highlightWords(s.text, words).map((p, j) =>
                                p.hit ? <mark key={j}>{p.text}</mark> : <span key={j}>{p.text}</span>,
                              )}
                            </span>
                          </button>
                        </li>
                      );
                    })}
                  </ol>
                )}
              </section>
            </>
          )}
        </div>
      </div>
    </dialog>
  );
}
