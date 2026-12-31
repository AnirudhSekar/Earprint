import { env, pipeline } from "@huggingface/transformers";
env.allowLocalModels = false;
env.backends.onnx.wasm!.numThreads = 1;
env.backends.onnx.wasm!.proxy = false;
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
self.onmessage = async ({ data }: { data: Float32Array }) => {
  try {
    const transcribe = await model;
    if (!transcribe) return self.postMessage({ error: true });
    const result = await transcribe(data, { max_new_tokens: 60 });
    self.postMessage({
      text: (Array.isArray(result) ? result[0] : result).text.trim(),
    });
  } catch (error) {
    console.warn(error);
    self.postMessage({ error: true });
  }
};
