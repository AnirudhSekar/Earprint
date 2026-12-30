import { motions } from "./catalog";
import { entries } from "./personal";

export async function suggest(
  audio: Float32Array,
  mine: boolean,
  signal: AbortSignal,
) {
  if (audio.length < 6 * 8000)
    throw Error("Use 6–15 seconds of singing or humming.");
  const items = mine
    ? (await entries()).filter((x) => x.motion)
    : await motions(signal);
  signal.throwIfAborted();
  if (!items.length)
    throw Error(
      "Add or reimport tracks in My library to enable melody search.",
    );
  const worker = new Worker(new URL("./motion.worker.ts", import.meta.url), {
    type: "module",
  });
  return new Promise<string[]>((resolve, reject) => {
    const abort = () => {
      worker.terminate();
      reject(signal.reason);
    };
    signal.addEventListener("abort", abort, { once: true });
    worker.onerror = () => {
      worker.terminate();
      reject(Error("Could not compare melodies."));
    };
    worker.onmessage = ({
      data,
    }: {
      data: { id: number; score: number }[];
    }) => {
      worker.terminate();
      signal.removeEventListener("abort", abort);
      resolve(data.map((x) => items[x.id].name));
    };
    worker.postMessage({ audio, rows: items.map((item) => item.motion) });
  });
}
