// Replay with a fresh logical cache per clip. Count static asset bytes, excluding HTTP overhead.
import { readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { Catalog, type Manifest } from "../src/catalog";
const path = process.argv[2];
const read = (file: string) => readFileSync(join(path, file));
const manifest: Manifest = JSON.parse(read("manifest.json").toString());
const directory = read(manifest.directory.file);
const index = new Catalog(JSON.parse(read(manifest.tracks.file).toString()));
for (const [id, parts] of manifest.shards.entries())
  index.add(
    id,
    parts.map((a) => Uint8Array.from(read(a.file)).buffer),
    parts,
  );
const initial =
  statSync(join(path, "manifest.json")).size +
  manifest.directory.bytes +
  manifest.tracks.bytes;
async function replay() {
  const data = readFileSync(0);
  const samples = new Float32Array(
    data.buffer,
    data.byteOffset,
    data.length / 4,
  );
  if (samples.length % 40000)
    throw Error("Expected complete five-second 8 kHz clips");
  if (process.argv[3]) {
    const ids: number[] = JSON.parse(
      readFileSync(process.argv[3], "utf8"),
    ).held;
    if (samples.length !== ids.length * 40000)
      throw Error("Incorrect held-out sample count");
    const omitted = new Set(ids);
    const visit = index.visit.bind(index);
    index.visit = (pair, fn) =>
      visit(pair, (id, t) => {
        if (!omitted.has(id)) fn(id, t);
      });
    for (const [j, source] of ids.entries()) {
      const r = await index.recognize(
        samples.subarray(j * 40000, (j + 1) * 40000),
      );
      console.log(
        JSON.stringify({
          source,
          track: r.track,
          votes: r.votes,
          ms: r.match_ms,
        }),
      );
    }
    return;
  }
  for (let i = 0; i < samples.length; i += 40000) {
    const clip = samples.subarray(i, i + 40000);
    // Reuse decoded partitions. Only visible partitions participate in search.
    const cold: Catalog = Object.create(index);
    cold.shards = new Map();
    let bytes = initial;
    const result = await cold.recognize(clip, {
      directory,
      manifest,
      async load(ids) {
        for (const id of ids) {
          cold.shards.set(id, index.shards.get(id)!);
          for (const part of manifest.shards[id]) bytes += part.bytes;
        }
      },
    });
    const full = await index.recognize(clip);
    console.log(
      JSON.stringify({
        bytes,
        track: result.track,
        full: [full.track, full.votes, full.offset_seconds],
      }),
    );
  }
}
replay().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
