#!/usr/bin/env python3
"""Phase 13 economic crossover: does precise discovery pay as computational intensity grows?

Arms (unchanged from Phase 12, so the numbers are comparable):

  A0_native          direct execution
  A1_oracle          declared-input cache with an oracle-complete contract (privileged bound)
  A2_conservative    declared-input cache declaring every workspace file and the directory listing
  A4_tracejit_cli    TraceJIT conditional CLI, same output-delivery obligation as A1/A2

The workload is the Phase 12 mechanism fixture, whose dependency set is fixed by argv while the
workspace grows around it, and whose intensity loop is a pure multiplicative chain the independent
oracle closes as a modular power. Calibration measures the native cost of each configuration
rather than assuming it.

The configuration lists below are frozen in this file. Confirmation is selected from them before
any confirmation result exists, and the model is fitted on pilot data only.

Usage:
  phase13_economics.py calibrate --out DIR --fixture P
  phase13_economics.py run --stage pilot|confirmation --out DIR --fixture P --tracejit P \
      --baseline P --work-map FILE [--only name,name]
  phase13_economics.py analyze --out DIR
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "generations12" / "scripts"))
import phase12_campaign as campaign  # noqa: E402

INTENSITIES_MS = (2, 10, 50, 200)

MIXED = ["unused", "unused", "dependency", "branch"]
SPARSE = ["unused"]
DENSE = ["dependency", "branch", "clustered"]

# Frozen before the pilot ran.
PILOT = [
    ("p-S100-D5-2-sparse", 100, 5, 2, 0.5, SPARSE),
    ("p-S100-D5-10-mixed", 100, 5, 10, 0.25, MIXED),
    ("p-S100-D5-50-mixed", 100, 5, 50, 0.25, MIXED),
    ("p-S100-D5-200-mixed", 100, 5, 200, 0.25, MIXED),
    ("p-S2000-D20-2-mixed", 2000, 20, 2, 0.25, MIXED),
    ("p-S2000-D20-10-mixed", 2000, 20, 10, 0.25, MIXED),
    ("p-S2000-D20-50-mixed", 2000, 20, 50, 0.25, MIXED),
    ("p-S2000-D20-200-mixed", 2000, 20, 200, 0.25, MIXED),
    ("p-S100-D20-50-dense", 100, 20, 50, 0.5, DENSE),
    ("p-S2000-D5-50-mixed", 2000, 5, 50, 0.25, MIXED),
]

# Frozen before the pilot ran: at most eight configurations, two predicted to lose (a 2 ms workload
# with a dense mutation history, and a large workspace with few consumed files), the rest straddling
# the predicted crossover.
CONFIRMATION = [
    ("c-S100-D5-10-mixed", 100, 5, 10, 0.25, MIXED),
    ("c-S100-D5-50-mixed", 100, 5, 50, 0.25, MIXED),
    ("c-S100-D5-200-mixed", 100, 5, 200, 0.25, MIXED),
    ("c-S2000-D20-10-dense", 2000, 20, 10, 0.5, DENSE),
    ("c-S2000-D20-50-mixed", 2000, 20, 50, 0.25, MIXED),
    ("c-S2000-D20-200-mixed", 2000, 20, 200, 0.25, MIXED),
    ("c-S2000-D5-200-mixed", 2000, 5, 200, 0.25, MIXED),
    ("c-S100-D20-2-mixed", 100, 20, 2, 0.25, MIXED),
]

ARMS = ["A0_native", "A1_oracle", "A2_conservative", "A4_tracejit_cli"]
INVOCATIONS = 20


def configurations(stage: str, work_map: dict) -> list[campaign.Config]:
    source = PILOT if stage == "pilot" else CONFIRMATION
    seeds = 3 if stage == "pilot" else 5
    return [
        campaign.Config(name, files, deps, work_map[str(ms)], INVOCATIONS, rate, families, seeds)
        for name, files, deps, ms, rate, families in source
    ]


def calibrate(fixture: Path, out: Path) -> None:
    root = Path("/tmp/p13-calibrate")
    if root.exists():
        shutil.rmtree(root)
    config = campaign.Config("calibrate", 100, 5, 2_000_000, 1, 0.0, [], 1)
    campaign.build_workspace(root / "ws", config, random.Random("calibrate"))
    artifact = root / "out.txt"
    arguments = campaign.measurement_arguments(root / "ws", config, artifact)
    slope = None
    for work in (2_000_000, 20_000_000):
        config.work = work
        arguments = campaign.measurement_arguments(root / "ws", config, artifact)
        samples = []
        for _ in range(3):
            started = time.perf_counter_ns()
            subprocess.run([str(fixture), *arguments], cwd=root / "ws", capture_output=True)
            samples.append((time.perf_counter_ns() - started) / 1e6)
        basis = statistics.fmean(samples)
        if slope is None:
            slope = basis / work
        else:
            slope = (basis - offset) / (work - 2_000_000)
        offset = basis
        print(f"work={work} native={basis:.2f} ms")
    # Two points: ns per work unit, then the intercept-free estimate used for the targets.
    work_map = {}
    for target in INTENSITIES_MS:
        # slope is milliseconds per work unit, so the work for a target in milliseconds is
        # target / slope. Getting this wrong by a factor of 1e6 turns every arm into a
        # minutes-long run, which is how the first calibration was caught.
        work_map[str(target)] = int(target / max(slope, 1e-12))
    work_map["slope_ms_per_work"] = slope
    out.mkdir(parents=True, exist_ok=True)
    (out / "work-map.json").write_text(json.dumps(work_map, indent=1))
    print(json.dumps({key: work_map[key] for key in work_map}, indent=1))


def run_stage(
    stage: str,
    out: Path,
    fixture: Path,
    tracejit: Path,
    baseline: Path,
    work_map: dict,
    only: set[str] | None,
) -> None:
    root_base = Path("/tmp/p13-eco") / stage
    for config in configurations(stage, work_map):
        if only and config.name not in only:
            continue
        rows = []
        started = time.perf_counter()
        for seed in range(config.seeds):
            for arm in ARMS:
                root = root_base / f"{config.name}-{arm}-{seed}"
                if root.exists():
                    shutil.rmtree(root)
                root.mkdir(parents=True)
                campaign.build_workspace(root / "ws", config, random.Random(f"{config.name}:{seed}"))
                session = campaign.run_session(
                    arm=arm,
                    config=config,
                    seed=seed,
                    root=root,
                    fixture=fixture,
                    tracejit=tracejit,
                    baseline=baseline,
                )
                rows.extend(
                    {
                        "config": config.name,
                        "files": config.files,
                        "deps": config.deps,
                        "target_ms": int(config.name.split("-")[3]) if stage == "pilot" else next(
                            ms for name, _, _, ms, _, _ in CONFIRMATION if name == config.name
                        ),
                        "work": config.work,
                        "rate": config.mutation_rate,
                        "families": config.families,
                        "seeds": config.seeds,
                        "arm": item.arm,
                        "seed": item.seed,
                        "index": item.index,
                        "family": item.family,
                        "decision": item.decision,
                        "elapsed_ns": item.elapsed_ns,
                        "engine_ns": item.engine_ns,
                        "correct": item.correct,
                        "artifact_correct": item.artifact_correct,
                        "unnecessary": item.unnecessary,
                    }
                    for item in session.invocations
                )
                shutil.rmtree(root, ignore_errors=True)
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{stage}--{config.name}.json"
        path.write_text(json.dumps(rows))
        elapsed = time.perf_counter() - started
        print(f"{config.name}: {len(rows)} invocations in {elapsed:.1f}s -> {path}", flush=True)


def fit_linear(points: list[tuple[float, float]]) -> tuple[float, float]:
    if len(points) < 2:
        return (points[0][1] if points else 0.0), 0.0
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    mean_x = statistics.fmean(xs)
    mean_y = statistics.fmean(ys)
    denominator = sum((x - mean_x) ** 2 for x in xs)
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denominator if denominator else 0.0
    return mean_y - slope * mean_x, slope


def analyze(out: Path) -> None:
    def rows_for(stage: str) -> list[dict]:
        rows = []
        for path in sorted(out.glob(f"{stage}--*.json")):
            rows.extend(json.loads(path.read_text()))
        return rows

    def summary(rows: list[dict]) -> dict:
        grouped: dict[tuple[str, str], dict] = {}
        for row in rows:
            key = (row["config"], row["arm"])
            grouped.setdefault(key, {"rows": [], "meta": row})
            grouped[key]["rows"].append(row)
        table = {}
        for (config, arm), group in grouped.items():
            items = group["rows"]
            hits = [item for item in items if item["decision"] in ("Hit", "Reused")]
            misses = [item for item in items if item["decision"] in ("Miss", "Executed", "Deoptimized")]
            meta = group["meta"]
            table.setdefault(config, {})[arm] = {
                "config": config,
                "files": meta["files"],
                "deps": meta["deps"],
                "target_ms": meta["target_ms"],
                "rate": meta["rate"],
                "families": meta["families"],
                "n": len(items),
                "p": len(hits) / len(items) if items else 0.0,
                "N_ms": statistics.fmean(item["elapsed_ns"] for item in items if item["arm"] == "A0_native") / 1e6
                if arm == "A0_native"
                else None,
                "H_ms": statistics.fmean(item["elapsed_ns"] for item in hits) / 1e6 if hits else 0.0,
                "M_ms": (
                    statistics.fmean(item["elapsed_ns"] for item in misses) / 1e6
                    - statistics.fmean(
                        item["elapsed_ns"]
                        for item in rows
                        if item["config"] == config and item["arm"] == "A0_native"
                    )
                    / 1e6
                )
                if misses
                else 0.0,
                "mean_ms": statistics.fmean(item["elapsed_ns"] for item in items) / 1e6,
                "incorrect": sum(1 for item in items if not item["correct"]),
                "unnecessary_ms": sum(
                    item["elapsed_ns"] for item in misses if item["unnecessary"]
                ) / 1e6,
                "cumulative_ms": sum(item["elapsed_ns"] for item in items) / 1e6,
            }
        return table

    pilot = summary(rows_for("pilot"))
    confirmation = summary(rows_for("confirmation"))
    arms = ("A1_oracle", "A2_conservative", "A4_tracejit_cli")

    # Fit on pilot only: H and M are affine in the measured native cost, p is the pilot mean for the
    # same mutation process (rate and family list).
    fits = {}
    for arm in arms:
        points_h = []
        points_m = []
        for config, by_arm in pilot.items():
            row = by_arm.get(arm)
            native = by_arm.get("A0_native")
            if not row or not native:
                continue
            points_h.append((native["mean_ms"], row["H_ms"]))
            points_m.append((native["mean_ms"], row["M_ms"]))
        fits[arm] = {"H": fit_linear(points_h), "M": fit_linear(points_m)}

    def predicted_p(families: list[str], rate: float) -> float:
        matching = [
            config_rows["A4_tracejit_cli"]["p"]
            for config_rows in pilot.values()
            if "A4_tracejit_cli" in config_rows
            and config_rows["A4_tracejit_cli"]["families"] == families
            and config_rows["A4_tracejit_cli"]["rate"] == rate
        ]
        if matching:
            return statistics.fmean(matching)
        return statistics.fmean(
            config_rows["A4_tracejit_cli"]["p"] for config_rows in pilot.values()
        )

    predictions = []
    for config, by_arm in confirmation.items():
        native = by_arm["A0_native"]["mean_ms"]
        p = predicted_p(by_arm["A4_tracejit_cli"]["families"], by_arm["A4_tracejit_cli"]["rate"])
        predicted = {}
        actual = {}
        for arm in arms:
            intercept_h, slope_h = fits[arm]["H"]
            intercept_m, slope_m = fits[arm]["M"]
            hit = intercept_h + slope_h * native
            miss = max(0.0, intercept_m + slope_m * native)
            predicted[arm] = (p * hit + (1 - p) * (native + miss)) * by_arm[arm]["n"]
            actual[arm] = by_arm[arm]["cumulative_ms"]
        predictions.append(
            {
                "config": config,
                "native_ms": native,
                "p": p,
                "predicted_ms": predicted,
                "actual_ms": actual,
                "relative_error": {
                    arm: (predicted[arm] - actual[arm]) / actual[arm] for arm in arms
                },
                "measured_savings_ms": {
                    arm: (native * by_arm[arm]["n"]) - actual[arm] for arm in arms
                },
                "incorrect": {arm: by_arm[arm]["incorrect"] for arm in arms},
            }
        )

    # Crossover between TraceJIT and the conservative declaration: solve
    # pT(N-HT) - (1-pT)MT = pC(N-HC) - (1-pC)MC with HT, MT, HC, MC affine in N.
    def savings(arm: str, native: float, p: float) -> float:
        intercept_h, slope_h = fits[arm]["H"]
        intercept_m, slope_m = fits[arm]["M"]
        hit = intercept_h + slope_h * native
        miss = max(0.0, intercept_m + slope_m * native)
        return p * (native - hit) - (1 - p) * miss

    pilot_p = statistics.fmean(row["A4_tracejit_cli"]["p"] for row in pilot.values())
    conservative_p = statistics.fmean(
        row["A2_conservative"]["p"] for row in pilot.values() if "A2_conservative" in row
    )
    crossover = None
    for native in range(1, 400):
        left = savings("A4_tracejit_cli", native, pilot_p)
        right = savings("A2_conservative", native, conservative_p)
        if left > right:
            crossover = native
            break

    payload = {
        "generated_unix": int(time.time()),
        "pilot": pilot,
        "confirmation": confirmation,
        "fits": {arm: {"H": list(fits[arm]["H"]), "M": list(fits[arm]["M"])} for arm in arms},
        "predictions": predictions,
        "crossover_native_ms": crossover,
        "pilot_p": pilot_p,
        "conservative_p": conservative_p,
        "worst_relative_error": max(
            (abs(value) for row in predictions for value in row["relative_error"].values()),
            default=None,
        ),
    }
    (out / "analysis.json").write_text(json.dumps(payload, indent=1))
    for row in predictions:
        print(
            row["config"],
            f"native={row['native_ms']:.1f}ms p={row['p']:.2f}",
            "pred",
            {arm: round(value, 1) for arm, value in row["predicted_ms"].items()},
            "actual",
            {arm: round(value, 1) for arm, value in row["actual_ms"].items()},
            "err",
            {arm: round(value * 100, 1) for arm, value in row["relative_error"].items()},
        )
    print("crossover native ms:", crossover, "pilot p:", round(pilot_p, 3))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["calibrate", "run", "analyze"])
    parser.add_argument("--stage", default="pilot")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--tracejit", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--work-map", type=Path)
    parser.add_argument("--only", default="")
    options = parser.parse_args()
    if options.action == "calibrate":
        calibrate(options.fixture, options.out)
        return 0
    if options.action == "run":
        work_map = json.loads(options.work_map.read_text())
        only = {name for name in options.only.split(",") if name} or None
        run_stage(
            options.stage,
            options.out,
            options.fixture,
            options.tracejit,
            options.baseline,
            work_map,
            only,
        )
        return 0
    analyze(options.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
