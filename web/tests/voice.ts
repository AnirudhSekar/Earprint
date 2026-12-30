import { readFileSync } from "node:fs";
import { rank } from "../src/motion";
const data = readFileSync(process.argv[2]);
const rows = Array.from(
  { length: data.length / 150 },
  (_, i) => new Int8Array(data.buffer, data.byteOffset + i * 150, 150),
);
const plan: [string, number, number[]][] = JSON.parse(process.argv[3]);
const audio = readFileSync(0);
for (const [j, [kind, source, targets]] of plan.entries()) {
  const x = new Float32Array(
    audio.buffer,
    audio.byteOffset + j * 320000,
    80000,
  );
  const t = performance.now();
  const list = rank(x, rows).filter((r) => kind !== "vocal" || r.id !== source);
  const top = list.slice(0, 3);
  console.log(
    JSON.stringify({
      kind,
      source,
      targets,
      top,
      hit: top.some((r) => targets.includes(r.id)),
      ms: Math.round(performance.now() - t),
    }),
  );
}
