const dateFmt = new Intl.DateTimeFormat(undefined, { year: "numeric", month: "short", day: "numeric" });
const numFmt = new Intl.NumberFormat();

export const formatNumber = (n: number) => numFmt.format(n);

export function formatDate(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : dateFmt.format(d);
}

export function formatTime(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** Words in the query, for highlighting transcript lines (prefix match, like the search). */
export function queryWords(q: string): string[] {
  return (q.toLowerCase().match(/[\p{L}\p{N}_]+/gu) ?? []).filter((w) => w.length > 1);
}

export interface TextPart {
  text: string;
  hit: boolean;
}

/** Split text into parts, marking words that start with any of `words`. */
export function highlightWords(text: string, words: string[]): TextPart[] {
  if (!words.length) return [{ text, hit: false }];
  const parts: TextPart[] = [];
  const re = /[\p{L}\p{N}_]+/gu;
  let last = 0;
  for (const m of text.matchAll(re)) {
    const lower = m[0].toLowerCase();
    if (words.some((w) => lower.startsWith(w))) {
      if (m.index > last) parts.push({ text: text.slice(last, m.index), hit: false });
      parts.push({ text: m[0], hit: true });
      last = m.index + m[0].length;
    }
  }
  if (last < text.length) parts.push({ text: text.slice(last), hit: false });
  return parts;
}

/**
 * Rough processing estimate for n favorites, from a real 1,364-favorite run on an M-series Mac:
 * ~2 s details + ~3 s download (both rate-limited) + ~3 s transcription, ~6.7 MB per video.
 */
export function estimateWork(n: number): { time: string; size: string } {
  const minutes = Math.max(1, Math.round((n * 8) / 60));
  const time =
    minutes < 60 ? `${minutes} minute${minutes === 1 ? "" : "s"}` : `${Math.round((minutes / 60) * 2) / 2} hours`;
  const mb = n * 6.7;
  const size = mb < 1000 ? `${Math.max(1, Math.round(mb))} MB` : `${(mb / 1000).toFixed(1)} GB`;
  return { time, size };
}
