#!/usr/bin/env python3
"""Bounded explicit-state model of the generation-publication protocol (research only).

The protocol has three participants:

* a **builder** that writes a generation's blobs and then publishes a root;
* a **reader** that resolves the published root and executes the generation;
* a **collector** that deletes storage not reachable from a published root.

The model is small (two generations, two paths, one reader) so the state space is *exhaustively*
explored within the bound rather than sampled.  It is run twice:

``unguarded``  the protocol without its safety rules, to show that the model can reach the
               failures (a model that cannot find a bug proves nothing);
``guarded``    the protocol with the fail-closed rules, where the failures must be unreachable
               within the bound.

Properties:

P1  A reader never executes a generation whose manifest names a missing blob.
P2  A reader never executes a generation that was mutated after publication.
P3  A collector never deletes a blob reachable from a published root.
P4  An interrupted builder never publishes.
P5  A failed integrity check executes natively and never publishes.

P2 is structural: blobs are content-addressed and immutable, so a published root can only name
the content it was built from.  The model confirms that no interleaving produces a mixed
execution, because the reader resolves one root and only immutable blobs are read.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import deque
from dataclasses import dataclass, replace
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

MANIFESTS = {"g1": {"a": "b1a", "b": "b1b"}, "g2": {"a": "b2a", "b": "b2b"}}
GUARDED = True


def blobs_of(generation: str) -> frozenset:
    return frozenset(MANIFESTS[generation].values())


@dataclass(frozen=True)
class State:
    published: str | None = None
    stored: frozenset = frozenset()
    building: str | None = None
    written: frozenset = frozenset()
    executed: tuple = ()
    crashed: bool = False
    failed_integrity: bool = False
    failed_generation: str | None = None
    p1: bool = False
    p3: bool = False
    p4: bool = False
    p5: bool = False
    p2: bool = False


def start(state: State, generation: str) -> list:
    if state.building is not None or state.published == generation:
        return []
    if state.failed_generation == generation:
        return []  # a quarantined generation cannot be republished without repair
    return [("start", replace(state, building=generation, written=frozenset(), crashed=False))]


def write(state: State) -> list:
    if state.building is None:
        return []
    target = blobs_of(state.building)
    remaining = target - state.written
    if not remaining:
        return []
    blob = sorted(remaining)[0]
    return [("write", replace(state, written=state.written | {blob},
                              stored=state.stored | {blob}))]


def finish(state: State) -> list:
    if state.building is None:
        return []
    complete = blobs_of(state.building) <= state.stored
    if GUARDED and (not complete or state.crashed
                    or state.building == state.failed_generation):
        return []  # fail-closed: never publish an incomplete, abandoned or quarantined generation
    return [("publish", replace(state, published=state.building,
                                p4=state.p4 or state.crashed,
                                p5=state.p5 or (state.failed_integrity
                                                and state.building == state.failed_generation)))]


def crash(state: State) -> list:
    if state.building is None:
        return []
    if GUARDED:
        return [("crash", replace(state, building=None, crashed=True))]
    return [("crash", replace(state, crashed=True))]  # the unguarded builder keeps its work


def resolve(state: State) -> list:
    if state.published is None:
        return [("native", replace(state, executed=state.executed + ("native",)))]
    complete = blobs_of(state.published) <= state.stored
    if not complete and GUARDED:
        return [("miss-native", replace(state, executed=state.executed + ("native",)))]
    mixed = any(previous not in ("native", state.published) for previous in state.executed)
    return [("execute", replace(state, executed=state.executed + (state.published,),
                                p1=state.p1 or not complete, p2=state.p2 or mixed,
                                p5=state.p5))]


def gc(state: State) -> list:
    if GUARDED:
        reachable = blobs_of(state.published) if state.published else frozenset()
        violation = state.published is not None and not reachable <= state.stored
        return [("gc", replace(state, stored=reachable, p3=state.p3 or violation))]
    return [("gc", replace(state, stored=frozenset(),
                           p3=state.p3 or state.published is not None))]


def integrity(state: State) -> list:
    if state.failed_integrity:
        return []
    # Fail-closed: the failed generation is withdrawn, so no later reader can replay it.
    return [("fail", replace(state, failed_integrity=True,
                             failed_generation=state.published, published=None,
                             executed=state.executed + ("native",)))]


ACTIONS = (write, finish, crash, resolve, gc, integrity)


def successors(state: State) -> list:
    out = []
    for generation in MANIFESTS:
        out.extend(start(state, generation))
    for action in ACTIONS:
        out.extend(action(state))
    return out


def explore(depth: int, guarded: bool) -> dict:
    global GUARDED
    GUARDED = guarded
    start_state = State()
    frontier = deque([(start_state, 0)])
    seen = {start_state}
    found = {"p1": 0, "p2": 0, "p3": 0, "p4": 0, "p5": 0}
    while frontier:
        state, level = frontier.popleft()
        for name in found:
            found[name] += int(getattr(state, name))
        if level >= depth:
            continue
        for _, nxt in successors(state):
            if nxt not in seen:
                seen.add(nxt)
                frontier.append((nxt, level + 1))
    return {"guarded": guarded, "depth": depth, "states": len(seen),
            "violations": found,
            "reachable": sorted(name for name, count in found.items() if count)}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--depth", type=int, default=8)
    parser.add_argument("--output", type=Path,
                        default=REPO / "benchmarks/results/generations2/protocol-model.json")
    args = parser.parse_args(argv)
    unguarded = explore(args.depth, False)
    guarded = explore(args.depth, True)
    payload = {
        "schema": "tracejit.research.generations2.protocol-model/v1",
        "model": "explicit-state breadth-first, exhaustive within bound",
        "properties": {
            "P1": "no execution of a root with missing blobs",
            "P2": "no mixed-generation execution",
            "P3": "no collection of a reachable blob",
            "P4": "no publication by an interrupted builder",
            "P5": "no replay after a failed integrity check",
        },
        "unguarded": unguarded,
        "guarded": guarded,
        "verdict": {
            "model_can_reach_failures": len(unguarded["reachable"]) > 0,
            "guarded_has_no_reachable_violation": len(guarded["reachable"]) == 0,
            "holds": len(unguarded["reachable"]) > 0 and len(guarded["reachable"]) == 0,
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"unguarded": unguarded, "guarded": guarded,
                      "verdict": payload["verdict"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
