import { Voting } from "./voting";
import { features, key, result, type Pair } from "./browser";
import { download, prune, type Asset } from "./catalogCache";
export type Manifest = {
  version: number;
  count: number;
  tracks: Asset;
  motion?: Asset;
  directory: Asset;
  shards: (Asset & { first?: number })[][];
};
export type Track = [string, string, string, string?];
const group = (hash: number) => Math.imul(hash, 2654435761) >>> 26;
const size = 1 << 21;

// A sparse header records hash and list length. Gaps use a unary quotient
// followed by a fixed-width remainder, least significant bit first.
function unpack(buffer: ArrayBuffer, id: number, limit: number, first: number) {
  if (!Number.isInteger(first) || first < 0 || first >= limit)
    throw Error("Invalid track range");
  const view = new DataView(buffer);
  const n = view.getUint32(0, true);
  const offset = 4 + 4 * n;
  if (offset > buffer.byteLength) throw Error("Invalid index header");
  const keys = new Uint32Array(n),
    lengths = new Uint16Array(n);
  let total = 0;
  for (let i = 0; i < n; i++) {
    const entry = view.getUint32(4 + i * 4, true);
    const hash = entry >>> 10,
      count = entry & 1023;
    if (
      hash >= size ||
      group(hash) !== id ||
      !count ||
      count > 512 ||
      (i > 0 && hash <= keys[i - 1])
    )
      throw Error("Invalid posting list");
    keys[i] = hash;
    lengths[i] = count;
    total += count;
  }
  const data = new Uint8Array(buffer.byteLength - offset + 4);
  data.set(new Uint8Array(buffer, offset));
  const stream = new DataView(data.buffer);
  let pos = 0,
    next = 0;
  const values = new Uint32Array(total);
  for (const length of lengths) {
    const width = 26 - Math.ceil(Math.log2(length)),
      mask = (1 << width) - 1;
    let word = 0;
    for (let i = 0; i < length; i++) {
      let quotient = 0;
      while (!(data[pos >>> 3] & (1 << (pos & 7)))) {
        if (++quotient > 512) throw Error("Invalid delta");
        pos++;
      }
      pos++;
      const bit = pos & 7;
      const low =
        ((stream.getUint32(pos >>> 3, true) >>> bit) |
          (bit + width > 32 ? data[(pos >>> 3) + 4] << (32 - bit) : 0)) &
        mask;
      word += quotient * (1 << width) + low;
      if (word >= Math.min(limit - first, 32768) * 2048)
        throw Error("Unknown track");
      values[next++] = word + first * 2048;
      pos += width;
    }
  }
  if (Math.ceil(pos / 8) + offset !== buffer.byteLength)
    throw Error("Invalid shard size");
  return { keys, lengths, values };
}

