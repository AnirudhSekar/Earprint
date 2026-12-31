import { singingEnabled, singingMatch } from "../src/singing";
import { enhance } from "../src/vocal";
import { lookup, recordedMatches } from "../src/words";
import { combine } from "../src/ranking";
import { rank } from "../src/motion";
import { Catalog } from "../src/catalog";

const file = async (path: string) =>
  (await fetch("/catalog/" + path)).arrayBuffer();
async function setup() {
  const m = await (await fetch("/catalog/manifest.json")).json();
  const catalog = new Catalog(
    JSON.parse(new TextDecoder().decode(await file(m.tracks.file))),
  );
  const data = await file(m.motion.file);
  const rows = catalog.tracks.map((_, i) => new Int8Array(data, i * 150, 150));
  for (const [i, parts] of m.shards.entries())
    catalog.add(
      i,
      await Promise.all(parts.map((p: { file: string }) => file(p.file))),
      parts,
    );
  const visit = catalog.visit.bind(catalog);
  await lookup([]);
  let model: Worker | undefined;
  return async (
    id: string,
    title: string,
    bytes: string,
    workerFile: string,
  ) => {
    const audio = new Float32Array(
      Uint8Array.from(atob(bytes), (c) => c.charCodeAt(0)).buffer,
    );
    const samples = audio.filter((_, i) => !(i % 2));
    const excluded = new Set(id === "050460" ? [id, "055286"] : [id]);
    const skip = (i: number) => excluded.has(catalog.tracks[i][0]);
    catalog.visit = visit;
    const control = id
      ? ((await catalog.recognize(samples)).track?.includes(id) ?? false)
      : null;
    catalog.visit = (p, fn) =>
      visit(p, (j, t) => {
        if (!skip(j)) fn(j, t);
      });
    const r = await catalog.recognize(samples);
    const start = performance.now();
    const tunes = rank(
      samples,
      rows.map((row, i) => (skip(i) ? new Int8Array() : row)),
    )
      .slice(0, 3)
      .map((x) => catalog.tracks[x.id][1]);
    const speech = performance.now();
    const worker = (model ??= new Worker(workerFile, { type: "module" }));
    const recognize = (input: Float32Array) =>
      new Promise<string>((resolve, reject) => {
        worker.onmessage = (e) =>
          e.data.error
            ? reject(Error("Model unavailable"))
            : resolve(e.data.text);
        worker.onerror = reject;
        worker.postMessage(input);
      });
    const text = await recognize(audio);
    let retryMs = 0;
    const search = performance.now();
    if (r.title && r.votes < 12) tunes.push(r.title);
    const names = await recordedMatches(text, tunes, async () => {
      const t = performance.now();
      const result = await recognize(enhance(audio));
      retryMs = Math.round(performance.now() - t);
      return result;
    });
    const hits =
      r.title && r.status === "match" && r.votes >= 12
        ? [r.title]
        : combine(names, tunes);
    const searchMs = Math.round(performance.now() - search) - retryMs;
    let singingMs = 0;
    if (singingEnabled && hits.length === 0) {
      const t = performance.now();
      hits.push(...(await singingMatch(audio, new AbortController().signal)));
      singingMs = Math.round(performance.now() - t);
    }
    const norm = (s: string) =>
      s
        .toLowerCase()
        .split(/ · |[[(]/)[0]
        .replace(/[^a-z0-9]/g, "");
    return {
      control,
      acousticMs: Math.round(r.match_ms),
      hit: hits.findIndex((h) => norm(h) === norm(title)) + 1,
      suggested: hits.length > 0,
      melodyMs: Math.round(speech - start),
      speechMs: Math.round(search - speech),
      retryMs,
      searchMs,
      singingMs,
    };
  };
}
Object.assign(window, { setup });
