import { useCallback, useEffect, useRef, useState } from "react";
import { search, type Item, type SearchParams } from "./api";

/** App state that lives in the URL, so refresh, back/forward and bookmarks work. */
export interface UrlState extends SearchParams {
  v: string | null; // open video id
}

function readUrl(): UrlState {
  const p = new URLSearchParams(window.location.search);
  return {
    q: p.get("q") ?? "",
    author: p.get("author") ?? "",
    v: p.get("v"),
  };
}

function writeUrl(s: UrlState, push: boolean) {
  const p = new URLSearchParams();
  if (s.q) p.set("q", s.q);
  if (s.author) p.set("author", s.author);
  if (s.v) p.set("v", s.v);
  const url = `${window.location.pathname}${p.size ? `?${p}` : ""}`;
  if (push) window.history.pushState(null, "", url);
  else window.history.replaceState(null, "", url);
}

export function useUrlState() {
  const [state, setState] = useState<UrlState>(readUrl);
  useEffect(() => {
    const onPop = () => setState(readUrl());
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  const update = useCallback((patch: Partial<UrlState>, opts: { push?: boolean } = {}) => {
    setState((prev) => {
      const next = { ...prev, ...patch };
      writeUrl(next, opts.push ?? false);
      return next;
    });
  }, []);
  return [state, update] as const;
}

export function useDebounced<T>(value: T, ms: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(value), ms);
    return () => window.clearTimeout(t);
  }, [value, ms]);
  return debounced;
}

const PAGE = 36;

/** Paged search that resets when the query changes and ignores stale responses. */
export function useSearch(params: SearchParams) {
  const [items, setItems] = useState<Item[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const ctrl = useRef<AbortController | null>(null);
  const key = `${params.q}\u0000${params.author}`;

  const load = useCallback(
    (offset: number) => {
      ctrl.current?.abort();
      const c = new AbortController();
      ctrl.current = c;
      setLoading(true);
      setError(null);
      search(params, offset, PAGE, c.signal)
        .then((page) => {
          setItems((prev) => (offset === 0 ? page.items : [...prev, ...page.items]));
          setTotal(page.total);
          setLoading(false);
        })
        .catch((e: unknown) => {
          if (c.signal.aborted) return;
          setError(e instanceof Error ? e.message : String(e));
          setLoading(false);
        });
    },
    [key], // `params` is captured fresh whenever its contents (the key) change
  );

  useEffect(() => {
    load(0);
    return () => ctrl.current?.abort();
  }, [load]);

  const hasMore = items.length < total;
  const loadMore = useCallback(() => {
    if (!loading && hasMore) load(items.length);
  }, [loading, hasMore, load, items.length]);

  return { items, total, loading, error, hasMore, loadMore, retry: () => load(0) };
}
