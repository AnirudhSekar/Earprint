import { useEffect, useRef } from "react";

export function Waves({
  meter,
  busy,
}: {
  meter: AnalyserNode | null;
  busy: boolean;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const el = ref.current!,
      ctx = el.getContext("2d")!;
    const motion = matchMedia("(prefers-reduced-motion: reduce)");
    let id = 0,
      last = -100,
      width = 0,
      height = 0;
    const bins = new Uint8Array(512);
    const resize = () => {
      const d = Math.min(devicePixelRatio, 2);
      width = el.clientWidth;
      height = el.clientHeight;
      el.width = width * d;
      el.height = height * d;
      ctx.setTransform(d, 0, 0, d, 0, 0);
    };
    const ro = new ResizeObserver(resize);
    ro.observe(el);
    resize();
    const paint = (now: number) => {
      id = requestAnimationFrame(paint);
      if (
        !width ||
        !height ||
        document.hidden ||
        now - last < (motion.matches && !meter ? 500 : 40)
      )
        return;
      last = now;
      const t = motion.matches ? 0 : now * 0.00038 * (busy ? 2 : 1);
      ctx.clearRect(0, 0, width, height);
      const mid = height * 0.5;
      const grad = ctx.createLinearGradient(0, 0, width, 0);
      [
        "#13767d",
        "#23eac9",
        "#50fcdc",
        "#56c8fc",
        "#7388fa",
        "#af8bfe",
        "#665ace",
      ].forEach((c, i) => grad.addColorStop(i / 6, c));
      ctx.strokeStyle = grad;
      ctx.globalCompositeOperation = "lighter";
      if (meter) {
        meter.getByteTimeDomainData(bins);
        ctx.globalAlpha = 0.96;
        ctx.lineWidth = 2.5;
        ctx.beginPath();
        for (let i = 0; i < bins.length; i++) {
          const x = (i * width) / (bins.length - 1);
          const y =
            mid +
            Math.max(-mid * 0.78, Math.min(mid * 0.78, (bins[i] - 128) * 3));
          ctx.lineTo(x, y);
        }
        ctx.stroke();
      } else {
        const scale = Math.min(height / 315, Math.max(0.58, width / 1250));
        for (let j = 0; j < 68; j++) {
          const v = j / 67,
            s = v - 0.5;
          ctx.beginPath();
          ctx.globalAlpha = 0.12 + 0.37 * Math.pow(Math.abs(2 * s), 3);
          ctx.lineWidth = 0.75;
          for (let x = 0; x <= width + 3; x += 3) {
            const u = x / width,
              a = u * 2 * Math.PI;
            const swell = 0.55 + 0.45 * Math.cos(a * 2.6 + 1.95);
            const curve =
              Math.sin(a * 2.45 - 0.8 + 0.28 * Math.sin(t) + s * 2.6) *
                (0.28 + swell * 0.8) +
              0.3 *
                Math.sin(a * 4.6 + 1.35 + s * 1.6 - 0.4 * Math.sin(t * 0.8));
            const ripple = Math.sin(a * 1.1 + t + s * 3.7) * 14;
            const y =
              mid +
              scale *
                (curve * (82 + 20 * Math.cos(a * 2.2 + t * 0.5)) +
                  ripple +
                  32 * s * Math.sin(a * 3.7 + 0.6 * t));
            ctx.lineTo(x, y);
          }
          ctx.stroke();
        }
      }
      ctx.fillStyle = grad;
      for (let i = 0; i < 285; i++) {
        const x = (Math.sin(i * 19.37) * 0.5 + 0.5) * width;
        const y =
          mid +
          Math.cos(i * 33.07) * height * 0.43 * Math.sin(i * 3.7) +
          Math.cos(i + t) * 6;
        ctx.globalAlpha = 0.12 + 0.34 * (0.5 + 0.5 * Math.sin(i + t));
        ctx.beginPath();
        ctx.arc(x, y, i % 7 === 0 ? 1.35 : 0.72, 0, 7);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
      ctx.globalCompositeOperation = "source-over";
    };
    id = requestAnimationFrame(paint);
    return () => {
      ro.disconnect();
      cancelAnimationFrame(id);
    };
  }, [meter, busy]);
  return <canvas aria-hidden="true" className="waves" ref={ref} />;
}
