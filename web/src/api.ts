export type SaveList = "favorites" | "likes";

export interface SnippetPart {
  text: string;
  hit: boolean;
}

export interface Item {
  id: string;
  url: string;
  author: string | null;
  author_name: string | null;
  caption: string | null;
  snippet: SnippetPart[];
  lists: SaveList[];
  saved_at: string | null;
  posted_at: string | null;
  duration_s: number | null;
  availability: "available" | "unavailable" | "unknown";
  at_seconds: number | null;
  has_video: boolean;
  has_thumb: boolean;
}

export interface SearchPage {
  items: Item[];
  total: number;
  offset: number;
  limit: number;
}

export interface Segment {
  start: number;
  end: number;
  text: string;
}

export interface VideoDetail {
  id: string;
  url: string;
  author: string | null;
  author_name: string | null;
  caption: string | null;
  hashtags: string[];
  music: string | null;
  duration_s: number | null;
  posted_at: string | null;
  availability: Item["availability"];
  has_video: boolean;
  has_thumb: boolean;
  saves: { list: SaveList; source: string; saved_at: string | null }[];
  transcript: { language: string | null; model: string; text: string; segments: Segment[] } | null;
}

export interface Status {
  favorites: number;
  searchable: number;
  media_files: number;
  transcripts: number;
  unavailable: number;
  newest_save: string | null;
}

export interface Creator {
  author: string;
  author_name: string | null;
  count: number;
}

export interface SearchParams {
  q: string;
  author: string;
}

async function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(path, { signal });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

export function search(p: SearchParams, offset: number, limit: number, signal?: AbortSignal) {
  const qs = new URLSearchParams({ q: p.q, offset: String(offset), limit: String(limit) });
  if (p.author) qs.set("author", p.author);
  return get<SearchPage>(`/api/search?${qs}`, signal);
}

export const getVideo = (id: string, signal?: AbortSignal) => get<VideoDetail>(`/api/videos/${id}`, signal);
export const getStatus = () => get<Status>("/api/status");
export const getCreators = () => get<Creator[]>("/api/creators");

export const videoUrl = (id: string) => `/api/videos/${id}/video`;
export const thumbUrl = (id: string) => `/api/videos/${id}/thumb`;

// ---- first-run setup, import, background sync ----

export interface JobState {
  state: "idle" | "running" | "stopping" | "done" | "stopped" | "failed";
  stage: string | null;
  stage_label: string | null;
  done: number;
  total: number;
  started_at: string | null;
  finished_at: string | null;
  message: string | null;
  notes: string[];
  recent: string[];
  results: Record<string, number>;
}

export interface Setup {
  imported: boolean;
  imports: { filename: string; imported_at: string; counts: { lists?: Record<string, number> } }[];
  favorites: number;
  searchable: number;
  pending: Partial<Record<"metadata" | "media" | "transcribe" | "index", number>>;
  needs_processing: boolean;
  transcription_available: boolean;
  job: JobState;
}

export interface ImportResult {
  already_imported: boolean;
  counts: Partial<Record<SaveList, number>>;
  new_videos: number;
  new_saves: number;
  skipped: Record<string, number>;
  warnings: string[];
}

// State-changing requests carry this header; the server refuses them without it, which
// stops other websites from triggering imports or syncs through your browser.
const GUARD = { "X-LostKnowledge": "1" };

async function post<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, { method: "POST", ...init, headers: { ...GUARD, ...init.headers } });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* not JSON */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const getSetup = () => get<Setup>("/api/setup");
export const importExport = (file: File) =>
  post<ImportResult>("/api/import", { body: file, headers: { "X-Filename": file.name } });
export const startSync = () => post<JobState>("/api/sync/start");
export const stopSync = () => post<JobState>("/api/sync/stop");
