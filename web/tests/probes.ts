// Seeded non-musical test signals exercise pitch scaling and local timing jitter.
// These are DSP controls, not samples of human singing or humming.
import { motion, rank } from "../src/motion";
let state = 714;
function random() {
  state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
  return state / 4294967296;
}
function probe(
  frequencies: number[],
  step: number,
  ratio: number,
  harmonics: boolean,
  jitter: boolean,
) {
  const x = new Float32Array(step * frequencies.length);
  let phase = 0,
    start = 0;
  for (const [i, f] of frequencies.entries()) {
    const end =
      (i + 1) * step + (jitter ? Math.floor((random() - 0.5) * 480) : 0);
    for (let t = start; t < end && t < x.length; t++) {
      phase += (2 * Math.PI * f * ratio) / 8000;
      x[t] =
        0.2 * Math.sin(phase) +
        (harmonics
          ? 0.24 * Math.sin(2 * phase) + 0.13 * Math.sin(3 * phase)
          : 0);
    }
    start = end;
  }
  return x;
}
const signals = Array.from({ length: 500 }, () =>
  Array.from({ length: 40 }, () => 150 + random() * 238),
);
const rows = signals.map((f) => motion(probe(f, 1600, 1, false, false)));
for (const rich of [false, true]) {
  let first = 0,
    top3 = 0,
    empty = 0;
  for (let j = 0; j < 250; j++) {
    const id = j + (rich ? 250 : 0);
    const x = probe(
      signals[id],
      j % 2 ? 1440 : 1760,
      0.88 + 0.25 * random(),
      rich,
      true,
    );
    const results = rank(x, rows);
    if (results[0]?.id === id) first++;
    if (results.slice(0, 3).some((r) => r.id === id)) top3++;
    if (!results.length) empty++;
  }
  console.log({ rich, first, top3, empty });
}
