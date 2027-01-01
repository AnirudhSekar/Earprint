import { env, pipeline } from "@huggingface/transformers";
env.allowLocalModels = false;
env.backends.onnx.wasm!.numThreads = 1;
env.backends.onnx.wasm!.proxy = false;
// Experimental HTDemucs vocal separation. On 18 singing clips it lowered
// correct-first hits from 3 to 1 and tripled speech time (reports/model17),
// so it stays off unless a build opts in.
const separating = import.meta.env.VITE_SEPARATE === "1";
const model = pipeline(
  "automatic-speech-recognition",
  "Xenova/whisper-base.en",
  {
    device: "wasm",
    dtype: "q8",
  },
).catch((error) => {
  console.warn(error);
  return null;
});
async function prepare(data: Float32Array) {
  if (!separating) return data;
  try {
    const { separate } = await import("./separate");
    return await separate(data);
  } catch (error) {
    console.warn(error);
    return data;
  }
}
self.onmessage = async ({ data }: { data: Float32Array }) => {
  try {
    const transcribe = await model;
    if (!transcribe) return self.postMessage({ error: true });
    const options: Record<string, unknown> = { max_new_tokens: 60 };
    // Suppress bracketed annotations such as "[Music]". On 18 singing clips
    // this added one correct first result without losing any (reports/model17).
    options.bad_words_ids = ["(", " (", "[", " ["].map((t) =>
      transcribe.tokenizer.encode(t, { add_special_tokens: false }),
    );
    const result = await transcribe(await prepare(data), options);
    self.postMessage({
      text: (Array.isArray(result) ? result[0] : result).text.trim(),
    });
  } catch (error) {
    console.warn(error);
    self.postMessage({ error: true });
  }
};
