#!/usr/bin/env python3
"""TJ-RESTORE-002: paired analysis of repeated `measure.py` sessions.

Reads the session files that `research/tj-restore-001/measure.py` writes (the script itself is
unmodified; only `--hits` and `--output` are passed), and reports:

  * the per-arm median hit time, pooled over every session of that arm;
  * the paired difference `off - on` and the ratio `off / on` inside each ordering, so a sign
    that only holds in one ordering is visible;
  * the run-to-run noise: the same session name in two separate whole runs, and the two
    sessions of the same arm inside one run.

Usage: python3 research/tj-restore-002/analyze.py run1.json run2.json
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path


def median_ms(values):
    return statistics.median(values) / 1e6


def summarise(paths):
    runs = []
    for path in paths:
        payload = json.loads(Path(path).read_text())
        runs.append(payload)
    return runs


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    runs = summarise(sys.argv[1:])
    for index, run in enumerate(runs, start=1):
        print(f"== run {index}: {sys.argv[index]} ==")
        print(f"host {run['host']} kernel {run['kernel']} binary {run['binary_sha256'][:16]}")
        print(f"hits per session {run['hits_per_session']} order {run['order']}")
        by_name = {s["name"]: s for s in run["sessions"]}
        for name in run["order"]:
            summary = by_name[name]["summary"]
            print(
                f"  {name:6s} n={summary['runtime_ns']['n']:3d} "
                f"median={median_ms([summary['runtime_ns']['median']]):7.3f} ms "
                f"min={summary['runtime_ns']['min'] / 1e6:7.3f} max={summary['runtime_ns']['max'] / 1e6:7.3f} "
                f"cv={summary['runtime_ns']['cv']:.3f} "
                f"restore={median_ms([summary['cas_restore_ns']['median']]):7.3f} ms "
                f"elided={summary['elided_outputs']} "
                f"inodes={summary['inodes_preserved']}/{summary['runtime_ns']['n']}"
            )
        for arm in ("off", "on"):
            pooled = run["arms"][arm]["pooled"]
            print(
                f"  ARM {arm:3s} n={pooled['runtime_ns']['n']:3d} "
                f"median={median_ms([pooled['runtime_ns']['median']]):7.3f} ms "
                f"median restore={median_ms([pooled['cas_restore_ns']['median']]):7.3f} ms "
                f"cv={pooled['runtime_ns']['cv']:.3f}"
            )
        for pair in run["pairs"]:
            earlier, later = pair["runtime_median_ms"]
            ordered = pair["earlier"], pair["later"]
            left_name, right_name = ordered
            left = by_name[left_name]["summary"]["runtime_ns"]["median"]
            right = by_name[right_name]["summary"]["runtime_ns"]["median"]
            left_arm = run["sessions"][[s["name"] for s in run["sessions"]].index(left_name)]["elide"]
            off_ms = left / 1e6 if not left_arm else right / 1e6
            on_ms = right / 1e6 if not left_arm else left / 1e6
            print(
                f"  PAIR {left_name} -> {right_name}: {earlier:.3f} -> {later:.3f} ms "
                f"(off {off_ms:.3f}, on {on_ms:.3f}, off-on {off_ms - on_ms:+.3f} ms, "
                f"ratio off/on {off_ms / on_ms:.3f})"
            )
        print()

    if len(runs) > 1:
        print("== run-to-run noise (same session name, different whole run) ==")
        names = [s["name"] for s in runs[0]["sessions"]]
        for name in names:
            values = []
            for run in runs:
                summary = next(s for s in run["sessions"] if s["name"] == name)["summary"]
                values.append(summary["runtime_ns"]["median"] / 1e6)
            spread = max(values) - min(values)
            print(
                f"  {name:6s} medians {['%.3f' % v for v in values]} ms "
                f"range {spread:.3f} ms ({spread / min(values) * 100:.1f} %)"
            )
        print("== within-run, same-arm session spread ==")
        for run_index, run in enumerate(runs, start=1):
            for arm in ("off", "on"):
                medians = [m / 1e6 for m in run["arms"][arm]["session_medians"]["runtime_ns"]]
                print(
                    f"  run {run_index} arm {arm:3s} session medians "
                    f"{['%.3f' % m for m in medians]} ms range {max(medians) - min(medians):.3f} ms"
                )
        print("== pooled over both runs ==")
        for arm in ("off", "on"):
            pooled = [v / 1e6 for run in runs for v in run["arms"][arm]["session_medians"]["runtime_ns"]]
            print(
                f"  ARM {arm:3s} session medians {['%.3f' % v for v in pooled]} "
                f"median-of-medians {statistics.median(pooled):.3f} ms "
                f"range {max(pooled) - min(pooled):.3f} ms"
            )
        off = statistics.median(
            [v / 1e6 for run in runs for v in run["arms"]["off"]["session_medians"]["runtime_ns"]]
        )
        on = statistics.median(
            [v / 1e6 for run in runs for v in run["arms"]["on"]["session_medians"]["runtime_ns"]]
        )
        print(
            f"  off-on {off - on:+.3f} ms, ratio off/on {off / on:.3f}, "
            f"fall {(off - on) / off * 100:.1f} % of off"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
