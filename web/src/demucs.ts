import FFT from "fft.js";

const samples = 343980,
  size = 4096,
  hop = size / 4,
  pad = 1.5 * hop;
const bins = size / 2,
  frames = Math.ceil(samples / hop),
  plane = bins * frames;
const fft = new FFT(size);
const hann = Float32Array.from(
  { length: size },
  (_, i) => Math.sin((Math.PI * i) / size) ** 2,
);

// HTDemucs consumes a stereo waveform plus planar real/imaginary STFT
// channels. Center padding cancels the first two discarded hops.
export function prepare(x: Float32Array) {
  if (x.length !== samples) throw Error("Expected 343980 mono samples");
  const waveform = new Float32Array(samples * 2),
    magSpec = new Float32Array(plane * 4);
  waveform.set(x);
  waveform.set(x, samples);
  const input = new Float32Array(size),
    freq = fft.createComplexArray();
  for (let f = 0; f < frames; f++) {
    for (let i = 0; i < size; i++) {
      const j = Math.abs(f * hop - pad + i);
      input[i] = hann[i] * x[j < samples ? j : 2 * samples - 2 - j];
    }
    fft.realTransform(freq, input);
    for (let b = 0; b < bins; b++) {
      const k = b * frames + f;
      magSpec[k] = freq[2 * b] / Math.sqrt(size);
      magSpec[plane + k] = freq[2 * b + 1] / Math.sqrt(size);
    }
  }
  magSpec.copyWithin(2 * plane, 0, 2 * plane);
  return { waveform, magSpec };
}

// Vocals are stem 3. Average the two channels before the inverse transform
// and leave the missing Nyquist bin at zero. Four overlapping periodic Hann
// windows have constant summed squared weight 3/2, including padded frames.
export function finish(wave: Float32Array, spec: Float32Array) {
  if (wave.length !== 12 * samples || spec.length !== 24 * plane)
    throw Error("Unexpected six-stem output");
  const result = new Float32Array(samples);
  for (let i = 0; i < samples; i++)
    result[i] = (wave[6 * samples + i] + wave[7 * samples + i]) / 2;
  const time = fft.createComplexArray(),
    freq = fft.createComplexArray();
  for (let f = 0; f < frames; f++) {
    for (let b = 0; b < bins; b++) {
      const k = 12 * plane + b * frames + f;
      freq[2 * b] = (spec[k] + spec[k + 2 * plane]) / 2;
      freq[2 * b + 1] = (spec[k + plane] + spec[k + 3 * plane]) / 2;
    }
    fft.completeSpectrum(freq);
    fft.inverseTransform(time, freq);
    const start = f * hop - pad;
    for (let i = Math.max(0, -start); i < size && start + i < samples; i++)
      result[start + i] += (time[2 * i] * hann[i] * Math.sqrt(size)) / 1.5;
  }
  return result;
}
