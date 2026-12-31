import { expect, test } from "@playwright/test";
import { buildSearch, words, sameSong } from "../../src/ranking";

test("sparse suggestions need a unique title and independent artists", () => {
  const vocab = [...Array(51).fill(""), "amber", "lantern", "harbor"];
  const names = Array<string>(900).fill("Other");
  const rows = new Uint16Array(names.length * 32);
  for (let i = 0; i < 12; i++) rows.set([51, 52, 53], i * 32);
  const query = words("amber lantern harbor");
  names.fill("Evening · Solo", 0, 12);
  expect(buildSearch(vocab, names, rows)(query)).toEqual([]);
  for (let i = 0; i < 6; i++) names[i] = "Evening · Singer " + i;
  const search = buildSearch(vocab, names, rows);
  expect(search(query)).toEqual(["Evening"]);
  expect(search(query, ["Other tune"])).toEqual([]);
  for (let i = 6; i < 12; i++) names[i] = "Sunrise · Singer " + i;
  expect(buildSearch(vocab, names, rows)(query)).toEqual([]);
});

test("singing fallback requires stronger evidence and compares song titles across covers", () => {
  const vocab = [...Array(51).fill(""), "amber", "lantern", "harbor", "silver"];
  const names = ["Starlight (Live) · First", ...Array(1000).fill("Other")];
  const matrix = new Uint16Array(names.length * 32);
  matrix.set([51, 52, 53, 54]);
  const find = buildSearch(vocab, names, matrix);
  const short = words("amber lantern harbor");
  expect(find(short)).toEqual([names[0]]);
  expect(find(short, [], true)).toEqual([]);
  expect(find([...short, "silver"], [], true)).toEqual([names[0]]);
  expect(sameSong(names[0], "Star Light · Second")).toBe(true);
  expect(sameSong(names[0], "Stars · First")).toBe(false);
  expect(sameSong("", "")).toBe(false);
});
