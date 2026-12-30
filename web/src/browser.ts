import FFT from "fft.js";
import type { Analysis, Session } from "./types";

const rate = 8000,
  hop = 160;
const taper = Float32Array.from(
  { length: 512 },
  (_, i) => 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / 511),
);
const bands = [3, 12, 24, 48, 88, 152, 256];
export type Pair = [number, number, number, number];
export const key = ([t, f, end, g]: Pair) => (f << 13) | (g << 5) | (end - t);

// Small, single-reference version of earprint.fingerprinting for static hosts.
export function features(samples: Float32Array) {
  const fft = new FFT(512),
    out = fft.createComplexArray();
  const spectrum: number[][] = [],
    maxima: number[][] = [];
  let loudest = 0;
  for (let start = 0; start + 512 <= samples.length; start += hop) {
    fft.realTransform(
      out,
      taper.map((v, i) => v * samples[start + i]),
    );
    const row = Array.from({ length: 256 }, (_, k) =>
      k < 3 ? 0 : Math.hypot(out[2 * k], out[2 * k + 1]),
    );
    loudest = Math.max(loudest, ...row);
    spectrum.push(row);
    maxima.push(
      bands.slice(0, -1).map((lo, b) => {
        let k = lo;
        for (let i = lo + 1; i < bands[b + 1]; i++) if (row[i] > row[k]) k = i;
        return k;
      }),
    );
  }
  const peaks: Analysis["peaks"] = [],
    pairs: Pair[] = [];
  maxima.forEach((bins, t) => {
    const cutoff = 0.035 * Math.max(...spectrum[t]);
    bins.forEach((f, b) => {
      const v = spectrum[t][f];
      if (v <= cutoff) return;
      for (
        let i = Math.max(0, t - 5);
        i <= Math.min(t + 5, maxima.length - 1);
        i++
      )
        if (spectrum[i][maxima[i][b]] > v) return;
      peaks.push([t, f]);
    });
  });
  peaks.forEach(([t, f], i) => {
    for (const [end, g] of peaks.slice(i + 1, i + 10))
      if (end - t >= 2 && end - t < 32) pairs.push([t, f, end, g]);
  });
  for (const row of spectrum)
    for (let i = 0; i < row.length; i++)
      row[i] = Math.max(
        0,
        Math.round(80 + 20 * Math.log10(row[i] / (loudest || 1))),
      );
  return { spectrum, peaks, pairs };
}

export async function decode(
  blob: Blob,
  max: number,
  maxMiB = 8,
  sampleRate = rate,
) {
  if (blob.size > maxMiB * 1024 * 1024)
    throw Error("Choose a file up to " + maxMiB + " MiB.");
  const ctx = new OfflineAudioContext(1, 1, sampleRate);
  const audio = await ctx.decodeAudioData(await blob.arrayBuffer());
  if (audio.duration < 1 || audio.duration > max + 0.25)
    throw Error("Choose 1–" + max + " seconds of audio.");
  const mono = new Float32Array(audio.length);
  for (let c = 0; c < audio.numberOfChannels; c++) {
    const channel = audio.getChannelData(c);
    for (let i = 0; i < mono.length; i++)
      mono[i] += channel[i] / audio.numberOfChannels;
  }
  return mono;
}
function index(samples: Float32Array, name: string) {
  const postings = new Map<number, number[]>();
  for (const pair of features(samples).pairs) {
    const k = key(pair),
      times = postings.get(k) ?? [];
    times.push(pair[0]);
    postings.set(k, times);
  }
  if (!postings.size) throw Error("Choose a reference with more sound.");
  return { name, postings };
}
let reference: ReturnType<typeof index> | undefined;
export async function addReference(file: File) {
  reference = index(await decode(file, 40), file.name);
}
export function clearReference() {
  reference = undefined;
}
function match(samples: Float32Array, ref: ReturnType<typeof index>): Session {
  const start = performance.now();
  const { spectrum, peaks, pairs } = features(samples);
  const votes = new Map<number, number>();
  let best = 0,
    count = 0;
  const selected = pairs
    .filter((p) => (ref.postings.get(key(p))?.length ?? 0) <= 32)
    .slice(0, 600);
  for (const p of selected)
    for (const t of ref.postings.get(key(p)) ?? []) {
      const d = t - p[0],
        n = (votes.get(d) ?? 0) + 1;
      votes.set(d, n);
      if (n > count) {
        count = n;
        best = d;
      }
    }
  return result(
    samples,
    { spectrum, peaks, pairs },
    selected,
    ref.postings,
    votes,
    best,
    count,
    start,
    ref.name,
    null,
    "Browser reference",
    0,
    1,
    count >= 12,
  );
}

export function result(
  samples: Float32Array,
  { spectrum, peaks, pairs }: ReturnType<typeof features>,
  selected: Pair[],
  postings: Map<number, number[]>,
  votes: Map<number, number>,
  best: number,
  count: number,
  start: number,
  track: string,
  title: string | null,
  artist: string | null,
  shift: number,
  passes: number,
  accepted: boolean,
): Session {
  const waveform = Array.from({ length: 320 }, (_, i) =>
    Math.max(
      ...samples
        .subarray((i * samples.length) / 320, ((i + 1) * samples.length) / 320)
        .map(Math.abs),
    ),
  );
  const silent = Math.max(...waveform) < 0.001;
  const hit = !silent && accepted;
  return {
    status: silent ? "silent" : hit ? "match" : "no_match",
    track: hit ? track : null,
    title: hit ? title : null,
    artist: hit ? artist : null,
    offset_seconds: hit ? (best * hop - shift) / rate : null,
    match_ms: performance.now() - start,
    confidence: count / 600,
    votes: count,
    duration_seconds: samples.length / rate,
    analysis: {
      waveform,
      spectrum,
      peaks,
      pairs: selected.map((p) => [
        ...p,
        !!postings.get(key(p))?.includes(p[0] + best),
      ]),
      histogram: [...votes].sort((a, b) => a[0] - b[0]),
      total_pairs: pairs.length,
      hop,
      sample_rate: rate,
      passes,
      frame_shift: shift,
      pitch: 1,
      playback_ratio: 1,
    },
  };
}
export async function identify(blob: Blob) {
  if (!reference) throw Error("Add a reference clip first.");
  return match(await decode(blob, 15), reference);
}
export function demo() {
  // Deterministic broadband test signal. No catalog audio is distributed.
  let seed = 42;
  const signal = Float32Array.from({ length: rate * 8 }, (_, i) => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return (seed / 4294967296 - 0.5) * (0.5 + 0.4 * Math.sin(i / 930));
  });
  return match(signal.slice(rate, rate * 6), index(signal, "Synthetic noise"));
}
