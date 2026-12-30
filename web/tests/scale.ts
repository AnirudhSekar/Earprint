import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import assert from "node:assert/strict";
import { Catalog, type Manifest } from "../src/catalog";
import { key, type Pair } from "../src/browser";
const dir = process.argv[2] ?? "reports/p12";
const read = (path: string) => readFileSync(join("web/dist/catalog", path));
const manifest: Manifest = JSON.parse(read("manifest.json").toString());
const cases = JSON.parse(readFileSync(join(dir, "cases.json"), "utf8"));
assert.equal(cases.tracks, manifest.tracks.sha256);
const held = new Set<number>(cases.held);
class Evaluation extends Catalog {
  override visit(pair: Pair, fn: (id: number, frame: number) => void) {
    super.visit(pair, (id, t) => {
      if (!held.has(id)) fn(id, t);
    });
  }
}
const index = new Evaluation(JSON.parse(read(manifest.tracks.file).toString()));
for (const [id, parts] of manifest.shards.entries()) {
  index.add(
    id,
    parts.map((a) => Uint8Array.from(read(a.file)).buffer),
    parts,
  );
}
// Exhaustive Phase 11 map votes over exactly the same single-pass postings.
function baseline(pairs: Pair[]) {
  const all = pairs.filter((p) => index.counts[key(p)]);
  const selected =
    all.length <= 600
      ? all
      : Array.from(
          { length: 600 },
          (_, i) => all[Math.floor((i * (all.length - 1)) / 599)],
        );
  let winner = 0,
    count = 0,
    rival = 0;
  const bins = new Map<number, number>();
  for (const p of selected)
    index.visit(p, (id, frame) => {
      const bin = (id << 12) + 2048 + frame - p[0];
      const n = (bins.get(bin) ?? 0) + 1;
      bins.set(bin, n);
      if (n > count || (n === count && bin < winner)) {
        winner = bin;
        count = n;
      }
    });
  const id = winner >>> 12,
    tied = new Set<number>();
  for (const [bin, n] of bins) {
    if (bin >>> 12 === id) continue;
    rival = Math.max(rival, n);
    if (n === count) tied.add(bin >>> 12);
  }
  return { id, count, best: (winner & 4095) - 2048, rival, tied };
}
const raw = readFileSync(join(dir, "queries.bin"));
const input = new Uint32Array(raw.buffer, raw.byteOffset, raw.length / 4);
const rows = [];
for (let i = 0; i < input.length;) {
  const source = input[i++],
    len = input[i++],
    pairs: Pair[] = [];
  for (let j = 0; j < len; j++) {
    const v = input[i++],
      t = v & 2047,
      k = v >>> 11;
    pairs.push([t, k >>> 13, t + (k & 31), (k >>> 5) & 255]);
  }
  const swap = rows.length % 2;
  const begin = performance.now();
  const a = swap ? index.search(pairs) : baseline(pairs);
  const mid = performance.now();
  const b = swap ? baseline(pairs) : index.search(pairs);
  const end = performance.now();
  for (const field of ["id", "count", "best", "rival", "tied"] as const)
    assert.deepEqual(a[field], b[field]);
  const known = !held.has(source);
  const label = known
    ? cases.labels[(rows.length - held.size) % cases.labels.length]
    : "held";
  const accepted = a.count >= 12 && a.count >= 2 * a.rival;
  rows.push({
    source,
    label,
    genre: cases.genres[source],
    correct: accepted && a.id === source,
    wrong: accepted && a.id !== source,
    before: swap ? end - mid : mid - begin,
    after: swap ? mid - begin : end - mid,
  });
  if (rows.length % 5000 === 0) console.log(rows.length);
}
assert.equal(
  rows.length,
  held.size +
    (Object.keys(cases.genres).length - held.size) * cases.labels.length,
);
writeFileSync(join(dir, "voting.json"), JSON.stringify(rows));
for (const label of ["all", "held", ...cases.labels]) {
  const group = rows.filter((r) => label === "all" || r.label === label);
  console.log(
    label,
    group.length,
    group.filter((r) => r.correct).length,
    group.filter((r) => r.wrong).length,
    ...(["before", "after"] as const).map((k) => {
      const t = group.map((r) => r[k]).sort((a, b) => a - b);
      return [t[Math.floor(t.length * 0.5)], t[Math.floor(t.length * 0.95)]];
    }),
  );
}

// Group known queries by the source file's self-reported ID3 genre.
const genres = new Map<
  string,
  { queries: number; correct: number; wrong: number }
>();
for (const row of rows) {
  if (row.label === "held") continue;
  const group = genres.get(row.genre) ?? { queries: 0, correct: 0, wrong: 0 };
  group.queries++;
  group.correct += Number(row.correct);
  group.wrong += Number(row.wrong);
  genres.set(row.genre, group);
}
writeFileSync(
  join(dir, "genres.json"),
  JSON.stringify(Object.fromEntries(genres), null, 2),
);
