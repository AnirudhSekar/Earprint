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
      const step = width < 650 ? 4 : 5;
      const span = Math.floor((width * 0.5) / step);
      if (meter) meter.getByteTimeDomainData(bins);
      const pulse = (x: number, center: number, sigma: number) =>
        Math.exp(-Math.pow((x - center) / sigma, 2));
      for (let i = -span; i <= span; i++) {
        const x = width / 2 + i * step;
        const u = i / span,
          d = Math.abs(u);
        const phase = u * 32 + Math.sin(t * 1.7 + u * 5) * 0.48;
        const jitter =
          Math.sin(i * 381.412 + Math.cos(i * 73) * 74) * 0.5 + 0.5;
        const signal =
          0.16 +
          0.37 * jitter +
          0.24 * Math.pow(Math.sin(phase * 2.17 + t * 0.52), 2) +
          0.23 * Math.pow(Math.cos(phase * 0.84 - t), 2);
        const envelope =
          0.09 +
          0.7 * pulse(d, 0.3, 0.14) +
          0.99 * pulse(d, 0.51 + 0.025 * Math.sin(t), 0.074) +
          0.52 * pulse(d, 0.69, 0.068) +
          0.3 * pulse(d, 0.8, 0.036);
        let amplitude = envelope * signal;
        if (meter) {
          const at = Math.floor(((u + 1) / 2) * (bins.length - 1));
          let peak = 0;
          for (let j = at; j < Math.min(at + 4, bins.length); j++)
            peak = Math.max(peak, Math.abs(bins[j] - 128));
          amplitude = Math.min(1, 0.03 + peak / 38);
        }
        const h = Math.max(1, amplitude * mid * 0.77);
        ctx.fillStyle = meter || busy ? "#ff7443" : "#f08258";
        ctx.globalAlpha = (0.34 + 0.56 * signal) * Math.min(1, (1 - d) * 6);
        ctx.fillRect(x - 1, mid - h, 2, h * 2);
      }
      ctx.globalAlpha = 1;
    };
    id = requestAnimationFrame(paint);
    return () => {
      ro.disconnect();
      cancelAnimationFrame(id);
    };
  }, [meter, busy]);
  return <canvas aria-hidden="true" className="waves" ref={ref} />;
}
