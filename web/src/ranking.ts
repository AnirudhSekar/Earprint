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
  for (const term of matrix) frequencies[term]++;
  const ids = new Map(vocab.map((word, i) => [word, i]));
  const sounds = vocab.map(sound);
  const titles: string[] = [];
  const weights = new Uint8Array(vocab.length);
  const idf = Float32Array.from(frequencies, (n) =>
    Math.log(names.length / (1 + n)),
  );
  return (query: string[], melodies: string[] = []) => {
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
    for (let i = 0; i < names.length; i++) {
      let exact = 0,
        score = 0,
        near = 0;
      for (let j = i * 32; j < (i + 1) * 32 && matrix[j]; j++) {
        const id = matrix[j];
        if (weights[id] === 2) {
          exact++;
          score += idf[id];
        } else if (weights[id]) near = Math.max(near, idf[id] * 0.55);
      }
      if (exact < 2) continue;
      const key = (titles[i] ??= title(names[i]));
      const sung =
        key.length >= 10 &&
        key.length < phrase.length &&
        key.includes(" ") &&
        phrase.includes(" " + key + " ");
      const tune = tunes.has(key);
      score += near + (sung ? 5 : 0) + (tune ? 6 : 0);
      if (!sung && exact < 3 && !near && !tune) continue;
      if (score < (sung || tune ? 12 : 14)) continue;
      const name = names[i];
      const prev = hits.get(key);
      if (!prev || score > prev.score)
        hits.set(key, { name, score, versions: 1 });
      else if (score === prev.score) {
        prev.versions++;
        if (name.length < prev.name.length) prev.name = name;
      }
    }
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
