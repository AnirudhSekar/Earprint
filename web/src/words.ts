import { stemmer } from "stemmer";
import { decode } from "./browser";
export const enabled = import.meta.env.VITE_WORDS === "1";

let worker: Worker | undefined;
export async function transcribe(blob: Blob, signal: AbortSignal) {
  const audio = await decode(blob, 15, 8, 16000);
  signal.throwIfAborted();
  return new Promise<string>((resolve, reject) => {
    const w = (worker ??= new Worker(
      new URL("./speech.worker.ts", import.meta.url),
      { type: "module" },
    ));
    const stop = () => {
      w.terminate();
      worker = undefined;
      finish();
    };
    const timeout = setTimeout(stop, 90000);
    function finish(text?: string) {
      clearTimeout(timeout);
      signal.removeEventListener("abort", stop);
      w.onmessage = w.onerror = null;
      if (text !== undefined) resolve(text);
      else reject(Error("Transcription unavailable. Type the words below."));
    }
    signal.addEventListener("abort", stop, { once: true });
    w.onerror = stop;
    w.onmessage = (e) => finish(e.data.text);
    w.postMessage(audio, [audio.buffer]);
  });
}

async function load() {
  const response = await fetch("/words.dat");
  if (!response.ok || !response.body) throw Error();
  const data = new Uint8Array(
    await new Response(
      response.body.pipeThrough(new DecompressionStream("gzip")),
    ).arrayBuffer(),
  );
  const end = data.indexOf(10);
  const [vocab, names]: [string[], string[]] = JSON.parse(
    new TextDecoder().decode(data.subarray(0, end)),
  );
  const matrix = new Uint16Array(data.slice(end + 1).buffer);
  if (matrix.length !== names.length * 32) throw Error();
  const frequencies = new Uint32Array(vocab.length);
  for (const term of matrix) frequencies[term]++;
  const ids = new Map(vocab.map((word, i) => [word, i]));
  return (query: string[]) => {
    const weights = new Float32Array(vocab.length);
    for (const word of query) {
      const id = ids.get(stemmer(word)) ?? ids.get(word);
      if (id && id > 50)
        weights[id] = Math.log(names.length / (1 + frequencies[id]));
    }
    const hits = new Map<
      string,
      { name: string; score: number; versions: number }
    >();
    for (let i = 0; i < names.length; i++) {
      let count = 0,
        score = 0;
      for (let j = i * 32; j < (i + 1) * 32 && matrix[j]; j++) {
        const weight = weights[matrix[j]];
        if (weight) {
          count++;
          score += weight;
        }
      }
      if (count < 3 || score < 12) continue;
      // Collapse alternate editions. Prefer the original title when scores tie.
      const name = names[i],
        key = name.replace(/\s*\([^)]*\)\s*(?= ·)/g, "").toLowerCase();
      const prev = hits.get(key);
      if (!prev || score > prev.score)
        hits.set(key, { name, score, versions: 1 });
      else if (score === prev.score) {
        prev.versions++;
        if (name.length < prev.name.length) prev.name = name;
      }
    }
    return [...hits.values()]
      .sort((a, b) => b.score - a.score || b.versions - a.versions)
      .slice(0, 3)
      .map((x) => x.name);
  };
}
let index: ReturnType<typeof load> | undefined;
export async function lookup(query: string[]) {
  try {
    return (await (index ??= load()))(query);
  } catch {
    index = undefined;
    throw Error("Word index unavailable. Check your connection.");
  }
}
