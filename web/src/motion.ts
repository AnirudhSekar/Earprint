import FFT from "fft.js";

// One coarse interval every 200 ms. Discard absolute key and ignore silent windows.
const taper = Float32Array.from(
  { length: 1024 },
  (_, i) => 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / 1023),
);
export function motion(x: Float32Array, step = 1600) {
  const fft = new FFT(1024),
    out = fft.createComplexArray();
  const changes: number[] = [];
  let last = 0;
  for (let i = 0; i + 1024 <= x.length; i += step) {
    fft.realTransform(
      out,
      taper.map((v, j) => v * x[i + j]),
    );
    let peak = 0,
      best = 1e-10;
    for (let k = 11; k < 115; k++) {
      const p = out[2 * k] ** 2 + out[2 * k + 1] ** 2;
      if (p > best) {
        best = p;
        peak = k;
      }
    }
    const note = peak ? Math.round(12 * Math.log2(peak)) : 0;
    changes.push(last && note ? Math.max(-12, Math.min(12, note - last)) : 127);
    last = note;
  }
  return Int8Array.from(changes);
}

export function rank(x: Float32Array, rows: Int8Array[]) {
  const scores = rows.map((_, id) => ({ id, score: 0 }));
  // Three phases cover clips starting between the reference sampling instants.
  for (const [step, start] of [
    [1600, 0],
    [1600, 533],
    [1600, 1067],
    [1440, 0],
    [1760, 0],
    [1280, 0],
    [1920, 0],
  ]) {
    const q = motion(x.subarray(start), step);
    const keys: number[] = [];
    for (let i = 1; i < q.length; i++)
      if (q[i] !== 127 && q[i] !== 0) keys.push(i);
    if (keys.length < 8) continue;
    // Test informative transitions first, abandoning offsets that cannot pass.
    keys.sort((a, b) => Math.abs(q[b]) - Math.abs(q[a]));
    const n = keys.length;
    // Short, sparse phrases collide more often in large collections.
    const threshold =
      rows.length > 1000 ? Math.max(0.63, 0.9 - n * 0.009) : 0.63;
    const allowed = Math.floor(2 * n * (1 - threshold));
    for (let id = 0; id < rows.length; id++) {
      const row = rows[id];
      let limit = Math.min(allowed, (1 - scores[id].score) * 2 * n);
      for (let offset = 0; offset <= row.length - q.length; offset++) {
        let loss = 0;
        for (let j = 0; j < n; j++) {
          const k = keys[j],
            v = row[offset + k];
          loss += v === q[k] ? 0 : v !== 0 && Math.abs(v - q[k]) === 1 ? 1 : 2;
          if (loss > limit) break;
        }
        if (loss <= limit) {
          limit = loss;
          scores[id].score = 1 - loss / (2 * n);
        }
      }
    }
  }
  return scores.filter((s) => s.score > 0).sort((a, b) => b.score - a.score);
}
