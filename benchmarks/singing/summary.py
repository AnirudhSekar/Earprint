"""Summarize the local Chrome run without publishing audio or transcripts."""

import json
import statistics
import sys

rows = [json.loads(line) for line in sys.stdin]
if not rows:
    raise SystemExit("No results")
controls = [r["control"] for r in rows if r["control"] is not None]
if controls:
    print(f"Exact recording controls {sum(controls)}/{len(controls)}")
for name, group in [("all", rows), ("singing", [r for r in rows if r["singing"]])]:
    if not group:
        continue
    print(
        name,
        len(group),
        "top1",
        sum(r["hit"] == 1 for r in group),
        "top3",
        sum(1 <= r["hit"] <= 3 for r in group),
        "wrong",
        sum(r["suggested"] and not r["hit"] for r in group),
        "empty",
        sum(not r["suggested"] for r in group),
    )
    if "retryMs" in group[0]:
        retries = [r["retryMs"] for r in group if r["retryMs"]]
        print(
            "filtered retries",
            len(retries),
            "median ms",
            statistics.median(retries) if retries else 0,
        )
    for key in ("acousticMs", "melodyMs", "speechMs", "searchMs", "singingMs"):
        times = [r[key] for r in group if r.get(key)]
        if times:
            print(key, "median", statistics.median(times))
