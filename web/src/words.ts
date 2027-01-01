import { enhance } from "./vocal";
import { buildSearch, words, confirm } from "./ranking";
import { decode } from "./browser";
export const enabled = import.meta.env.VITE_WORDS === "1";

let worker: Worker | undefined;
export async function transcribe(
  blob: Blob,
  signal: AbortSignal,
  filtered = false,
) {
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
    w.onmessage = (e) => (e.data.error ? stop() : finish(e.data.text));
    // Start the worker and its model download alongside 16 kHz decoding.
    decode(blob, 15, 8, 16000)
      .then((audio) => {
        if (worker !== w) return;
        const input = filtered ? enhance(audio) : audio;
        w.postMessage(input, [input.buffer]);
      })
      .catch(() => {
        if (worker === w) stop();
      });
  });
}

async function load(signal?: AbortSignal) {
  const response = await fetch("/words.dat", { signal });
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
  return buildSearch(vocab, names, matrix);
}
let index: ReturnType<typeof load> | undefined;
export async function lookup(
  query: string[],
  melodies: string[] = [],
  signal?: AbortSignal,
  strict = false,
) {
  try {
    return (await (index ??= load(signal)))(query, melodies, strict);
  } catch {
    index = undefined;
    throw Error("Word index unavailable. Check your connection.");
  }
}

export async function recordedMatches(
  text: string,
  melodies: string[],
  retry: () => Promise<string>,
  signal?: AbortSignal,
) {
  const tokens = words(text);
  if (tokens.length < 3) return [];
  const first = await lookup(tokens, melodies, signal);
  if (first.length < 2) return first;
  const alternate = words(await retry().catch(() => ""));
  if (alternate.length < 3) return first;
  return confirm(first, await lookup(alternate, melodies));
}
