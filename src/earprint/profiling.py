from __future__ import annotations

import time

import psutil

PROCESS = psutil.Process()


def profile(start: float, cpu: float) -> dict[str, float]:
    return dict(
        seconds=time.perf_counter() - start,
        cpu_seconds=time.process_time() - cpu,
        rss_mb=PROCESS.memory_info().rss / 1e6,
    )
