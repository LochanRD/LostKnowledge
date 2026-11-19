import { useState } from "react";
import type { ImportResult, Setup } from "../api";
import { Dropzone } from "./Dropzone";
import { ImportSummary } from "./ImportSummary";

interface Props {
  setup: Setup;
  onImported: () => Promise<void>; // refreshes setup; awaited so counts are current
  onStart: () => Promise<void>;
  onDone: () => void;
}

export function Onboarding({ setup, onImported, onStart, onDone }: Props) {
  const [result, setResult] = useState<ImportResult | null>(null);
  const [starting, setStarting] = useState(false);

  return (
    <div className="onboarding">
      <div className="onboarding-card">
        <img src="/favicon.svg" alt="" width={44} height={44} />
        <h1>Find any TikTok you've saved</h1>
        <p className="lead muted">
          LostKnowledge builds a private, searchable archive of your TikTok favorites, including what's
          said in each video. Everything stays on this computer.
        </p>

        <ol className="steps">
          <li>
            <h2>Request your data from TikTok</h2>
            <p>
              In the TikTok app: <b>Profile</b> → <b>☰</b> → <b>Settings and privacy</b> → <b>Account</b> →{" "}
              <b>Download your data</b>. Choose <b>JSON</b> as the file format, select{" "}
              <b>Likes and Favorites</b> (or all data), and tap <b>Request data</b>.
            </p>
          </li>
          <li>
            <h2>Wait for it to be ready</h2>
            <p>
              TikTok takes anywhere from a few hours to a few days. When it's ready, download it from the{" "}
              <b>Download data</b> tab on the same screen. The download link expires after a few days.
            </p>
          </li>
          <li>
            <h2>Add it here</h2>
            {result ? (
              <>
              <ImportSummary
                result={result}
                pendingFavorites={setup.pending.metadata ?? 0}
                starting={starting}
                onStart={async () => {
                  setStarting(true);
                  try {
                    await onStart();
                  } finally {
                    setStarting(false);
                  }
                }}
              />
              {(setup.pending.metadata ?? 0) === 0 && (
                <div className="row-gap">
                  {(result.counts.favorites ?? 0) > 0 && (
                    <button className="btn primary" onClick={onDone}>Go to your favorites</button>
                  )}
                  <button className="btn" onClick={() => setResult(null)}>Choose a different file</button>
                </div>
              )}
              </>
            ) : (
              <Dropzone
                onImported={async (r) => {
                  await onImported();
                  setResult(r);
                }}
              />
            )}
          </li>
        </ol>
        <p className="muted small privacy">
          Your export never leaves this computer. LostKnowledge only contacts TikTok to fetch the videos
          you saved.
        </p>
      </div>
    </div>
  );
}
