import FFT from "fft.js";

// Optional second pass for 16 kHz mono clips. Estimate persistent backing
// energy per frequency and keep a soft floor for sustained vowels.
export function enhance(audio: Float32Array): Float32Array {
  const size = 1024,
    hop = size / 2;
  if (audio.length < size) return audio.slice();
  const fft = new FFT(size);
  const window = Float32Array.from({ length: size }, (_, i) =>
    Math.sin((Math.PI * i) / size),
  );
  const frame = new Float32Array(size);
  const spectrum = fft.createComplexArray(),
    time = fft.createComplexArray();
  const count = Math.ceil(audio.length / hop) + 1;
  const bins = Array.from({ length: hop + 1 }, () => new Float32Array(count));
  function analyze(start: number) {
    for (let i = 0; i < size; i++)
      frame[i] = (audio[start + i] ?? 0) * window[i];
    fft.realTransform(spectrum, frame);
  }
  for (let j = 0; j < count; j++) {
    analyze((j - 1) * hop);
    for (let k = 0; k <= hop; k++)
      bins[k][j] = spectrum[2 * k] ** 2 + spectrum[2 * k + 1] ** 2;
  }
  const background = bins.map(
    (row) => row.slice().sort()[Math.floor(count * 0.6)],
  );
  const result = new Float32Array(audio.length);
  for (let j = 0; j < count; j++) {
    const start = (j - 1) * hop;
    analyze(start);
    for (let k = 0; k <= hop; k++) {
      const power = bins[k][j];
      const gain =
        (0.2 + (0.8 * power) / (power + 4 * background[k] + 1e-14)) *
        Math.min(1, (k / 7) ** 2);
      spectrum[2 * k] *= gain;
      spectrum[2 * k + 1] *= gain;
    }
    fft.completeSpectrum(spectrum);
    fft.inverseTransform(time, spectrum);
    // The two overlapping squared sine windows sum to one.
    for (let i = Math.max(0, -start); i < size && start + i < audio.length; i++)
      result[start + i] += time[2 * i] * window[i];
  }
  return result;
}
