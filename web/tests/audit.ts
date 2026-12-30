// Offline release check. Exercise the exact reader and voting code shipped to browsers.
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { join } from "node:path";
import { strict as assert } from "node:assert";
import { Catalog } from "../src/catalog";
import type { Pair } from "../src/browser";

const path = process.argv[2] ?? "dist/catalog";
const manifest = JSON.parse(readFileSync(join(path, "manifest.json"), "utf8"));
function read(asset: { file: string; sha256: string; bytes: number }) {
  const bytes = readFileSync(join(path, asset.file));
  assert.equal(bytes.length, asset.bytes);
  assert.equal(createHash("sha256").update(bytes).digest("hex"), asset.sha256);
  return bytes;
}
const catalog = new Catalog(JSON.parse(read(manifest.tracks).toString("utf8")));
assert.equal(catalog.tracks.length, 24982);
assert.equal(new Set(catalog.tracks.map((row) => row[0])).size, 24982);
assert.equal(manifest.shards.length, 4);
for (const asset of manifest.shards)
  catalog.add(Uint8Array.from(read(asset)).buffer);

// Invert a bounded sample per ID, then search it against all IDs at offset zero.
const queries: Pair[][] = catalog.tracks.map(() => []);
const counts = new Uint32Array(queries.length);
for (let hash = 0; hash < catalog.counts.length; hash++) {
  if (!catalog.counts[hash]) continue;
  const pair: Pair = [0, hash >>> 13, hash & 31, (hash >>> 5) & 255];
  catalog.visit(pair, (id, t) => {
    counts[id]++;
    if (queries[id].length < 40)
      queries[id].push([t, pair[1], pair[2] + t, pair[3]]);
  });
}
let tied = 0;
for (const [id, pairs] of queries.entries()) {
  assert.ok(pairs.length >= 12);
  const result = catalog.search(pairs);
  assert.equal(result.count, pairs.length);
  assert.ok(result.id === id || result.tied.has(id));
  if (result.tied.size) tied++;
}
console.log({ tracks: queries.length, minimum: Math.min(...counts), tied });
