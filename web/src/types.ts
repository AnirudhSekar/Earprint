export const origin = (import.meta.env.VITE_API_ORIGIN || "").replace(
  /\/$/,
  "",
);
if (
  origin &&
  (!origin.startsWith("https://") || new URL(origin).origin !== origin)
)
  throw Error("Expected HTTPS API origin");
export const browserOnly = import.meta.env.MODE === "hosted" && !origin;
export const hosted = browserOnly || !!origin;
export type Result = {
  status: "match" | "no_match" | "silent";
  track: string | null;
  title: string | null;
  artist: string | null;
  offset_seconds: number | null;
  match_ms: number;
  confidence: number;
  votes: number;
  recordingId?: string;
  ties?: string[];
  duration_seconds: number;
};
export type Analysis = {
  waveform: number[];
  spectrum: number[][];
  peaks: [number, number][];
  pairs: [number, number, number, number, boolean][];
  histogram: [number, number][];
  total_pairs: number;
  hop: number;
  sample_rate: number;
  passes: number;
  frame_shift: number;
  pitch: number;
  playback_ratio: number;
};
export type Session = Result & { analysis: Analysis };
export function nameOf(r: Result) {
  return r.status === "silent"
    ? "Silent recording"
    : r.status === "no_match"
      ? "No match found"
      : r.title || r.track?.split("/").pop() || "Unknown track";
}
export function subtitle(r: Result) {
  return r.status === "silent"
    ? "Check your input and try again."
    : r.status === "no_match"
      ? browserOnly
        ? "Try a clearer or longer excerpt."
        : "Try a clearer clip or enable acoustic compensation."
      : r.artist || "Local catalog";
}
export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(origin + path, options);
  if (!res.ok)
    throw Error(
      (await res.json().catch(() => ({}))).detail ||
        "Could not reach Earprint. Check the recognition service.",
    );
  return res.status === 204 ? (undefined as T) : await res.json();
}
