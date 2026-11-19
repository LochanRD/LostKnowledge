import { useRef, useState } from "react";
import { importExport, type ImportResult } from "../api";

interface Props {
  onImported: (result: ImportResult) => void | Promise<void>;
}

export function Dropzone({ onImported }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const upload = async (file: File | undefined) => {
    if (!file) return;
    if (!/\.(zip|json)$/i.test(file.name)) {
      setError("That doesn't look like a TikTok export. Choose the .zip (or .json) TikTok gave you.");
      return;
    }
    setBusy(file.name);
    setError(null);
    try {
      await onImported(await importExport(file));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
      if (input.current) input.current.value = "";
    }
  };

  return (
    <div>
      <button
        type="button"
        className={`dropzone${dragging ? " dragging" : ""}`}
        onClick={() => input.current?.click()}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          void upload(e.dataTransfer.files[0]);
        }}
        disabled={busy !== null}
      >
        {busy ? (
          <>
            <span className="spinner" aria-hidden />
            <span>Importing {busy}…</span>
          </>
        ) : (
          <>
            <svg viewBox="0 0 24 24" width="28" height="28" aria-hidden>
              <path d="M12 16V4m0 0l-4.5 4.5M12 4l4.5 4.5M5 15v3a2 2 0 002 2h10a2 2 0 002-2v-3"
                    fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            <span><strong>Drop your TikTok export here</strong> or click to choose it</span>
            <span className="muted small">TikTok_Data_….zip, or user_data_tiktok.json</span>
          </>
        )}
      </button>
      <input ref={input} type="file" accept=".zip,.json,application/zip,application/json" hidden
             onChange={(e) => void upload(e.target.files?.[0])} />
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  );
}
