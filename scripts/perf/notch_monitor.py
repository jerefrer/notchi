#!/usr/bin/env python3
"""Measure Notchi's cost during everyday use, one minute at a time.

Where notch_bench.py pins one state in a lab setting, this records whatever
copy of Notchi is running while you work (the shipped one or a build under
test), so the two can be compared over hours of real sessions.

    python3 scripts/perf/notch_monitor.py run    --out ~/Downloads/notchi-metrics/metrics.jsonl
    python3 scripts/perf/notch_monitor.py report --out ~/Downloads/notchi-metrics/metrics.jsonl

Each minute it appends one JSON line: the time, which copy was running
("original", "perf", "other" or "none"), Notchi's CPU, WindowServer's CPU and
GPU share, and GPU utilization. "none" minutes give the floor of the machine
at that moment. A copy is labelled "perf" when its path contains PERF_MARKER.
Needs to run outside any sandbox (it reads other processes and the GPU driver).
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import notch_bench  # noqa: E402  (shares the counters with the lab benchmark)

PERF_MARKER = "/Notchi-perf/"
WINDOW_S = 60


def variant_of(path: str) -> str:
    if PERF_MARKER in path:
        return "perf"
    if path.startswith("/Applications/"):
        return "original"
    return "other"


def run(args: argparse.Namespace) -> None:
    out = Path(args.out).expanduser()
    while True:
        running = notch_bench.notchi_processes()
        pid, path = running[0] if running else (None, "")
        variant = variant_of(path) if pid else "none"
        try:
            record = notch_bench.measure(WINDOW_S, pid)
        except RuntimeError:
            continue  # Notchi quit or restarted during the minute
        record = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "variant": variant, **record}
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("a") as handle:
            handle.write(json.dumps(record) + "\n")


METRICS = (
    ("notchi_cpu_pct", "Notchi CPU %"),
    ("windowserver_cpu_pct", "WindowServer CPU %"),
    ("windowserver_gpu_pct", "WindowServer GPU %"),
    ("gpu_device_util_pct", "GPU utilization %"),
)


def report(args: argparse.Namespace) -> None:
    rows: dict[str, list[dict]] = defaultdict(list)
    for line in Path(args.out).expanduser().read_text().splitlines():
        if line.strip():
            record = json.loads(line)
            rows[record["variant"]].append(record)
    if not rows:
        print("No measurements yet.")
        return
    print(f"{'copy':<10} {'minutes':>7}  " + "  ".join(f"{label:>22}" for _, label in METRICS))
    for variant in ("original", "perf", "none", "other"):
        records = rows.get(variant)
        if not records:
            continue
        cells = []
        for key, _ in METRICS:
            values = [r[key] for r in records if r.get(key) is not None]
            cells.append(f"{statistics.median(values):>9.2f} (mean {statistics.mean(values):>6.2f})" if values else f"{'-':>22}")
        print(f"{variant:<10} {len(records):>7}  " + "  ".join(cells))
    print("\nMedian per minute, with the mean in brackets. 'none' = no Notchi running (the machine's floor).")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func in (("run", run), ("report", report)):
        p = sub.add_parser(name)
        p.add_argument("--out", default="~/Downloads/notchi-metrics/metrics.jsonl")
        p.set_defaults(func=func)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
