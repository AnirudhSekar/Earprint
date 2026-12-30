import { features, key, result, type Pair } from "./browser";
type Asset = { file: string; sha256: string; bytes: number };
type Manifest = {
  version: number;
  count: number;
  tracks: Asset;
  shards: Asset[];
};
type Track = [string, string, string];
const group = (hash: number) => Math.imul(hash, 2654435761) >>> 30;
const size = 1 << 21;

class Shard {
  data: Uint8Array;
  high: number;
  constructor(
    buffer: ArrayBuffer,
    id: number,
    starts: Uint32Array,
    counts: Uint16Array,
  ) {
    const header = new DataView(buffer);
    let n = 0,
      total = 0;
    for (let k = 0; k < size; k++) {
      if (group(k) !== id) continue;
      const count = header.getUint16(n, true);
      n += 2;
      starts[k] = total;
      counts[k] = count;
      total += count;
    }
    this.high = total * 3;
    this.data = new Uint8Array(buffer, n);
    if (this.data.length !== this.high + Math.ceil(total / 4))
      throw Error("Invalid index length");
  }
  read(i: number) {
    const d = this.data,
      j = i * 3;
    return (
      d[j] |
      (d[j + 1] << 8) |
      (d[j + 2] << 16) |
      (((d[this.high + (i >>> 2)] >> ((i & 3) * 2)) & 3) << 24)
    );
  }
}

export class Catalog {
  starts = new Uint32Array(size);
  counts = new Uint16Array(size);
  shards: Shard[] = [];
  tracks: Track[];
  constructor(tracks: Track[]) {
    this.tracks = tracks;
  }
  add(data: ArrayBuffer) {
    this.shards.push(
      new Shard(data, this.shards.length, this.starts, this.counts),
    );
  }
  visit(pair: Pair, fn: (id: number, frame: number) => void) {
    const hash = key(pair),
      shard = this.shards[group(hash)],
      start = this.starts[hash];
    for (let i = start; i < start + this.counts[hash]; i++) {
      const value = shard.read(i);
      fn(value >>> 11, value & 2047);
    }
  }
  search(pairs: Pair[]) {
    const all = pairs.filter((p) => this.counts[key(p)]);
    const selected =
      all.length <= 600
        ? all
        : Array.from(
            { length: 600 },
            (_, i) => all[Math.floor((i * (all.length - 1)) / 599)],
          );
    const bins = new Map<number, number>();
    let winner = 0,
      count = 0;
    for (const pair of selected)
      this.visit(pair, (id, frame) => {
        const bin = (id << 12) + 2048 + frame - pair[0];
        const n = (bins.get(bin) ?? 0) + 1;
        bins.set(bin, n);
        if (n > count || (n === count && bin < winner)) {
          winner = bin;
          count = n;
        }
      });
    const id = winner >>> 12;
    let rival = 0;
    const tied = new Set<number>();
    for (const [bin, n] of bins) {
      const candidate = bin >>> 12;
      if (candidate === id) continue;
      if (n > rival) rival = n;
      if (n === count) tied.add(candidate);
    }
    return { id, count, best: (winner & 4095) - 2048, selected, rival, tied };
  }
  async recognize(samples: Float32Array, load?: () => Promise<void>) {
    const start = performance.now();
    const passes = [0, 80].map((shift) => ({
      shift,
      analysis: features(samples.subarray(shift)),
    }));
    const evaluate = () =>
      passes
        .map((p) => ({ ...p, ...this.search(p.analysis.pairs) }))
        .sort((a, b) => b.count - a.count)[0];
    let top = evaluate();
    while (
      load &&
      this.shards.length < 4 &&
      passes.some((p) => p.analysis.pairs.length) &&
      !(top.count >= 12 && top.count >= 2 * top.rival)
    ) {
      await load();
      top = evaluate();
    }
    const attempts = [top];
    if (top.count < 12 && passes.some((p) => p.analysis.pairs.length)) {
      for (const offsets of [
        [40, 120, 20, 60, 100, 140],
        [10, 30, 50, 70, 90, 110, 130, 150],
      ]) {
        for (const shift of offsets) {
          const analysis = features(samples.subarray(shift));
          attempts.push({ shift, analysis, ...this.search(analysis.pairs) });
        }
        top = attempts.sort((a, b) => b.count - a.count)[0];
        if (top.count >= 8 || top.count < 4) break;
      }
    }
    const { id, best, selected, count, rival, analysis, shift } = top;
    const histogram = new Map<number, number>(),
      postings = new Map<number, number[]>();
    const anchors = new Set<number>();
    for (const pair of selected)
      this.visit(pair, (track, frame) => {
        if (track !== id) return;
        const delta = frame - pair[0];
        if (delta === best) anchors.add(pair[0]);
        histogram.set(delta, (histogram.get(delta) ?? 0) + 1);
        const hash = key(pair),
          row = postings.get(hash) ?? [];
        row.push(frame);
        postings.set(hash, row);
      });
    const [code, title, artist] = this.tracks[id];
    // Several pairs from one short burst can agree by accident in a large catalog.
    const spread = Math.max(...anchors) - Math.min(...anchors);
    const accepted =
      count >= 12 ||
      (count >= 6 &&
        anchors.size >= 3 &&
        spread >= 20 &&
        (count >= rival + 2 ||
          attempts.some(
            (p) =>
              p !== top &&
              p.id === id &&
              p.count >= 5 &&
              Math.abs(p.best - best) <= 1,
          )));
    const output = result(
      samples,
      analysis,
      selected,
      postings,
      histogram,
      best,
      count,
      start,
      "fma_medium/" + code.slice(0, 3) + "/" + code + ".mp3",
      title || "FMA " + code,
      artist || "Free Music Archive",
      shift,
      attempts.length + 1,
      accepted,
    );
    if (output.track && top.tied.size) {
      output.ties = [id, ...top.tied].map((i) => {
        const [number, name, performer] = this.tracks[i];
        return [number, name, performer].filter(Boolean).join(" · ");
      });
    }
    return output;
  }
}

