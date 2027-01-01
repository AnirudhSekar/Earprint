import { InferenceSession, Tensor } from "onnxruntime-web";
import { prepare, finish } from "./demucs";

const url =
  "https://huggingface.co/RabiatS/audio-playground-models/resolve/8de95b8d7cea42d3c3bff2a00ea1956d59a90734/htdemucs_6s.onnx";
let session: Promise<InferenceSession> | undefined;
async function load() {
  const res = await fetch(url, { cache: "force-cache" });
  if (!res.ok) throw Error("Separator unavailable");
  const data = await res.arrayBuffer();
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
  if (
    Array.from(hash, (b) => b.toString(16).padStart(2, "0")).join("") !==
    "801a43e80858a22fc54fa8d9a72aae207c79e4662336b2d9ab79ea095e0cb90b"
  )
    throw Error("Separator verification failed");
  return InferenceSession.create(data, {
    executionProviders: ["webgpu"],
    enableCpuMemArena: false,
    enableMemPattern: false,
  });
}
const sample = (x: Float32Array, i: number) => {
  const j = Math.floor(i),
    f = i - j;
  return (1 - f) * (x[j] ?? 0) + f * (x[j + 1] ?? 0);
};
export async function separate(x: Float32Array) {
  const model = await (session ??= load().catch((e) => {
    session = undefined;
    throw e;
  }));
  const length = Math.min(x.length, 124800),
    offset = Math.floor((x.length - length) / 2);
  const input = new Float32Array(343980);
  for (let i = 0; i < (length * 441) / 160; i++)
    input[i] = sample(x, offset + (i * 160) / 441);
  const { waveform, magSpec } = prepare(input);
  const { spec, wave } = await model.run({
    mix: new Tensor("float32", waveform, [1, 2, 343980]),
    mag: new Tensor("float32", magSpec, [1, 4, 2048, 336]),
  });
  const result = finish(wave.data as Float32Array, spec.data as Float32Array);
  const out = new Float32Array(length);
  let peak = 0;
  for (let i = 0; i < length; i++) {
    out[i] = sample(result, (i * 441) / 160);
    peak = Math.max(peak, Math.abs(out[i]));
  }
  if (peak < 0.002) return new Float32Array(length);
  return out.map((v) => (v * 0.9) / peak);
}
