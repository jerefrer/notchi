#!/usr/bin/env python3
"""Measures what notchi's notch animation costs the system.

Each measurement window records, for the benchmark notchi process and WindowServer:
  - CPU time delta (from `ps -o time`), reported as % of one core;
  - GPU time delta, summed over each pid's AGXDeviceUserClient `accumulatedGPUTime`
    counters (ns), diffing only clients present in both snapshots so a client created
    mid-window cannot inflate the result; reported as % of wall time;
and, sampled once per second, IOAccelerator Device/Tiler/Renderer Utilization %.

Subcommands:
  run       launch a benchmark build in each state and measure it (needs LaunchServices,
            so run it outside any sandbox)
  baseline  measure with no notchi running (the floor)
  report    print a table of means from a results file

The build must come from scripts/perf/build-bench.sh (Release + NOTCHI_BENCH); it is
launched with `open -n <app> --args -NotchiBenchState <state>` so it is its own
responsible process and its GPU time is not charged to the launching terminal.
Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

WINDOW_SERVER_PATH = "/System/Library/PrivateFrameworks/SkyLight.framework/Resources/WindowServer"
EXECUTABLE_SUFFIX = "notchi.app/Contents/MacOS/notchi"
UTILIZATION_KEYS = ("Device Utilization %", "Tiler Utilization %", "Renderer Utilization %")


# --- process discovery -------------------------------------------------------------------

def list_processes() -> list[tuple[int, str]]:
    out = subprocess.run(["ps", "-axo", "pid=,comm="], capture_output=True, text=True, check=True).stdout
    processes = []
    for line in out.splitlines():
        pid, _, command = line.strip().partition(" ")
        if pid.isdigit():
            processes.append((int(pid), command.strip()))
    return processes


def window_server_pid() -> int:
    for pid, command in list_processes():
        if command == WINDOW_SERVER_PATH:
            return pid
    raise SystemExit("WindowServer not found")


def notchi_processes() -> list[tuple[int, str]]:
    return [(pid, cmd) for pid, cmd in list_processes() if cmd.lower().endswith(EXECUTABLE_SUFFIX.lower())]


def foreign_notchi_processes(bench_root: str) -> list[tuple[int, str]]:
    """Any notchi (or other notch app) not launched from the benchmark folder."""
    others = []
    for pid, cmd in list_processes():
        lowered = cmd.lower()
        is_notch_app = lowered.endswith(EXECUTABLE_SUFFIX.lower()) or "boringnotch" in lowered
        if is_notch_app and not cmd.startswith(bench_root):
            others.append((pid, cmd))
    return others


# --- counters -----------------------------------------------------------------------------

def parse_cpu_time(text: str) -> float:
    """`ps -o time` prints [[D-]HH:]MM:SS.cc."""
    days = 0
    if "-" in text:
        day_text, text = text.split("-", 1)
        days = int(day_text)
    parts = [float(p) for p in text.split(":")]
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + part
    return days * 86400 + seconds


def cpu_seconds(pid: int) -> float | None:
    result = subprocess.run(["ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True)
    text = result.stdout.strip()
    return parse_cpu_time(text) if text else None


CLIENT_HEADER = re.compile(r"\+-o AGXDeviceUserClient\s+<class AGXDeviceUserClient, id (0x[0-9a-f]+)")
CLIENT_CREATOR = re.compile(r'"IOUserClientCreator" = "pid (\d+),')
GPU_TIME = re.compile(r'"accumulatedGPUTime"=(\d+)')


def gpu_clients() -> dict[str, tuple[int, int]]:
    """registry id -> (pid, summed accumulatedGPUTime in ns)."""
    out = subprocess.run(
        ["ioreg", "-l", "-w0", "-r", "-c", "AGXDeviceUserClient"], capture_output=True, text=True, check=True
    ).stdout
    clients: dict[str, tuple[int, int]] = {}
    current_id = None
    current_pid = None
    current_time = 0

    def flush():
        if current_id is not None and current_pid is not None:
            clients[current_id] = (current_pid, current_time)

    for line in out.splitlines():
        header = CLIENT_HEADER.search(line)
        if header:
            flush()
            current_id, current_pid, current_time = header.group(1), None, 0
            continue
        creator = CLIENT_CREATOR.search(line)
        if creator:
            current_pid = int(creator.group(1))
        if '"AppUsage"' in line:
            current_time += sum(int(v) for v in GPU_TIME.findall(line))
    flush()
    return clients


def gpu_delta_by_pid(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> dict[int, int]:
    deltas: dict[int, int] = defaultdict(int)
    for client_id, (pid, end) in after.items():
        if client_id in before:
            deltas[pid] += max(0, end - before[client_id][1])
    return deltas


UTILIZATION_PATTERN = re.compile(r'"((?:Device|Tiler|Renderer) Utilization %)"=(\d+)')


def gpu_utilization() -> dict[str, int]:
    out = subprocess.run(
        ["ioreg", "-r", "-d", "1", "-w0", "-c", "IOAccelerator"], capture_output=True, text=True, check=True
    ).stdout
    return {key: int(value) for key, value in UTILIZATION_PATTERN.findall(out)}


# --- measurement --------------------------------------------------------------------------

def measure(duration: float, notchi_pid: int | None) -> dict:
    ws_pid = window_server_pid()
    pids = {"windowserver": ws_pid}
    if notchi_pid is not None:
        pids["notchi"] = notchi_pid

    cpu_before = {name: cpu_seconds(pid) for name, pid in pids.items()}
    gpu_before = gpu_clients()
    start = time.monotonic()

    samples: dict[str, list[int]] = defaultdict(list)
    next_tick = start + 1
    while True:
        now = time.monotonic()
        if now >= start + duration:
            break
        time.sleep(max(0.0, min(next_tick, start + duration) - now))
        if time.monotonic() >= start + duration:
            break
        for key, value in gpu_utilization().items():
            samples[key].append(value)
        next_tick += 1

    gpu_after = gpu_clients()
    cpu_after = {name: cpu_seconds(pid) for name, pid in pids.items()}
    elapsed = time.monotonic() - start

    gpu_deltas = gpu_delta_by_pid(gpu_before, gpu_after)
    result = {"elapsed_s": round(elapsed, 2)}
    for name, pid in pids.items():
        before, after = cpu_before[name], cpu_after[name]
        if before is None or after is None:
            raise RuntimeError(f"{name} (pid {pid}) exited during the measurement")
        result[f"{name}_cpu_pct"] = round(100 * (after - before) / elapsed, 2)
        result[f"{name}_gpu_pct"] = round(100 * gpu_deltas.get(pid, 0) / 1e9 / elapsed, 3)
    for key in UTILIZATION_KEYS:
        values = samples.get(key, [])
        short = key.split()[0].lower()
        result[f"gpu_{short}_util_pct"] = round(statistics.mean(values), 2) if values else None
    return result


def append_result(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        handle.write(json.dumps(record) + "\n")
    print(json.dumps(record), flush=True)


# --- app lifecycle ------------------------------------------------------------------------

def wait_for_notchi(app: Path, timeout: float = 15) -> int:
    executable = str(app / "Contents/MacOS/notchi")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for pid, cmd in notchi_processes():
            if cmd == executable:
                return pid
        time.sleep(0.25)
    raise RuntimeError(f"{executable} did not start")


def quit_notchi(pid: int, timeout: float = 10) -> None:
    try:
        os.kill(pid, 15)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cpu_seconds(pid) is None:
            return
        time.sleep(0.25)
    os.kill(pid, 9)


def ensure_clean(bench_root: str) -> None:
    foreign = foreign_notchi_processes(bench_root)
    if foreign:
        listing = "\n".join(f"  pid {pid}: {cmd}" for pid, cmd in foreign)
        raise SystemExit(f"Quit these notch apps before benchmarking (not touched by this script):\n{listing}")
    for pid, _ in notchi_processes():
        quit_notchi(pid)


def run(args: argparse.Namespace) -> None:
    app = Path(args.app).resolve()
    bench_root = str(Path(args.bench_root).resolve())
    out = Path(args.out)
    for rep in range(1, args.reps + 1):
        for state in args.states.split(","):
            ensure_clean(bench_root)
            time.sleep(args.cooldown)
            subprocess.run(["open", "-n", "-g", str(app), "--args", "-NotchiBenchState", state], check=True)
            pid = wait_for_notchi(app)
            try:
                time.sleep(args.warmup)  # launch glow and wave play once, then the state settles
                record = measure(args.duration, pid)
            finally:
                quit_notchi(pid)
            record.update(variant=args.variant, state=state, rep=rep, time=time.strftime("%H:%M:%S"))
            append_result(out, record)


def baseline(args: argparse.Namespace) -> None:
    bench_root = str(Path(args.bench_root).resolve())
    for rep in range(1, args.reps + 1):
        ensure_clean(bench_root)
        time.sleep(args.cooldown)
        record = measure(args.duration, None)
        record.update(variant="no-notchi", state="-", rep=rep, time=time.strftime("%H:%M:%S"))
        append_result(Path(args.out), record)


# --- reporting ----------------------------------------------------------------------------

COLUMNS = [
    ("windowserver_gpu_pct", "WS GPU %"),
    ("windowserver_cpu_pct", "WS CPU %"),
    ("notchi_cpu_pct", "Notchi CPU %"),
    ("notchi_gpu_pct", "Notchi GPU %"),
    ("gpu_device_util_pct", "GPU dev util %"),
    ("gpu_tiler_util_pct", "GPU tiler util %"),
]


def report(args: argparse.Namespace) -> None:
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    order: list[tuple[str, str]] = []
    for line in Path(args.results).read_text().splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        key = (record["variant"], record["state"])
        if key not in groups:
            order.append(key)
        groups[key].append(record)

    header = ["variant", "state", "n"] + [title for _, title in COLUMNS]
    rows = [header, ["---"] * len(header)]
    for key in order:
        records = groups[key]
        row = [key[0], key[1], str(len(records))]
        for field, _ in COLUMNS:
            values = [r[field] for r in records if r.get(field) is not None]
            if not values:
                row.append("-")
            elif len(values) == 1:
                row.append(f"{values[0]:.2f}")
            else:
                row.append(f"{statistics.mean(values):.2f} ±{(max(values) - min(values)) / 2:.2f}")
        rows.append(row)
    for row in rows:
        print("| " + " | ".join(row) + " |")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--out", required=True, help="results file (JSON lines, appended)")
        p.add_argument("--bench-root", required=True, help="folder holding the benchmark builds")
        p.add_argument("--reps", type=int, default=2)
        p.add_argument("--duration", type=float, default=60)
        p.add_argument("--cooldown", type=float, default=5)

    run_parser = sub.add_parser("run")
    common(run_parser)
    run_parser.add_argument("--app", required=True)
    run_parser.add_argument("--variant", required=True)
    run_parser.add_argument("--states", default="working,idle,sleeping")
    run_parser.add_argument("--warmup", type=float, default=12)
    run_parser.set_defaults(func=run)

    baseline_parser = sub.add_parser("baseline")
    common(baseline_parser)
    baseline_parser.set_defaults(func=baseline)

    report_parser = sub.add_parser("report")
    report_parser.add_argument("results")
    report_parser.set_defaults(func=report)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    sys.exit(main())
