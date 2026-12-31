import FFT from "fft.js";

// One coarse interval every 200 ms. Discard absolute key and ignore silent windows.
const taper = Float32Array.from(
  { length: 1024 },
  (_, i) => 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / 1023),
);
export function motion(x: Float32Array, step = 1600) {
  const fft = new FFT(1024),
    out = fft.createComplexArray(),
    window = new Float32Array(taper.length);
  const changes: number[] = [];
  let last = 0;
  for (let i = 0; i + 1024 <= x.length; i += step) {
    for (let j = 0; j < taper.length; j++) window[j] = taper[j] * x[i + j];
    fft.realTransform(out, window);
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

// Isolate sustained harmonics in the query spectrum. The temporal median
// suppresses short transients, the frequency median estimates broadband energy.
// Keep only pitch changes, never synthesize or store separated audio.
export function vocalMotion(x: Float32Array) {
  const fft = new FFT(1024),
    out = fft.createComplexArray(),
    window = new Float32Array(taper.length);
  const frames: Float32Array[] = [];
  for (let i = 0; i + 1024 <= x.length; i += 400) {
    for (let j = 0; j < taper.length; j++) window[j] = taper[j] * x[i + j];
    fft.realTransform(out, window);
    const frame = new Float32Array(480);
    for (let k = 0; k < frame.length; k++)
      frame[k] = Math.hypot(out[k * 2], out[k * 2 + 1]);
    frames.push(frame);
  }
  const result: number[] = [];
  let last = 0;
  const median = (a: number[]) => a.sort((u, v) => u - v)[a.length >> 1];
  for (let i = 0; i < frames.length; i += 4) {
    const frame = frames[i],
      bands = new Float32Array(460);
    for (let k = 8; k < bands.length; k++) {
      const h = median([
        frames[Math.max(0, i - 1)][k],
        frame[k],
        frames[Math.min(frames.length - 1, i + 1)][k],
      ]);
      const p = median([
        frame[k - 6],
        frame[k - 3],
        frame[k],
        frame[k + 3],
        frame[k + 6],
      ]);
      bands[k] = (frame[k] * h * h) / (h * h + p * p + 1e-12);
    }
    let best = 1e-5,
      peak = 0;
    const near = (k: number) => Math.max(bands[k - 1], bands[k], bands[k + 1]);
    for (let k = 11; k < 115; k++) {
      const score =
        bands[k] + 0.64 * near(2 * k) + 0.42 * near(3 * k) + 0.28 * near(4 * k);
      if (score > best && bands[k] > 0.16 * score) {
        peak = k;
        best = score;
      }
    }
    const note = peak ? Math.round(12 * Math.log2(peak)) : 0;
    result.push(last && note ? Math.max(-12, Math.min(12, note - last)) : 127);
    last = note;
  }
  return Int8Array.from(result);
}

// Banded dynamic time warping permits local timing variation of up to 600 ms.
// Penalize skipped transitions so a nearly flat phrase cannot dominate.
export function warp(q: Int8Array, row: Int8Array, start: number) {
  const n = q.length;
  let prev = new Float32Array(n + 1).fill(Infinity),
    cur = prev.slice();
  prev[0] = 0;
  for (let i = 1; i <= n; i++) {
    cur.fill(Infinity);
    for (let j = Math.max(1, i - 3); j <= Math.min(n, i + 3); j++) {
      const a = q[i - 1],
        b = row[start + j - 1];
      const loss =
        a === b
          ? 0
          : a === 127 || b === 127
            ? 1
            : Math.min(1, Math.abs(a - b) * 0.4);
      cur[j] = Math.min(prev[j - 1] + loss, prev[j] + 0.62, cur[j - 1] + 0.62);
    }
    const tmp = prev;
    prev = cur;
    cur = tmp;
  }
  return 1 - prev[n] / n;
}

export function rank(x: Float32Array, rows: Int8Array[]) {
  const scores = new Float32Array(rows.length);
  const shortlist = new Map<
    number,
    { offset: number; similarity: number; q: Int8Array }
  >();
  // Group nonzero reference transitions once for all tempo and phase passes.
  const offsets = new Uint32Array(rows.length * 26);
  const Position = rows.every((row) => row.length <= 256)
    ? Uint8Array
    : Uint32Array;
  const positions = new Position(
    rows.reduce((sum, row) => sum + row.length, 0),
  );
  let end = 0;
  for (let id = 0; id < rows.length; id++) {
    const row = rows[id],
      base = id * 26;
    for (let i = 0; i < row.length; i++)
      if (row[i] && row[i] !== 127) offsets[base + row[i] + 12]++;
    for (let j = base; j < base + 26; j++) offsets[j] = end += offsets[j];
    for (let i = row.length - 1; i >= 0; i--)
      if (row[i] && row[i] !== 127)
        positions[--offsets[base + row[i] + 12]] = i;
  }
  // A sparse dot product between interval vectors at every reference offset.
  // Identical intervals contribute two units, adjacent nonzero intervals one.
  for (const [step, start] of [
    [1600, 0],
    [1600, 533],
    [1600, 1067],
    [1440, 0],
    [1760, 0],
    [1280, 0],
    [1920, 0],
    [0, 0],
  ]) {
    const q = step ? motion(x.subarray(start), step) : vocalMotion(x);
    const keys: number[] = [];
    for (let i = 1; i < q.length; i++)
      if (q[i] !== 127 && q[i] !== 0) keys.push(i);
    const n = keys.length;
    if (n < 8) continue;
    const threshold =
      rows.length > 1000 ? Math.max(0.63, 0.9 - n * 0.009) : 0.63;
    const minimum = Math.ceil(2 * n * (threshold - 0.11));
    // Invert the query so a reference interval touches only compatible
    // query positions. Pad both ends to avoid branching for partial overlaps.
    const postings = Array.from({ length: 25 }, () => [] as number[]);
    for (const k of keys) {
      for (let v = Math.max(-12, q[k] - 1); v <= Math.min(12, q[k] + 1); v++)
        if (v !== 0)
          postings[v + 12].push(((q.length - k) << 1) + Number(v === q[k]));
    }
    let votes = new Uint16Array(256);
    for (let id = 0; id < rows.length; id++) {
      const row = rows[id];
      if (row.length < q.length) continue;
      let best = minimum - 1,
        at = -1;
      if (votes.length < row.length + q.length)
        votes = new Uint16Array(row.length + q.length);
      else votes.fill(0, 0, row.length + q.length);
      for (let k = 0; k < 25; k++) {
        const list = postings[k],
          index = id * 26 + k;
        const lo = offsets[index],
          hi = offsets[index + 1];
        if (lo === hi) continue;
        for (let j = 0; j < list.length; j++) {
          const packed = list[j],
            shift = packed >>> 1,
            weight = 1 + (packed & 1);
          for (let i = lo; i < hi; i++) votes[positions[i] + shift] += weight;
        }
      }
      for (let pos = q.length; pos <= row.length; pos++) {
        if (votes[pos] > best) {
          best = votes[pos];
          at = pos - q.length;
        }
      }
      if (at < 0) continue;
      const similarity = best / (2 * n);
      if (similarity >= threshold)
        scores[id] = Math.max(scores[id], similarity);
      if (similarity > (shortlist.get(id)?.similarity ?? 0))
        shortlist.set(id, { offset: at, similarity, q });
    }
  }
  const candidates = [...shortlist]
    .sort((a, b) => b[1].similarity - a[1].similarity)
    .slice(0, 96);
  for (const [id, { offset, similarity, q }] of candidates) {
    // Recheck nearby alignments when a singer drifts off the beat.
    let refined = 0;
    for (
      let at = Math.max(0, offset - 2);
      at <= Math.min(offset + 2, rows[id].length - q.length);
      at++
    )
      refined = Math.max(refined, warp(q, rows[id], at));
    if (scores[id] || refined >= 0.83)
      scores[id] = 0.72 * similarity + 0.28 * refined;
  }
  return [...scores.entries()]
    .filter(([, score]) => score > 0)
    .map(([id, score]) => ({ id, score }))
    .sort((a, b) => b.score - a.score);
}
