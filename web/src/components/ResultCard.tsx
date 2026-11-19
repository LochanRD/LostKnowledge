import { useState } from "react";
import { thumbUrl, type Item } from "../api";
import { formatDate, formatTime } from "../format";

interface Props {
  item: Item;
  onOpen: (id: string) => void;
}

export function ResultCard({ item, onOpen }: Props) {
  const [thumbFailed, setThumbFailed] = useState(false);
  const removed = item.availability === "unavailable";
  const showThumb = item.has_thumb && !thumbFailed;
  const label = `${item.author ? `@${item.author}` : "Video"}: ${item.caption ?? ""}`;

  return (
    <button className="card" onClick={() => onOpen(item.id)} aria-label={label}>
      <div className={`thumb${removed ? " removed" : ""}`}>
        {showThumb ? (
          <img src={thumbUrl(item.id)} alt="" loading="lazy" onError={() => setThumbFailed(true)} />
        ) : (
          <div className="thumb-placeholder" aria-hidden>
            {(item.author ?? "?").slice(0, 1).toUpperCase()}
          </div>
        )}
        <div className="badges">
          {item.at_seconds != null && <span className="badge accent">▶ {formatTime(item.at_seconds)}</span>}
          {removed && <span className="badge">Removed from TikTok</span>}
        </div>
        {item.duration_s != null && <span className="duration">{formatTime(item.duration_s)}</span>}
      </div>
      <div className="card-body">
        <div className="card-meta">
          <span className="author">@{item.author ?? "unknown"}</span>
          <span className="dot" aria-hidden>·</span>
          <span>{formatDate(item.saved_at)}</span>
        </div>
        <p className="snippet">
          {item.snippet.length ? (
            item.snippet.map((p, i) => (p.hit ? <mark key={i}>{p.text}</mark> : <span key={i}>{p.text}</span>))
          ) : (
            <span className="muted">No caption</span>
          )}
        </p>
      </div>
    </button>
  );
}