async function download(asset: Asset, signal: AbortSignal) {
  const response = await fetch("/catalog/" + asset.file, {
    cache: "force-cache",
    signal,
  });
  if (!response.ok) throw Error("Catalog unavailable. Retry when online.");
  const buffer = await response.arrayBuffer();
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", buffer));
  if (
    buffer.byteLength !== asset.bytes ||
    Array.from(digest, (b) => b.toString(16).padStart(2, "0")).join("") !==
      asset.sha256
  )
    throw Error("Catalog verification failed. Reload and retry.");
  return buffer;
}
let index: Catalog | undefined;
let manifest: Manifest | undefined;
export async function recognize(
  samples: Float32Array,
  signal: AbortSignal,
  progress: (label: string) => void,
) {
  if (!manifest || !index) {
    progress("Loading track list…");
    const response = await fetch("/catalog/manifest.json", {
      signal,
      cache: "no-cache",
    });
    if (!response.ok) throw Error("Catalog unavailable. Try a reference clip.");
    const config: Manifest = await response.json();
    if (config.version !== 1 || config.shards.length !== 4)
      throw Error("Reload to update the catalog.");
    const tracks = JSON.parse(
      new TextDecoder().decode(await download(config.tracks, signal)),
    );
    if (tracks.length !== config.count) throw Error("Incomplete track list.");
    manifest = config;
    index = new Catalog(tracks);
  }
  const current = index,
    config = manifest;
  return current.recognize(samples, async () => {
    const i = current.shards.length;
    progress("Loading index " + (i + 1) + " of 4…");
    const buffer = await download(config.shards[i], signal);
    signal.throwIfAborted();
    current.add(buffer);
  });
}
