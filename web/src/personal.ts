import { motion } from "./motion";
import { decode, features, key, result, type Pair } from "./browser";
import type { Session } from "./types";

export type Entry = {
  id: string;
  name: string;
  duration: number;
  motion?: Int8Array;
};
let connection: Promise<IDBDatabase> | undefined;

// A separate database keeps private imports out of the public cache and its eviction policy.
async function store<T>(
  mode: IDBTransactionMode,
  action: (db: IDBTransaction) => IDBRequest<T>,
) {
  connection ??= new Promise((resolve, reject) => {
    const req = indexedDB.open("earprint-personal", 1);
    req.onupgradeneeded = () => {
      req.result.createObjectStore("names", { keyPath: "id" });
      req.result.createObjectStore("pairs");
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = req.onblocked = () =>
      reject(Error("Allow browser storage to use your library."));
  });
  const db = await connection;
  return new Promise<T>((resolve, reject) => {
    const tx = db.transaction(["names", "pairs"], mode);
    const request = action(tx);
    tx.oncomplete = () => resolve(request.result);
    tx.onabort = () =>
      reject(Error("Could not save your library. Check available storage."));
  });
}
export const entries = (): Promise<Entry[]> =>
  store("readonly", (tx) => tx.objectStore("names").getAll());
export function remove(id: string) {
  return store("readwrite", (tx) => {
    tx.objectStore("pairs").delete(id);
    return tx.objectStore("names").delete(id);
  });
}

// Use exact integers in Float64 so long references can exceed the public index's frame limit.
const stride = 32768;
export async function importTrack(file: File, signal: AbortSignal) {
  const samples = await decode(file, 600, 64);
  const values: number[] = [];
  // Overlap by one second to preserve target pairs across the chunk boundary.
  for (let frame = 0; frame * 160 + 512 <= samples.length; frame += 1500) {
    signal.throwIfAborted();
    const clip = samples.subarray(frame * 160, (frame + 1550) * 160);
    for (const p of features(clip).pairs)
      if (p[0] < 1500) values.push(key(p) * stride + frame + p[0]);
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
  signal.throwIfAborted();
  if (values.length < 12) throw Error("Too little sound to index.");
  const id = crypto.randomUUID();
  const entry = {
    id,
    name: file.name,
    duration: samples.length / 8000,
    motion: motion(samples),
  };
  const sorted = Float64Array.from(values).sort();
  await store("readwrite", (tx) => {
    tx.objectStore("pairs").add(sorted, id);
    return tx.objectStore("names").add(entry);
  });
  return entry;
}

function score(data: Float64Array, pairs: Pair[]) {
  const votes = new Map<number, number>(),
    postings = new Map<number, number[]>();
  const selected: Pair[] = [];
  let count = 0,
    best = 0;
  for (const pair of pairs) {
    const hash = key(pair),
      base = hash * stride;
    let frames = postings.get(hash);
    if (!frames) {
      let lo = 0,
        hi = data.length;
      while (lo < hi) {
        const mid = (lo + hi) >>> 1;
        if (data[mid] < base) lo = mid + 1;
        else hi = mid;
      }
      frames = [];
      for (
        let i = lo;
        i < data.length && data[i] < base + stride && frames.length <= 128;
        i++
      )
        frames.push(data[i] - base);
      postings.set(hash, frames);
    }
    if (!frames.length || frames.length > 128) continue;
    selected.push(pair);
    for (const frame of frames) {
      const delta = frame - pair[0],
        n = (votes.get(delta) ?? 0) + 1;
      votes.set(delta, n);
      if (n > count) {
        best = delta;
        count = n;
      }
    }
    if (selected.length === 600) break;
  }
  return { votes, postings, selected, count, best };
}

export async function identify(
  samples: Float32Array,
  signal: AbortSignal,
  progress: (value: string) => void,
): Promise<Session> {
  const start = performance.now();
  const list = await entries();
  const passes = [0, 80].map((shift) => ({
    shift,
    analysis: features(samples.subarray(shift)),
  }));
  let leader:
    | (ReturnType<typeof score> & (typeof passes)[number] & { item: Entry })
    | undefined;
  let ties: string[] = [];
  for (const [i, item] of list.entries()) {
    signal.throwIfAborted();
    progress("Searching " + (i + 1) + " of " + list.length + "…");
    const data = await store<Float64Array | undefined>("readonly", (tx) =>
      tx.objectStore("pairs").get(item.id),
    );
    if (!data) continue;
    const winner = passes
      .map((p) => ({ ...p, ...score(data, p.analysis.pairs) }))
      .sort((a, b) => b.count - a.count)[0];
    if (!leader || winner.count > leader.count) {
      leader = { item, ...winner };
      ties = [item.name];
    } else if (winner.count === leader.count) ties.push(item.name);
  }
  if (!leader) throw Error("Add files in Library before searching.");

  const { item, analysis, selected, postings, votes, best, count, shift } =
    leader;
  // A single transient can produce many votes at a spurious offset.
  const regions = new Set(
    selected
      .filter((p) => postings.get(key(p))?.includes(p[0] + best))
      .map((p) => Math.floor(p[0] / 10)),
  );
  const match = result(
    samples,
    analysis,
    selected,
    postings,
    votes,
    best,
    count,
    start,
    "private/" + item.id,
    item.name,
    "My library",
    shift,
    2,
    count >= 12 && regions.size >= 3,
  );

  if (match.track && ties.length > 1) match.ties = ties;
  return match;
}