export class Catalog {
  ends = new Uint32Array(size);
  counts = new Uint32Array(size);
  shards = new Map<number, Uint32Array>();
  tracks: Track[];
  private voting: Voting;
  constructor(tracks: Track[]) {
    if (!tracks.length || tracks.length > 524288)
      throw Error("Invalid track count");
    this.tracks = tracks;
    this.voting = new Voting(tracks.length);
  }
  add(id: number, buffers: ArrayBuffer[], partsInfo: { first?: number }[]) {
    if (this.shards.has(id)) return;
    const parts = buffers.map((data, i) =>
      unpack(data, id, this.tracks.length, partsInfo[i].first ?? 0),
    );
    // Publish only after the entire partition, including updates, verified.
    let total = 0;
    for (const { keys, lengths } of parts) {
      for (let i = 0; i < keys.length; i++) {
        this.counts[keys[i]] += lengths[i];
        total += lengths[i];
      }
    }
    const data = parts.length === 1 ? parts[0].values : new Uint32Array(total);
    let end = 0;
    for (const { keys, lengths, values } of parts) {
      let src = 0;
      for (let i = 0; i < keys.length; i++) {
        const k = keys[i],
          len = lengths[i];
        if (!this.ends[k]) {
          this.ends[k] = end;
          end += this.counts[k];
        }
        if (parts.length > 1)
          data.set(values.subarray(src, src + len), this.ends[k]);
        this.ends[k] += len;
        src += len;
      }
    }
    this.shards.set(id, data);
  }
  visit(pair: Pair, fn: (id: number, frame: number) => void) {
    const k = key(pair),
      data = this.shards.get(group(k));
    if (!data) return;
    const end = this.ends[k];
    for (let i = end - this.counts[k]; i < end; i++) {
      const value = data[i];
      fn(value >>> 11, value & 2047);
    }
  }
  search(pairs: Pair[]) {
    const all = pairs.filter(
      (p) => this.counts[key(p)] && this.shards.has(group(key(p))),
    );
    const selected =
      all.length <= 600
        ? all
        : Array.from(
            { length: 600 },
            (_, i) => all[Math.floor((i * (all.length - 1)) / 599)],
          );
    for (const pair of selected)
      this.visit(pair, (id, frame) => this.voting.add(id, frame - pair[0]));
    return { ...this.voting.finish(), selected };
  }
  async recognize(samples: Float32Array, route?: Route) {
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
    if (route && passes.some((p) => p.analysis.pairs.length)) {
      const pending = plan(
        passes.flatMap((p) => p.analysis.pairs),
        route,
        this.shards,
      );
      let batch = 2;
      while (
        pending.length &&
        !(top.count >= 12 && top.count >= 2 * top.rival)
      ) {
        await route.load(pending.splice(0, batch));
        top = evaluate();
        batch = Math.min(12, batch * 2);
      }
    }
    const attempts = [top];
    if (top.count < 12 && passes.some((p) => p.analysis.pairs.length)) {
      for (const offsets of [
        [40, 120, 20, 60, 100, 140],
        [10, 30, 50, 70, 90, 110, 130, 150],
      ]) {
        const extra = offsets.map((shift) => ({
          shift,
          analysis: features(samples.subarray(shift)),
        }));
        if (route)
          await route.load(
            plan(
              extra.flatMap((p) => p.analysis.pairs),
              route,
              this.shards,
            ),
          );
        for (const { shift, analysis } of extra) {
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
    // Weak clips can scatter evidence across frame phases. Require the
    // same winner and offset twice before pooling distinct corroborating keys.
    let corroborated = false;
    if (
      count >= 4 &&
      count < 6 &&
      attempts.some(
        (p) =>
          p !== top &&
          p.id === id &&
          p.count >= 4 &&
          Math.abs(p.best - best) <= 1,
      )
    ) {
      const hashes = new Set<number>(),
        regions = new Set<number>();
      for (const pass of attempts)
        for (const pair of pass.selected) {
          this.visit(pair, (track, frame) => {
            if (track !== id || Math.abs(frame - pair[0] - best) > 1) return;
            hashes.add(key(pair));
            regions.add(Math.floor(frame / 10));
          });
        }
      corroborated = hashes.size >= 9 && regions.size >= 5;
    }
    const accepted =
      count >= 12 ||
      corroborated ||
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
    if (output.track) output.recordingId = this.tracks[id][3];
    if (output.track && top.tied.size) {
      output.ties = [id, ...top.tied].map((i) => {
        const [number, name, performer] = this.tracks[i];
        return [number, name, performer].filter(Boolean).join(" · ");
      });
    }
    return output;
  }
}

export type Route = {
  directory: Uint8Array;
  manifest: Manifest;
  load: (ids: number[]) => Promise<void>;
};

// Prefer unique query hashes per byte. No recording or raw query hashes leave the tab.
function plan(pairs: Pair[], route: Route, loaded: Map<number, Uint32Array>) {
  const scores = new Uint32Array(64);
  for (const k of new Set(pairs.map(key))) {
    if (route.directory[k >>> 3] & (1 << (k & 7))) scores[group(k)]++;
  }
  const cost = route.manifest.shards.map((parts) =>
    parts.reduce((n, p) => n + p.bytes, 0),
  );
  return cost
    .map((bytes, id) => ({ id, score: scores[id] / bytes }))
    .filter((x) => x.score > 0 && !loaded.has(x.id))
    .sort((a, b) => b.score - a.score)
    .map((x) => x.id);
}

let active:
  { index: Catalog; manifest: Manifest; directory: Uint8Array } | undefined;
async function loadCatalog(signal: AbortSignal) {
  if (!active) {
    const response = await fetch("/catalog/manifest.json", {
      signal,
      cache: "no-cache",
    });
    if (!response.ok) throw Error("Catalog unavailable. Try a reference clip.");
    const manifest: Manifest = await response.json();
    if (![2, 3].includes(manifest.version) || manifest.shards.length !== 64)
      throw Error("Reload to update the catalog.");
    const [names, bits] = await Promise.all([
      download(manifest.tracks, signal),
      download(manifest.directory, signal),
    ]);
    const tracks = JSON.parse(new TextDecoder().decode(names));
    if (tracks.length !== manifest.count || bits.byteLength !== size / 8)
      throw Error("Incomplete catalog.");
    void prune([
      manifest.tracks,
      manifest.directory,
      ...(manifest.motion ? [manifest.motion] : []),
      ...manifest.shards.flat(),
    ]);
    active = {
      index: new Catalog(tracks),
      manifest,
      directory: new Uint8Array(bits),
    };
  }
  return active;
}
export async function browse(signal: AbortSignal) {
  return (await loadCatalog(signal)).index.tracks;
}

export async function recognize(
  samples: Float32Array,
  signal: AbortSignal,
  progress: (label: string) => void,
  onCount: (count: number) => void,
) {
  if (!active) progress("Loading catalog…");
  const { index, manifest, directory } = await loadCatalog(signal);
  onCount(manifest.count);
  return index.recognize(samples, {
    manifest,
    directory,
    async load(ids) {
      for (let i = 0; i < ids.length; i += 6) {
        signal.throwIfAborted();
        progress(
          "Searching " +
            manifest.count.toLocaleString("en-US") +
            " tracks\n" +
            index.shards.size +
            " of " +
            manifest.shards.length +
            " index partitions loaded",
        );
        await Promise.all(
          ids.slice(i, i + 6).map(async (id) => {
            const data: ArrayBuffer[] = [];
            for (const asset of manifest.shards[id])
              data.push(await download(asset, signal));
            signal.throwIfAborted();
            index.add(id, data, manifest.shards[id]);
          }),
        );
      }
    },
  });
}

export async function motions(signal: AbortSignal) {
  const { index, manifest } = await loadCatalog(signal);
  if (!manifest.motion)
    throw Error("Melody search is unavailable for this catalog.");
  const data = await download(manifest.motion, signal);
  if (data.byteLength !== 150 * index.tracks.length)
    throw Error("Incomplete melody index.");
  return {
    rows: data,
    name(i: number) {
      const [id, title, artist] = index.tracks[i];
      return [title || id, artist].filter(Boolean).join(" · ");
    },
  };
}
