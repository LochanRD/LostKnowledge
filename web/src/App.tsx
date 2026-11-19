import { useCallback, useEffect, useRef, useState } from "react";
import {
  getCreators, getSetup, getStatus, startSync, stopSync, type Creator, type Setup, type Status,
} from "./api";
import { ImportDialog } from "./components/ImportDialog";
import { Onboarding } from "./components/Onboarding";
import { ResultCard } from "./components/ResultCard";
import { SyncPanel } from "./components/SyncPanel";
import { VideoDialog } from "./components/VideoDialog";
import { formatNumber } from "./format";
import { useDebounced, useSearch, useUrlState } from "./hooks";

export function App() {
  const [url, setUrl] = useUrlState();
  const [input, setInput] = useState(url.q);
  const [authorInput, setAuthorInput] = useState(url.author);
  const q = useDebounced(input, 200);
  const author = useDebounced(authorInput, 300);
  const [status, setStatus] = useState<Status | null>(null);
  const [creators, setCreators] = useState<Creator[]>([]);
  const searchBox = useRef<HTMLInputElement>(null);
  const sentinel = useRef<HTMLDivElement>(null);
  const [setup, setSetup] = useState<Setup | null>(null);
  const [onboarding, setOnboarding] = useState<boolean | null>(null); // decided once, on first load
  const [importOpen, setImportOpen] = useState(false);
  const [panelDismissed, setPanelDismissed] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const refreshSetup = useCallback(async () => {
    try {
      const s = await getSetup();
      setSetup(s);
      setOnboarding((prev) => (prev === null ? !s.imported : prev));
    } catch {
      /* server restarting; the next poll retries */
    }
  }, []);
  useEffect(() => void refreshSetup(), [refreshSetup]);

  const jobActive = setup?.job.state === "running" || setup?.job.state === "stopping";
  useEffect(() => {
    if (!jobActive) return;
    const t = window.setInterval(() => void refreshSetup(), 1500);
    return () => window.clearInterval(t);
  }, [jobActive, refreshSetup]);

  const start = useCallback(async () => {
    setActionError(null);
    try {
      await startSync();
      setPanelDismissed(false);
    } catch (e) {
      setActionError(`Couldn't start processing: ${e instanceof Error ? e.message : String(e)}`);
    }
    await refreshSetup();
  }, [refreshSetup]);
  const stop = useCallback(async () => {
    await stopSync().catch(() => {});
    await refreshSetup();
  }, [refreshSetup]);

  // Keep the URL in sync with what's typed (replace, so typing doesn't flood history).
  useEffect(() => {
    if (q !== url.q || author !== url.author) setUrl({ q, author });
  }, [q, author, url.q, url.author, setUrl]);

  // Back/forward changes the URL; reflect it in the inputs.
  useEffect(() => setInput(url.q), [url.q]);
  useEffect(() => setAuthorInput(url.author), [url.author]);

  // Header counts and creator suggestions; refreshed as processing makes more favorites searchable.
  const searchable = setup?.searchable ?? 0;
  useEffect(() => {
    getStatus().then(setStatus).catch(() => {});
    getCreators().then(setCreators).catch(() => {});
  }, [searchable]);

  const { items, total, loading, error, hasMore, loadMore, retry } = useSearch({
    q: url.q,
    author: url.author,
  });

  // While processing, cards change as favorites get details, then thumbnails (downloads), then
  // transcripts. Refresh the list when any of that progresses, but only when it won't disrupt
  // anything: no search typed, no video open, scrolled near the top.
  const progressKey = setup
    ? `${setup.searchable}/${setup.pending.media ?? 0}/${setup.pending.transcribe ?? 0}`
    : "";
  const lastProgress = useRef(progressKey);
  useEffect(() => {
    if (progressKey === lastProgress.current) return;
    lastProgress.current = progressKey;
    if (!url.q && !url.v && window.scrollY < 400) retry();
  }, [progressKey, url.q, url.v, retry]);

  // Infinite scroll.
  useEffect(() => {
    const el = sentinel.current;
    if (!el) return;
    const io = new IntersectionObserver((entries) => entries[0].isIntersecting && loadMore(), {
      rootMargin: "800px",
    });
    io.observe(el);
    return () => io.disconnect();
  }, [loadMore]);

  // "/" focuses search, like most search UIs.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "/" && !(e.target instanceof HTMLInputElement) && !url.v) {
        e.preventDefault();
        searchBox.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [url.v]);

  const openIndex = url.v ? items.findIndex((i) => i.id === url.v) : -1;
  const open = useCallback((id: string) => setUrl({ v: id }, { push: true }), [setUrl]);
  const close = useCallback(() => setUrl({ v: null }, { push: true }), [setUrl]);
  const go = (delta: number) => {
    const next = items[openIndex + delta];
    return next ? () => setUrl({ v: next.id }) : null;
  };
  // Paging through results in the dialog: fetch more before reaching the end.
  useEffect(() => {
    if (openIndex >= 0 && openIndex >= items.length - 3) loadMore();
  }, [openIndex, items.length, loadMore]);

  const searching = url.q.trim() !== "";

  if (setup === null || onboarding === null) return <div className="app" />;
  if (onboarding) {
    return (
      <Onboarding
        setup={setup}
        onImported={refreshSetup}
        onStart={async () => {
          await start();
          setOnboarding(false);
          retry();
        }}
        onDone={() => {
          setOnboarding(false);
          retry();
        }}
      />
    );
  }

  return (
    <div className="app">
      <header className="topbar">
        <a className="brand" href="/" onClick={(e) => { e.preventDefault(); setInput(""); setAuthorInput(""); setUrl({ q: "", author: "", v: null }, { push: true }); }}>
          <img src="/favicon.svg" alt="" width={24} height={24} />
          <span>LostKnowledge</span>
        </a>
        <div className="search">
          <svg viewBox="0 0 24 24" aria-hidden className="search-icon">
            <circle cx="11" cy="11" r="7" fill="none" stroke="currentColor" strokeWidth="2" />
            <path d="M16.5 16.5L21 21" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
          </svg>
          <input
            ref={searchBox}
            type="search"
            placeholder="Search captions, creators, and what's said in your favorites"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            aria-label="Search"
            autoFocus
          />
          {!input && <kbd className="hint">/</kbd>}
        </div>
        {status && (
          <div className="stats" title={`${formatNumber(status.media_files)} downloaded`}>
            {setup.searchable < setup.favorites
              ? `${formatNumber(setup.searchable)} of ${formatNumber(setup.favorites)} favorites ready`
              : `${formatNumber(setup.searchable)} favorites`}
            {" · "}{formatNumber(status.transcripts)} transcribed
          </div>
        )}
        <button className="btn" onClick={() => setImportOpen(true)}>Import</button>
      </header>

      {actionError && <p className="error banner" role="alert">{actionError}</p>}
      <SyncPanel
        setup={setup}
        onStart={() => void start()}
        onStop={() => void stop()}
        dismissed={panelDismissed}
        onDismiss={() => setPanelDismissed(true)}
      />

      <div className="toolbar">
        <input
          className="author-filter"
          list="creators"
          placeholder="Creator"
          value={authorInput}
          onChange={(e) => setAuthorInput(e.target.value)}
          aria-label="Filter by creator"
        />
        <datalist id="creators">
          {creators.map((c) => (
            <option key={c.author} value={c.author}>
              {c.author_name ? `${c.author_name} · ` : ""}{c.count}
            </option>
          ))}
        </datalist>
        <div className="count muted" aria-live="polite">
          {loading && !items.length
            ? "Searching…"
            : searching
              ? `${formatNumber(total)} result${total === 1 ? "" : "s"}`
              : `${formatNumber(total)} favorites, newest first`}
        </div>
      </div>

      <main>
        {error ? (
          <div className="empty">
            <p>Something went wrong: {error}</p>
            <button className="btn" onClick={retry}>Try again</button>
          </div>
        ) : !loading && !items.length ? (
          <div className="empty">
            <p className="empty-title">
              {searching ? `Nothing matches “${url.q}”` : setup.favorites ? "Nothing processed yet" : "No favorites yet"}
            </p>
            <p className="muted">
              {searching
                ? "Try fewer or different words; search covers captions, hashtags, creators and transcripts."
                : setup.favorites
                  ? "Your favorites will appear here as they're processed."
                  : "Use Import to add your TikTok export."}
            </p>
          </div>
        ) : (
          <div className="grid">
            {items.map((item) => (
              <ResultCard key={item.id} item={item} onOpen={open} />
            ))}
            {loading && Array.from({ length: items.length ? 6 : 12 }, (_, i) => <div key={`s${i}`} className="card skeleton" />)}
          </div>
        )}
        {hasMore && <div ref={sentinel} className="sentinel" />}
      </main>

      {url.v && (
        <VideoDialog
          key="dialog"
          id={url.v}
          query={url.q}
          startAt={openIndex >= 0 ? items[openIndex].at_seconds : null}
          onClose={close}
          onPrev={go(-1)}
          onNext={go(1)}
        />
      )}

      {importOpen && (
        <ImportDialog
          setup={setup}
          onImported={refreshSetup}
          onStart={start}
          onClose={() => setImportOpen(false)}
        />
      )}
    </div>
  );
}
