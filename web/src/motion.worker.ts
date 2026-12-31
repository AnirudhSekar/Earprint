import { rank } from "./motion";
self.onmessage = ({
  data,
}: {
  data: { audio: Float32Array; rows: Int8Array[] | ArrayBuffer };
}) => {
  const { rows } = data;
  // Public contours share one transferred buffer. Private tracks vary in length.
  const contours =
    rows instanceof ArrayBuffer
      ? Array.from(
          { length: rows.byteLength / 150 },
          (_, i) => new Int8Array(rows, i * 150, 150),
        )
      : rows;
  self.postMessage(rank(data.audio, contours).slice(0, 3));
};
