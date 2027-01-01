import { stemmer } from "stemmer";

export const words = (text: string) =>
  text
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/['’]/g, "")
    .match(/[\p{L}\p{N}]+/gu) ?? [];

const title = (name: string) => words(name.split(/ · |[([]/)[0]).join(" ");

// Conservative English consonant key. Only use it to support two exact terms.
function sound(word: string) {
  return word
    .replace(/ph/g, "f")
    .replace(/ck|qu|c/g, "k")
    .replace(/ght/g, "t")
    .replace(/(.)\1+/g, "$1")
    .replace(/(?!^)[aeiouy]/g, "");
}

export function buildSearch(
  vocab: string[],
  names: string[],
  matrix: Uint16Array,
) {
  const frequencies = new Uint32Array(vocab.length);
  for (let i = 0; i < matrix.length; i++) frequencies[matrix[i]]++;
  const ids = new Map(vocab.map((word, i) => [word, i]));
  const sounds = vocab.map(sound);
  const titles: string[] = [];
  const weights = new Uint8Array(vocab.length);
  const idf = Float32Array.from(frequencies, (n) =>
    Math.log(names.length / (1 + n)),
  );
  // Invert once. Splitting by high row bits keeps each posting at two bytes.
  const blocks: {
    base: number;
    offsets: Uint32Array;
    postings: Uint16Array;
  }[] = [];
  const size = 65536;
  for (let base = 0; base < names.length; base += size) {
    const rows = matrix.subarray(base * 32, (base + size) * 32);
    const offsets = new Uint32Array(vocab.length + 1);
    for (let i = 0; i < rows.length; i++) if (rows[i]) offsets[rows[i]]++;
    for (let i = 1; i < offsets.length; i++) offsets[i] += offsets[i - 1];
    const postings = new Uint16Array(offsets[vocab.length]);
    for (let i = 0; i < rows.length; i++)
      if (rows[i]) postings[--offsets[rows[i]]] = i >>> 5;
    blocks.push({ base, offsets, postings });
  }
  const counts = new Uint8Array(names.length);
  const scores = new Float64Array(names.length);
  const near = new Float64Array(names.length);
  return (query: string[], melodies: string[] = [], strict = false) => {
    const phrase = " " + query.join(" ") + " ";
    const tunes = new Set(melodies.map(title));
    const keys = new Set<string>();
    weights.fill(0);
    for (const word of new Set(query)) {
      const stem = stemmer(word);
      const id = ids.get(stem) ?? ids.get(word);
      if (id && id > 50) weights[id] = 2;
      else if (!id && word.length >= 5 && sound(stem).length >= 3)
        keys.add(sound(stem));
    }
    if (keys.size)
      for (let i = 51; i < sounds.length; i++)
        if (!weights[i] && keys.has(sounds[i])) weights[i] = 1;
    const hits = new Map<
      string,
      { name: string; score: number; versions: number }
    >();
    const weak = new Map<string, Set<string>>();
    const supported = new Map<string, string>();
    counts.fill(0);
    scores.fill(0);
    near.fill(0);
    for (let id = 51; id < weights.length; id++) {
      if (!weights[id]) continue;
      for (const { base, offsets, postings } of blocks) {
        for (let j = offsets[id]; j < offsets[id + 1]; j++) {
          const i = base + postings[j];
          if (weights[id] === 2) {
            counts[i]++;
            scores[i] += idf[id];
          } else near[i] = Math.max(near[i], idf[id] * 0.55);
        }
      }
    }
    for (let i = 0; i < names.length; i++) {
      const exact = counts[i];
      // Singing ASR can repeat the same mistake on both audio views.
      // Require four indexed terms before admitting an extra candidate.
      if (exact < (strict ? 4 : 2)) continue;
      const key = (titles[i] ??= title(names[i]));
      const sung =
        key.length >= 10 &&
        key.length < phrase.length &&
        key.includes(" ") &&
        phrase.includes(" " + key + " ");
      const tune = tunes.has(key);
      const score = scores[i] + (near[i] + (sung ? 5 : 0) + (tune ? 6 : 0));
      if (!sung && exact < 3 && !near[i] && !tune) continue;
      if (strict && score < 18) continue;
      const name = names[i];
      if (score < (sung || tune ? 12 : 14)) {
        // Rescue one unambiguous title only. Alternate editions by the same
        // artist do not count as independent support for sparse term overlap.
        if (sung && new Set(key.split(" ")).size >= 3 && score >= 9)
          supported.set(key, name);
        else if (exact >= 3 && scores[i] >= 12 && key.length >= 5) {
          const artists = weak.get(key) ?? new Set<string>();
          const artist = name.split(" · ")[1];
          if (!artist) continue;
          artists.add(artist.toLowerCase());
          weak.set(key, artists);
          if (artists.size >= 6) supported.set(key, name.split(" · ")[0]);
        }
        continue;
      }
      const prev = hits.get(key);
      if (!prev || score > prev.score)
        hits.set(key, { name, score, versions: 1 });
      else if (score === prev.score) {
        prev.versions++;
        if (name.length < prev.name.length) prev.name = name;
      }
    }
    if (!hits.size && !melodies.length && supported.size === 1)
      return [...supported.values()];
    return [...hits.values()]
      .sort((a, b) => b.score - a.score || b.versions - a.versions)
      .slice(0, 3)
      .map((x) => x.name);
  };
}

export function combine(names: string[], melodies: string[]) {
  const list = new Map<string, string>();
  for (const name of [...names, ...melodies])
    if (!list.has(title(name))) list.set(title(name), name);
  return [...list.values()].slice(0, 3);
}

// A second transcription can break a tie, but cannot introduce new guesses.
export function confirm(first: string[], second: string[]) {
  if (
    first.length < 2 ||
    !second.length ||
    second.some((s) => title(s) === title(first[0]))
  )
    return first;
  const i = first.findIndex((s) => title(s) === title(second[0]));
  return i > 0
    ? [first[i], ...first.slice(0, i), ...first.slice(i + 1)]
    : first;
}

// Different recordings can credit a cover artist or join compound words.
export function sameSong(a: string, b: string) {
  const key = title(a).replaceAll(" ", "");
  return !!key && key === title(b).replaceAll(" ", "");
}
