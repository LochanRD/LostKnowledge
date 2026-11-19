import type { ImportResult } from "../api";
import { estimateWork, formatNumber } from "../format";

interface Props {
  result: ImportResult;
  pendingFavorites: number;
  onStart: () => void;
  starting: boolean;
}

export function ImportSummary({ result, pendingFavorites, onStart, starting }: Props) {
  const favorites = result.counts.favorites ?? 0;
  const est = estimateWork(pendingFavorites);
  // The likes-cap note doesn't apply to a favorites archive.
  const warnings = result.warnings.filter((w) => !/\blikes\b/i.test(w));

  return (
    <div className="import-summary">
      {result.already_imported ? (
        <p><strong>You've already imported this export.</strong> Nothing new in it.</p>
      ) : favorites === 0 ? (
        <p><strong>This export has no favorites.</strong> Make sure “Likes and Favorites” was selected
          when you requested it.</p>
      ) : (
        <p>
          <strong>Found {formatNumber(favorites)} favorites</strong>
          {result.new_saves < favorites && result.new_saves > 0
            ? `, ${formatNumber(result.new_videos)} of them new.`
            : "."}
        </p>
      )}
      {warnings.map((w) => (
        <p key={w} className="muted small">{w}</p>
      ))}
      {pendingFavorites > 0 && (
        <div className="start-box">
          <p>
            Next, LostKnowledge fetches each video's caption and creator, downloads the video, and transcribes
            what's said so you can search it. For {formatNumber(pendingFavorites)} favorites that's roughly{" "}
            <strong>{est.time}</strong> and <strong>{est.size}</strong> of disk space. You can keep using
            the app (or stop and resume) while it runs.
          </p>
          <button className="btn primary" onClick={onStart} disabled={starting}>
            {starting ? "Starting…" : "Start processing"}
          </button>
        </div>
      )}
    </div>
  );
}
