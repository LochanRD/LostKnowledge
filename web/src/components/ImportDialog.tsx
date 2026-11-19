import { useEffect, useRef, useState } from "react";
import type { ImportResult, Setup } from "../api";
import { Dropzone } from "./Dropzone";
import { ImportSummary } from "./ImportSummary";

interface Props {
  setup: Setup;
  onImported: () => Promise<void>; // refreshes setup; awaited so counts are current
  onStart: () => Promise<void>;
  onClose: () => void;
}

/** "Import a newer export": how to keep the archive up to date. */
export function ImportDialog({ setup, onImported, onStart, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [starting, setStarting] = useState(false);
  const running = setup.job.state === "running" || setup.job.state === "stopping";
  const last = setup.imports[0];

  useEffect(() => {
    const d = dialog.current;
    if (d && !d.open) d.showModal();
  }, []);

  return (
    <dialog ref={dialog} className="small-dialog" onClose={onClose}
            onClick={(e) => e.target === dialog.current && onClose()} aria-label="Import a newer export">
      <header className="info-header">
        <h2>Add newer favorites</h2>
        <button className="icon-btn" onClick={onClose} aria-label="Close">✕</button>
      </header>
      <p className="muted">
        Request a fresh export from TikTok (same steps as the first time) and add it here. Only new
        favorites are added; nothing you've archived is ever removed.
        {last && <> Last import: {new Date(last.imported_at).toLocaleDateString()}.</>}
      </p>
      {result ? (
        <ImportSummary
          result={result}
          pendingFavorites={running ? 0 : setup.pending.metadata ?? 0}
          starting={starting}
          onStart={async () => {
            setStarting(true);
            try {
              await onStart();
              onClose();
            } finally {
              setStarting(false);
            }
          }}
        />
      ) : (
        <Dropzone onImported={async (r) => { await onImported(); setResult(r); }} />
      )}
      {result && running && (
        <p className="muted small">
          Processing is running right now. Once it finishes, start it again to process these new favorites.
        </p>
      )}
    </dialog>
  );
}
