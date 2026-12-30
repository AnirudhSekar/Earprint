import { rank } from "./motion";
self.onmessage = ({
  data,
}: {
  data: { audio: Float32Array; rows: Int8Array[] };
}) => {
  self.postMessage(rank(data.audio, data.rows).slice(0, 3));
};
