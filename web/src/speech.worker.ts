import { env, pipeline } from "@huggingface/transformers";
env.allowLocalModels = false;
env.backends.onnx.wasm!.numThreads = 1;
env.backends.onnx.wasm!.proxy = false;
async function load() {
  return pipeline("automatic-speech-recognition", "Xenova/whisper-base.en", {
    device: "wasm",
    dtype: "q8",
  });
}
let model: ReturnType<typeof load> | undefined;
self.onmessage = async ({ data }: { data: Float32Array }) => {
  try {
    const transcribe = await (model ??= load());
    const result = await transcribe(data, { max_new_tokens: 60 });
    self.postMessage({
      text: (Array.isArray(result) ? result[0] : result).text.trim(),
    });
  } catch (error) {
    model = undefined;
    console.warn(error);
    self.postMessage({ error: true });
  }
};
