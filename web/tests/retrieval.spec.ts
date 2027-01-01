import { enhance } from "../src/vocal";
import { buildSearch, combine, confirm, words } from "../src/ranking";
import { test, expect } from "@playwright/test";
import { Voting } from "../src/voting";
import { warp, vocalMotion, rank } from "../src/motion";

test("two-stage voting preserves ties, negative offsets, runner-up and reusable buffers", () => {
  const v = new Voting(100);
  for (let i = 0; i < 5000; i++) v.add(89, (i % 4000) - 2000);
  for (const id of [20, 6, 45])
    for (const t of [-8, 3, -8, 3, -8, 3]) v.add(id, t);
  const first = v.finish();
  expect(first).toEqual({
    id: 6,
    best: -8,
    count: 3,
    rival: 3,
    tied: new Set([20, 45]),
  });
  expect(v.finish()).toEqual({
    id: 0,
    best: -2048,
    count: 0,
    rival: 0,
    tied: new Set(),
  });
  for (const id of [7, 2, 4, 19, 2, 7, 2, 19]) v.add(id, 5);
  expect(v.finish()).toEqual({
    id: 2,
    best: 5,
    count: 3,
    rival: 2,
    tied: new Set(),
  });
});
test("dynamic time warping handles a local timing slip and rejects unrelated motion", () => {
  const q = Int8Array.from([127, 3, -4, 2, 0, 5, -1, -6, 7, 3, -2, 0]);
  const delayed = Int8Array.from([127, 3, 0, -4, 2, 0, 5, -1, -6, 7, 3, -2]);
  expect(warp(q, q, 0)).toBe(1);
  expect(warp(q, delayed, 0)).toBeGreaterThan(0.86);
  expect(warp(q, new Int8Array(12).fill(11), 0)).toBeLessThan(0.4);
});
test("unvoiced input contributes no pitch evidence", () => {
  const x = new Float32Array(48000);
  expect(vocalMotion(x).every((v) => v === 127)).toBe(true);
  expect(rank(x, [new Int8Array(150)])).toEqual([]);
});

test("two exact terms need support from a sound-alike or melody", () => {
  const vocab = [...Array(51).fill(""), "amber", "lantern", "harbor"];
  const names = ["Winter Rain · Example", ...Array(1000).fill("Other")];
  const matrix = new Uint16Array(names.length * 32);
  matrix.set([51, 52, 53]);
  const find = buildSearch(vocab, names, matrix);
  expect(find(words("amber lantern alone"))).toEqual([]);
  expect(find(words("amber lantern harbur"))).toEqual([names[0]]);
  expect(find(words("amber lantern alone"), ["Winter Rain · Cover"])).toEqual([
    names[0],
  ]);
  expect(find(words("amber harbur harbur"))).toEqual([]);
  expect(find(words("winter rain amber lantern"))).toEqual([names[0]]);
  expect(combine([names[0]], ["Winter Rain · Cover", "Bravo"])).toEqual([
    names[0],
    "Bravo",
  ]);
});

test("lyric postings span 16-bit row boundaries and reset per query", () => {
  const vocab = [...Array(51).fill(""), "amber", "lantern", "harbor", "silver"];
  const names = Array(65537).fill("Other");
  names[65535] = "First";
  names[65536] = "Second";
  const matrix = new Uint16Array(names.length * 32);
  matrix.set([51, 52, 53], 65535 * 32);
  matrix.set([51, 52, 54], 65536 * 32);
  const find = buildSearch(vocab, names, matrix);
  expect(find(words("amber lantern harbor"))).toEqual(["First"]);
  expect(find(words("amber lantern silver"))).toEqual(["Second"]);
  expect(find(words("amber lantern"))).toEqual([]);
});

test("filtered votes can promote an existing title without replacing candidates", () => {
  const first = ["A · Original", "B · Original", "C · Original"];
  expect(confirm(first, ["C (Live) · Cover"])).toEqual([
    first[2],
    first[0],
    first[1],
  ]);
  for (const second of [[], ["Unrelated"], ["B", "A"]])
    expect(confirm(first, second)).toEqual(first);
  expect(confirm([], ["C"])).toEqual([]);
});

test("backing suppression preserves silence, timing and the unfiltered signal", () => {
  const input = new Float32Array(16385);
  expect(enhance(input).every((x) => x === 0)).toBe(true);
  for (const i of [0, 1234, 16384]) input[i] = 1;
  const copy = input.slice();
  const output = enhance(input);
  expect(output.length).toBe(input.length);
  expect(output.every(Number.isFinite)).toBe(true);
  expect(input.every((x, i) => x === copy[i])).toBe(true);
  for (const i of [0, 1234, 16384]) expect(output[i]).toBeGreaterThan(0.8);
});
