import { useState, useRef, useEffect } from "react";
import { ArrowLeft, ArrowRight, CheckCircle2, SearchX } from "lucide-react";
import { nameOf, subtitle, type Session } from "./types";

export function Explorer({
  session: r,
  demo,
}: {
  session: Session;
  demo: boolean;
}) {
  const a = r.analysis;
  const [stage, setStage] = useState(0);
  const [pos, setPos] = useState(0.3);
  const [links, setLinks] = useState(100);
  const canvas = useRef<HTMLCanvasElement>(null);
  const steps = [
    "Waveform",
    "Fourier transform",
    "Spectrogram",
    "Peaks",
    "Fingerprints",
    "Matching",
    "Offset votes",
    "Result",
  ];
  const t = a.hop / a.sample_rate,
    hz = a.sample_rate / 512;
  const frame = Math.round(pos * (a.spectrum.length - 1));
  const col = a.spectrum[frame];
  const time = frame * t + a.frame_shift / a.sample_rate;
  const win = a.histogram.reduce((x, y) => (y[1] > x[1] ? y : x), [0, 0]);
  const offsetAt = (f: number) => f * t - a.frame_shift / a.sample_rate;
  const desc = [
    "The microphone or file supplies a signal. Each bar shows the peak amplitude in a short interval of the original mono clip.",
    "Earprint takes 512 samples at a time and applies a Hann window. This slice shows the strengths of individual frequencies after the Fourier transform.",
    "Stacking frequency slices every 20 ms shows how sound changes over time. Brighter pixels indicate stronger frequencies.",
    "The strongest frequencies in six bands become candidates. Earprint keeps peaks that stand out across nearby frames.",
    "Each line links two peaks. Their frequency bins and time gap form a key. The time of the first peak is stored separately.",
    "The index finds occurrences of each selected key. Highlighted pairs support the top offset for this pass. Frequent hashes with more than 512 postings are skipped.",
    "Each matching pair votes for a reference time minus a query time. A tall bar means many pairs line up at the same offset.",
    r.status === "match"
      ? "The winning recording passed the recognition checks. Vote support is measured against a 600-pair budget. It is not a probability."
      : "A leading candidate alone is insufficient. Without enough aligned evidence the recording stays unidentified.",
  ];
  const pairList = a.pairs.filter((p) => stage !== 5 || p[4]);
  const nearest = pairList.reduce<(typeof pairList)[number] | undefined>(
    (best, p) =>
      !best || Math.abs(p[0] - frame) < Math.abs(best[0] - frame) ? p : best,
    undefined,
  );
  const maxFrame = Math.max(1, a.spectrum.length - 1);
  const voteMin = Math.min(0, ...a.histogram.map((x) => x[0]), win[0] - 15);
  const voteMax = Math.max(1, ...a.histogram.map((x) => x[0]), win[0] + 15);
  const selectedVote = a.histogram.reduce(
    (best, b) =>
      Math.abs(b[0] - (voteMin + pos * (voteMax - voteMin))) <
      Math.abs(best[0] - (voteMin + pos * (voteMax - voteMin)))
        ? b
        : best,
    win,
  );
  useEffect(() => {
    const el = canvas.current;
    if (!el) return;
    const plot = () => {
      const d = Math.min(2, devicePixelRatio),
        w = el.clientWidth,
        h = el.clientHeight;
      if (!w || !h) return;
      el.width = w * d;
      el.height = h * d;
      const c = el.getContext("2d")!;
      c.scale(d, d);
      const mint = "#64f4d3",
        purple = "#b591ff";
      const grad = c.createLinearGradient(0, 0, w, 0);
      grad.addColorStop(0, mint);
      grad.addColorStop(1, purple);
      c.fillStyle = grad;
      c.lineWidth = 1;
      c.strokeStyle = "#273242";
      for (let i = 1; i < 6; i++) {
        c.beginPath();
        c.moveTo(0, (h * i) / 6);
        c.lineTo(w, (h * i) / 6);
        c.stroke();
      }
      const x = (n: number) => (n / maxFrame) * w,
        y = (f: number) => h - (f / 256) * h;
      let cursor = w * pos;
      if (stage === 0) {
        const amplitude = Math.max(0.001, ...a.waveform);
        a.waveform.forEach((v, i) => {
          const b = Math.max(1, (v / amplitude) * h * 0.92);
          c.fillRect(
            (w * i) / a.waveform.length,
            (h - b) / 2,
            Math.max(1, (w / a.waveform.length) * 0.72),
            b,
          );
        });
      } else if (stage === 1) {
        col.forEach((v, i) =>
          c.fillRect(
            (i * w) / 256,
            h - (v / 80) * h,
            (w / 256) * 0.8,
            (v / 80) * h,
          ),
        );
        cursor = -5;
      } else if (stage === 6) {
        const vx = (n: number) => (w * (n - voteMin)) / (voteMax - voteMin);
        for (const [n, v] of a.histogram) {
          c.fillStyle = n === win[0] ? mint : purple;
          const b = Math.max(2, (v / Math.max(win[1], 1)) * (h - 16));
          c.fillRect(vx(n) - 2, h - b, 4, b);
        }
        cursor = vx(selectedVote[0]);
      } else {
        if (stage <= 3) {
          const buf = document.createElement("canvas");
          buf.width = a.spectrum.length;
          buf.height = 256;
          const bc = buf.getContext("2d")!,
            image = bc.createImageData(buf.width, 256);
          const colors = [
            [9, 13, 23],
            [28, 27, 63],
            [76, 48, 145],
            [66, 116, 205],
            [76, 222, 204],
            [245, 255, 218],
          ];
          a.spectrum.forEach((bins, n) =>
            bins.forEach((v, k) => {
              const i = ((255 - k) * buf.width + n) * 4;
              const z = Math.min(4.999, 5 * Math.pow(v / 80, 1.7)),
                j = Math.floor(z);
              for (let ch = 0; ch < 3; ch++)
                image.data[i + ch] =
                  colors[j][ch] + (colors[j + 1][ch] - colors[j][ch]) * (z - j);
              image.data[i + 3] = 255;
            }),
          );
          bc.putImageData(image, 0, 0);
          c.globalAlpha = stage === 3 ? 0.56 : 1;
          c.drawImage(buf, 0, 0, w, h);
          c.globalAlpha = 1;
        }
        if (stage >= 3) {
          for (const [n, k] of a.peaks) {
            c.fillStyle = stage === 3 ? "#ecfffb" : purple;
            c.beginPath();
            c.arc(x(n), y(k), 1.65, 0, Math.PI * 2);
            c.fill();
          }
        }
        if (stage >= 4) {
          const line = (
            p: (typeof a.pairs)[number],
            color: string,
            weight: number,
          ) => {
            c.beginPath();
            c.lineWidth = weight;
            c.strokeStyle = color;
            c.moveTo(x(p[0]), y(p[1]));
            c.lineTo(x(p[2]), y(p[3]));
            c.stroke();
          };
          a.pairs.forEach((p, i) => {
            if ((i * 37) % 100 < links)
              line(
                p,
                stage === 4 ? "#b897ff87" : p[4] ? "#5efadcbd" : "#8594ab35",
                1,
              );
          });
          if (nearest) line(nearest, "#fff", 3);
        }
      }
      c.strokeStyle = "#efffffaa";
      c.lineWidth = 1;
      c.beginPath();
      c.moveTo(cursor, 0);
      c.lineTo(cursor, h);
      c.stroke();
    };
    const observer = new ResizeObserver(plot);
    observer.observe(el);
    plot();
    return () => observer.disconnect();
  }, [a, stage, pos, links]);
  return (
    <>
      <p className="source">
        {demo ? "Catalog demo" : "Latest clip"} · {nameOf(r)} ·{" "}
        {r.duration_seconds.toFixed(1)} s
      </p>
      <div className="explore">
        <div className="steps">
          {steps.map((s, i) => (
            <button
              key={s}
              aria-current={stage === i ? "step" : undefined}
              onClick={() => setStage(i)}
            >
              <span>{String(i + 1).padStart(2, "0")}</span>
              {s}
            </button>
          ))}
        </div>
        <article>
          <h2>{steps[stage]}</h2>
          <p>{desc[stage]}</p>
          {stage === 7 ? (
            <div className="final">
              {r.track ? <CheckCircle2 /> : <SearchX />}
              <h2>{nameOf(r)}</h2>
              <p>{subtitle(r)}</p>
              <b>
                {r.votes} aligned votes · {(r.confidence * 100).toFixed(1)}%
                support
              </b>
              <p>
                {r.track && "Offset " + r.offset_seconds?.toFixed(2) + "s · "}
                {r.match_ms.toFixed(1)} ms matching
              </p>
            </div>
          ) : (
            <>
              <div className="chart">
                <canvas
                  ref={canvas}
                  aria-label={steps[stage] + " plot"}
                  role="img"
                  onPointerMove={(e) => {
                    if (e.pointerType === "mouse" || e.buttons === 1) {
                      const b = e.currentTarget.getBoundingClientRect();
                      setPos(
                        Math.max(
                          0,
                          Math.min(1, (e.clientX - b.left) / b.width),
                        ),
                      );
                    }
                  }}
                />
                <div className="axis">
                  {stage === 1
                    ? "0 Hz"
                    : stage === 6
                      ? offsetAt(voteMin).toFixed(2) + " s"
                      : "0 s"}
                  <span>
                    {stage === 1
                      ? "4 kHz"
                      : stage === 6
                        ? offsetAt(voteMax).toFixed(2) + " s"
                        : stage === 0
                          ? r.duration_seconds.toFixed(2) + " s"
                          : (t * maxFrame).toFixed(2) + " s"}
                  </span>
                </div>
              </div>
              <input
                className="scrub"
                aria-label={stage === 6 ? "Inspect offset" : "Inspect time"}
                type="range"
                min="0"
                max="1"
                step=".001"
                value={pos}
                onChange={(e) => setPos(+e.target.value)}
              />
              <div className="readout">
                {stage === 0 && (
                  <>
                    Time {(pos * r.duration_seconds).toFixed(2)} s · Peak{" "}
                    {a.waveform[Math.round(pos * 319)].toFixed(3)} · 8 kHz
                  </>
                )}
                {stage === 1 && (
                  <>
                    Frame {frame} · Strongest bin{" "}
                    {Math.round(col.indexOf(Math.max(...col)) * hz)} Hz
                  </>
                )}
                {stage === 2 && (
                  <>
                    {time.toFixed(2)} s · 0–4 kHz vertically · −80 to 0 dB
                    relative
                  </>
                )}
                {stage === 3 && (
                  <>
                    {a.peaks.length} peaks ·{" "}
                    {a.peaks.filter((p) => p[0] === frame).length} at{" "}
                    {time.toFixed(2)} s
                  </>
                )}
                {(stage === 4 || stage === 5) && (
                  <>
                    {stage === 4
                      ? a.pairs.length +
                        " sampled / " +
                        a.total_pairs +
                        " generated"
                      : pairList.length +
                        " aligned / " +
                        a.pairs.length +
                        " sampled"}
                    {nearest && (
                      <div>
                        {Math.round(nearest[1] * hz)} →{" "}
                        {Math.round(nearest[3] * hz)} Hz ·{" "}
                        {(nearest[2] - nearest[0]) * 20} ms · Key{" "}
                        {(
                          (nearest[1] << 13) |
                          (nearest[3] << 5) |
                          (nearest[2] - nearest[0])
                        )
                          .toString(16)
                          .toUpperCase()}
                      </div>
                    )}
                  </>
                )}
                {stage === 6 &&
                  (a.histogram.length ? (
                    <>
                      Peak {win[1]} at {offsetAt(win[0]).toFixed(2)} s ·
                      Selected {selectedVote[1]} at{" "}
                      {offsetAt(selectedVote[0]).toFixed(2)} s
                    </>
                  ) : (
                    "No matching offsets"
                  ))}
              </div>
              {(stage === 4 || stage === 5) && (
                <label>
                  Line density{" "}
                  <input
                    type="range"
                    min="1"
                    max="100"
                    value={links}
                    onChange={(e) => setLinks(+e.target.value)}
                  />
                  {links}%
                </label>
              )}
              {stage > 0 && (
                <small>
                  Selected pass · {a.frame_shift / 8} ms origin ·{" "}
                  {a.playback_ratio.toFixed(2)}× rate · {a.pitch.toFixed(2)}×
                  pitch
                </small>
              )}
            </>
          )}
          <div className="stepNav">
            <button disabled={!stage} onClick={() => setStage(stage - 1)}>
              <ArrowLeft size={16} />
              Back
            </button>
            {stage < 7 ? (
              <button className="primary" onClick={() => setStage(stage + 1)}>
                Next step <ArrowRight size={16} />
              </button>
            ) : (
              <a className="primary" href="#identify">
                Identify audio
              </a>
            )}
          </div>
        </article>
      </div>
    </>
  );
}
