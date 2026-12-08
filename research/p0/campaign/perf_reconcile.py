#!/usr/bin/env python3
"""Reconcile the P0-F1 performance inventory from the committed raw session files.

`perf_compare.py` records only measurements and never says which binary played which role.
`raw/revision2/perf.provenance.json` and `raw/revision3/perf.provenance.json` record the roles,
including the sessions that swap them so ordering drift cannot favour the newer binary.

The inventory is reported as three separate pairs, because a single "base versus corrected"
percentage hides which revision paid for which measurement:

  base -> r1   original base (2dd1272) versus Revision 1 (c84ba73)
  r1 -> r2     Revision 1 (c84ba73) versus Revision 2 (132a491 = ac9de00's implementation)
  r2 -> r3     Revision 2 (ac9de00) versus Revision 3

A session's two roles are normalized to the pair's direction before any delta is computed, so a
swapped session contributes the same sign as a forward one.
"""

import json
import pathlib
import statistics

ROOT = pathlib.Path(__file__).resolve().parent
RAW2 = ROOT / "raw" / "revision2"
RAW3 = ROOT / "raw" / "revision3"

PAIRS = {
    "base->r1": ("original base 2dd1272", "revision 1 c84ba73"),
    "r1->r2": ("revision 1 c84ba73", "revision 2 ac9de00"),
    "r2->r3": ("revision 2 ac9de00", "revision 3"),
}

# (path, pair, forward) where forward means the file's `base` is the pair's *earlier* revision.
SESSIONS = [
    (RAW2 / "perf.json", "r1->r2", True),
    (RAW2 / "perf-run1.json", "r1->r2", True),
    (RAW2 / "perf-run2.json", "r1->r2", False),
    (RAW2 / "perf-run3.json", "r1->r2", True),
    (RAW3 / "perf-base-r1-a.json", "base->r1", True),
    (RAW3 / "perf-base-r1-b.json", "base->r1", False),
    (RAW3 / "perf-base-r1-c.json", "base->r1", True),
    (RAW3 / "perf-r1-r2-a.json", "r1->r2", True),
    (RAW3 / "perf-r1-r2-b.json", "r1->r2", False),
    (RAW3 / "perf-r1-r2-c.json", "r1->r2", True),
    (RAW3 / "perf-r2-r3-a.json", "r2->r3", True),
    (RAW3 / "perf-r2-r3-b.json", "r2->r3", False),
]


def measure(session, workload):
    return {
        "warm_median_ms": session[workload]["warm_median_ms"],
        "warm_p90_ms": session[workload]["warm_p90_ms"],
        "cold_ms": session[workload]["cold_ms"],
        "hits": session[workload]["hits"],
        "requests": session[workload]["warm_requests"],
    }


def main():
    missing = [str(path) for path, _, _ in SESSIONS if not path.exists()]
    if missing:
        raise SystemExit("missing committed session file(s): " + ", ".join(missing))

    pairs = {name: {"label": list(labels), "workloads": {}} for name, labels in PAIRS.items()}

    for path, pair, forward in SESSIONS:
        document = json.loads(path.read_text())
        for workload in ("filter", "output"):
            earlier = measure(document["base" if forward else "corrected"], workload)
            later = measure(document["corrected" if forward else "base"], workload)
            pairs[pair]["workloads"].setdefault(workload, []).append(
                {
                    "session": str(path.relative_to(ROOT.parent.parent.parent)),
                    "orientation": "forward" if forward else "swapped",
                    "earlier": earlier,
                    "later": later,
                    "hit_median_delta_ms": round(
                        later["warm_median_ms"] - earlier["warm_median_ms"], 3
                    ),
                    "hit_p90_delta_ms": round(
                        later["warm_p90_ms"] - earlier["warm_p90_ms"], 3
                    ),
                    "cold_delta_ms": round(later["cold_ms"] - earlier["cold_ms"], 3),
                    "hits_retained": later["hits"] == later["requests"]
                    and earlier["hits"] == earlier["requests"],
                }
            )

    summary, discrepancies = {}, []
    for pair, entry in pairs.items():
        for workload, sessions in entry["workloads"].items():
            hit_deltas = [s["hit_median_delta_ms"] for s in sessions]
            cold_deltas = [s["cold_delta_ms"] for s in sessions]
            signs = {delta > 0 for delta in hit_deltas}
            summary[f"{pair}/{workload}"] = {
                "sessions": len(sessions),
                "earlier_hit_median_ms": statistics.median(
                    s["earlier"]["warm_median_ms"] for s in sessions
                ),
                "later_hit_median_ms": statistics.median(
                    s["later"]["warm_median_ms"] for s in sessions
                ),
                "hit_median_delta_ms": round(statistics.median(hit_deltas), 3),
                "hit_median_delta_range_ms": [min(hit_deltas), max(hit_deltas)],
                "hit_delta_sign_unanimous": len(signs) == 1,
                "cold_delta_ms": round(statistics.median(cold_deltas), 3),
                "cold_delta_range_ms": [min(cold_deltas), max(cold_deltas)],
                "all_sessions_retained_hits": all(s["hits_retained"] for s in sessions),
            }
            if len({s["hits_retained"] for s in sessions}) > 1:
                discrepancies.append(
                    f"{pair}/{workload}: some sessions did not retain every warm hit"
                )
            if not summary[f"{pair}/{workload}"]["hit_delta_sign_unanimous"]:
                discrepancies.append(
                    f"{pair}/{workload}: hit-path deltas do not share one sign across sessions"
                )

    document = {
        "note": (
            "Reconciliation of the committed raw perf sessions. Deltas are later-minus-earlier "
            "after normalizing each session's declared roles; a swapped session carries the same "
            "sign as a forward one. Positive means the later revision's hit path is slower."
        ),
        "pairs": pairs,
        "summary": summary,
        "discrepancies": discrepancies,
    }
    out = RAW3 / "perf-reconciliation.json"
    out.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n")

    for key, value in summary.items():
        print(
            f"{key:24s} sessions={value['sessions']} "
            f"{value['earlier_hit_median_ms']:.3f} -> {value['later_hit_median_ms']:.3f} ms "
            f"delta={value['hit_median_delta_ms']:+.3f} "
            f"range={value['hit_median_delta_range_ms']} "
            f"cold={value['cold_delta_ms']:+.3f} "
            f"consistentsign={value['hit_delta_sign_unanimous']} "
            f"hits_kept={value['all_sessions_retained_hits']}"
        )
    print(f"{len(discrepancies)} discrepancy(ies)")
    for line in discrepancies:
        print("  " + line)
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
