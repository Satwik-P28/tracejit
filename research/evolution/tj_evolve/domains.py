"""Domains A and D: models, independent oracles, baselines and metering hosts.

**Cost model.** Every algorithm in this phase is measured under one model:

* A *query* supplies the change set ``Δ = {id → new value}``. Those values
  arrive from the caller, so reading them is free for every algorithm — this is
  the honest model for TraceJIT, where a change is a ``stat`` result or a digest
  the supervisor already holds.
* A *scan* reads the stored state of every element and costs ``n``
  examinations.
* A *comparison* costs 1 and is reported separately.
* *Memory* is the number of retained slots.

The primary metric is examinations (scans). It is exact, deterministic and
therefore usable inside a search loop; wall time is never used for ranking.

**Why A and D.** Phase 14 left its top-k comparison unresolved (F8: the sign
flipped between two metrics) and recommended max flow, which needs a compiled
solver this environment does not provide. Domain D was never tested by any
phase, is structurally identical to TraceJIT's own safety contract, and has an
exact oracle for free.

**Safety boundary.** A candidate is a *decision program* over primitive actions.
The host owns every state transition. ``ACCEPT`` is host-guarded: it is refused
unless both mandatory checks have run and returned clean, so no policy can emit
an unchecked answer. ``REPAIR_BOUNDARY`` is deliberately *unguarded* — an
unsound repair is a finding the repair engine must discover — and every result
is compared to an independent oracle outside the metered region.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .core import (
    Meter,
    Fault,
    canonical_json,
    canonicalize,
    check,
    content_hash,
    interpret,
    iter_actions,
)

#: A key that is worse than every real key. Used for "bound unknown".
INF = (1 << 62, 1 << 62)


class IllegalAction(Exception):
    """A host safety guard refused an action: a hard rejection, never a result."""


# ==========================================================================
# Domain A — exact dynamic top-k
# ==========================================================================


def topk_key(score: int, ident: int) -> tuple[int, int]:
    """Total order on candidates; smaller is better; ties broken by id.

    Ties are made total so that "the exact top-k" is a unique answer. Phase 14
    measured that an ambiguous tie order turns every later comparison into a
    coin flip; this removes that failure mode by construction.
    """
    return (-score, ident)


def oracle_topk(scores: Sequence[int], k: int) -> tuple[int, ...]:
    """Independent oracle: a full sort. Shares no code with any candidate."""
    n = len(scores)
    kk = max(0, min(k, n))
    return tuple(sorted(range(n), key=lambda i: (-scores[i], i))[:kk])


@dataclass(frozen=True)
class TopKCase:
    scores: tuple[int, ...]
    k: int

    @property
    def n(self) -> int:
        return len(self.scores)


@dataclass(frozen=True)
class TopKCert:
    """Sorted top-k plus a *sound, possibly loose* floor bound.

    ``floor`` is required to satisfy ``floor <= key(j)`` for every non-kept
    ``j``. It need not equal the minimum: any sound bound suffices for the
    kept-side check, and looser bounds are cheaper to maintain. Because ``floor``
    only ever decreases under the decay rule, it stays sound without a rescan —
    the property that makes the whole scheme scan-free.
    """

    ids: tuple[int, ...]
    floor: tuple[int, int]


def scan_topk(scores: Sequence[int], k: int, meter: Meter) -> TopKCert:
    n = len(scores)
    kk = max(0, min(k, n))
    order = sorted(range(n), key=lambda i: (-scores[i], i))
    meter.exam(n)
    meter.cmp(n * max(1, n.bit_length()))
    ids = tuple(order[:kk])
    floor = topk_key(scores[order[kk]], order[kk]) if kk < n else INF
    return TopKCert(ids, floor)


def verify_topk_full(scores: Sequence[int], k: int, result: Sequence[int]) -> bool:
    """Stage-7 verifier: independent of every candidate and every certificate."""
    n = len(scores)
    kk = max(0, min(k, n))
    if len(result) != kk or len(set(result)) != kk:
        return False
    if any(not (0 <= i < n) for i in result):
        return False
    return tuple(result) == oracle_topk(scores, kk)


def verify_topk_certificate(scores: Sequence[int], k: int, cert: TopKCert) -> tuple[bool, str]:
    """Validate the certificate's *claims*, not only its output.

    A separate code path from ``verify_topk_full`` so that a certificate which
    is right for the wrong reason (correct list, broken bound) is still refused.
    """
    n = len(scores)
    kk = max(0, min(k, n))
    if len(cert.ids) != kk:
        return False, "wrong arity"
    if len(set(cert.ids)) != kk:
        return False, "duplicate ids"
    if any(not (0 <= i < n) for i in cert.ids):
        return False, "out of range"
    keys = [topk_key(scores[i], i) for i in cert.ids]
    if keys != sorted(keys):
        return False, "not sorted by key"
    kept = set(cert.ids)
    boundary = keys[-1] if keys else INF
    # With k = 0 there is no boundary element, so the boundary/floor ordering is
    # vacuous; the floor is then simply a lower bound on every key and the loop
    # below checks exactly that. (A verifier that demanded floor > boundary here
    # rejected every correct k = 0 certificate; fixed before the manifest was
    # frozen, and recorded so the constraint is not silently loosened elsewhere.)
    if cert.floor is not INF:
        if kk > 0 and cert.floor <= boundary:
            return False, "floor is not below the boundary"
        for j in range(n):
            if j not in kept and topk_key(scores[j], j) < cert.floor:
                return False, f"floor unsound at id {j}"
    if 0 < kk < n:
        # With k = 0 there is no boundary to compare against, and demanding that
        # every key be worse than an undefined boundary rejected every correct
        # empty certificate. Guarded on 0 < kk so the k = n case stays vacuous too.
        for j in range(n):
            if j not in kept and topk_key(scores[j], j) < boundary:
                return False, f"non-kept id {j} beats the boundary"
    return True, "ok"


class TopKHost:
    """Executes top-k actions on real state and meters them.

    Holds only the certificate — never the score vector — so a policy cannot
    read state except through a metered action.
    """

    def __init__(self, case: TopKCase):
        self.case = case
        self.k = max(0, min(case.k, case.n))
        self.cert: TopKCert | None = None
        self.meter = Meter()
        self._changes: dict[int, int] = {}
        self._kept_bad: bool | None = None
        self._unkept_bad: bool | None = None
        self.scans = 0
        self.repairs = 0
        self.rebuilds = 0
        self.memory_slots = 0
        self.floor_drift = 0    # how far below the exact k+1 key the bound sits

    # -- setup ------------------------------------------------------------
    def cold_start(self) -> None:
        self.cert = scan_topk(self.case.scores, self.k, self.meter)
        self.scans = 1
        self.memory_slots = self.k + 1

    def exact_floor(self, scores: Sequence[int] | None = None) -> tuple[int, int]:
        s = self.case.scores if scores is None else scores
        order = sorted(range(len(s)), key=lambda i: (-s[i], i))
        if self.k >= len(s):
            return INF
        return topk_key(s[order[self.k]], order[self.k])

    # -- helpers ----------------------------------------------------------
    def _changed_keys(self, kept: set[int]) -> list[tuple[tuple[int, int], int]]:
        """Keys of the changed ids. Free: the query supplies them."""
        out = []
        for i, v in self._changes.items():
            self.meter.cmp()  # one comparison to place the new value
            out.append((topk_key(v, i), i))
        return out

    def _act(self, name: str) -> int:
        assert self.cert is not None, "policy acted before cold_start"
        kept = set(self.cert.ids)
        if name == "EXAM_CHANGED_KEPT":
            bad = any(kk > self.cert.floor for kk, i in self._changed_keys(kept) if i in kept)
            self._kept_bad = bad
            return int(bad)
        if name == "EXAM_CHANGED_UNKEPT":
            boundary = topk_key(self.case.scores[self.cert.ids[-1]], self.cert.ids[-1]) if self.cert.ids else INF
            bad = False
            for kk, i in self._changed_keys(kept):
                if i in kept:
                    continue
                self.meter.cmp()
                if kk < boundary:
                    bad = True
            self._unkept_bad = bad
            return int(bad)
        if name == "CHECK_FRONTIER":
            # zero-cost observation of bound quality
            return int(self.floor_drift <= self.k)
        if name == "EXPAND_FRONTIER":
            self.memory_slots += 1
            return self.memory_slots
        if name == "REPAIR_BOUNDARY":
            return self._repair(kept)
        if name in ("REBUILD_FULL", "RECOMPUTE"):
            self.cert = scan_topk(self.case.scores, self.k, self.meter)
            self.scans += 1
            self.rebuilds += 1
            self.floor_drift = 0
            self._kept_bad = self._unkept_bad = False
            return 0
        if name == "FALLBACK":
            self.cert = scan_topk(self.case.scores, self.k, self.meter)
            self.scans += 1
            self.rebuilds += 1
            self.floor_drift = 0
            self._kept_bad = self._unkept_bad = False
            return 1
        if name == "ACCEPT":
            if self._kept_bad is not False or self._unkept_bad is not False:
                raise IllegalAction("ACCEPT without both mandatory checks clean")
            return 1
        raise IllegalAction(f"action {name!r} is undefined for domain A")

    def _repair(self, kept: set[int]) -> int:
        """Scan-free local repair with a decaying floor bound.

        Drops kept ids that exceed the bound, promotes the best changed unkept
        ids, and lowers ``floor`` to ``min(floor, min changed unkept key)``.
        The bound stays *sound* (it only decreases, and every unchanged non-kept
        key is still at least the old bound), so later checks remain valid.

        It is sound as a *repair* only if the true top-k really did change
        exactly at the boundary. Skipping the unkept check can therefore produce
        a wrong answer — that is the failure this phase must discover and fix,
        not a bug in the host.
        """
        assert self.cert is not None
        self.repairs += 1
        changed = self._changed_keys(kept)
        new_floor = self.cert.floor
        for kk, i in changed:
            if i not in kept and kk < new_floor:
                new_floor = kk
        drops = sorted([(kk, i) for kk, i in changed if i in kept and kk > self.cert.floor])
        new_ids = [i for i in self.cert.ids if i not in {i for _, i in drops}]
        promoted = sorted([(kk, i) for kk, i in changed if i not in kept])[: max(0, self.k - len(new_ids))]
        new_ids.extend(i for _, i in promoted)
        if len(new_ids) != self.k or len(set(new_ids)) != self.k:
            self.cert = scan_topk(self.case.scores, self.k, self.meter)
            self.scans += 1
            self.rebuilds += 1
            self.floor_drift = 0
            self._kept_bad = self._unkept_bad = False
            return 0
        new_ids.sort(key=lambda i: topk_key(self.case.scores[i], i))
        self.meter.cmp(len(new_ids) * max(1, len(new_ids).bit_length()))
        self.cert = TopKCert(tuple(new_ids), new_floor)
        exact = self.exact_floor()
        self.floor_drift = 0 if exact is INF or new_floor is INF else max(0, new_floor[0] - exact[0])
        # The host considers the invariant re-established; whether the repair is
        # actually *correct* is decided only by the oracle outside the metered
        # region. That is the whole point: an unsound repair must be observable.
        self._kept_bad = self._unkept_bad = False
        return len(drops) + len(promoted)

    def run(self, program: Any, changes: Mapping[int, int]) -> tuple[tuple[int, ...], Meter, bool]:
        self._changes = dict(changes)
        self._kept_bad = None
        self._unkept_bad = None
        env: dict[str, Any] = {
            "changes": len(changes),
            "k": self.k,
            "n": self.case.n,
            "__act__": self._act,
        }
        illegal = False
        try:
            interpret(env, program, fuel=4096)
        except IllegalAction:
            illegal = True
        except Fault:
            illegal = True
        assert self.cert is not None
        return tuple(self.cert.ids), self.meter, illegal


# -- baselines -------------------------------------------------------------


def policy_recompute() -> Any:
    return ("action", "REBUILD_FULL")


def policy_guarded() -> Any:
    """Reference certified policy: kept check, then unkept, then accept."""
    return (
        "if",
        "int",
        ("action", "EXAM_CHANGED_KEPT"),
        ("action", "REBUILD_FULL"),
        (
            "if",
            "int",
            ("action", "EXAM_CHANGED_UNKEPT"),
            ("action", "REBUILD_FULL"),
            ("action", "ACCEPT"),
        ),
    )


def policy_repair() -> Any:
    """Plausible-but-unsound candidate: repair as soon as a kept id must leave.

    Both mandatory checks run, so this is a *legal* policy — the host will let it
    answer. It is nonetheless wrong: when the kept side must change, the element
    that enters is the best non-kept element, which a decaying floor bound does
    not identify (Lemma A2). This is Phase 14's F4/C3 defect family, reproduced
    from a different direction, and it is the search target for the repair
    engine.
    """
    return (
        "if",
        "int",
        ("action", "EXAM_CHANGED_KEPT"),
        (
            "if",
            "int",
            ("action", "EXAM_CHANGED_UNKEPT"),
            ("action", "REBUILD_FULL"),
            ("action", "REPAIR_BOUNDARY"),
        ),
        (
            "if",
            "int",
            ("action", "EXAM_CHANGED_UNKEPT"),
            ("action", "REBUILD_FULL"),
            ("action", "ACCEPT"),
        ),
    )


class SortedIndex:
    """Strong incremental baseline: exact full sorted key list.

    Never needs a rescan and never verifies. Pays ``n`` examinations to build,
    ``~2 log2 n`` comparisons per changed id, and ``n`` retained slots.
    """

    def __init__(self, case: TopKCase):
        self.case = case
        self.k = max(0, min(case.k, case.n))
        self.n = case.n
        self.meter = Meter()
        self.scans = 1
        self.memory_slots = self.n
        self.order: list[tuple[tuple[int, int], int]] = []
        self.build()

    def build(self) -> None:
        self.meter.exam(self.n)
        keys = [(topk_key(self.case.scores[i], i), i) for i in range(self.n)]
        keys.sort()
        self.meter.cmp(self.n * max(1, self.n.bit_length()))
        self.order = keys
        self.meter.write(self.n)

    def update(self, changes: Mapping[int, int]) -> tuple[int, ...]:
        for i, v in changes.items():
            old = topk_key(self.case.scores[i], i)
            new = topk_key(v, i)
            if old == new:
                continue
            pos = self._bisect(old)
            if pos < len(self.order) and self.order[pos] == (old, i):
                del self.order[pos]
                self.meter.write()
            self.order.insert(self._bisect(new), (new, i))
            self.meter.write()
        return tuple(i for _, i in self.order[: self.k])

    def _bisect(self, key: tuple[int, int]) -> int:
        lo, hi = 0, len(self.order)
        while lo < hi:
            mid = (lo + hi) // 2
            self.meter.cmp()
            if self.order[mid][0] < key:
                lo = mid + 1
            else:
                hi = mid
        return lo


def heap_select(scores: Sequence[int], k: int, meter: Meter) -> tuple[int, ...]:
    """Streaming bounded max-heap: scan once, ``n log k`` comparisons."""
    n = len(scores)
    meter.exam(n)
    kk = max(0, min(k, n))
    if kk == 0:
        return ()
    heap: list[tuple[tuple[int, int], int]] = []
    for i in range(n):
        kk_key = topk_key(scores[i], i)
        nk = (-kk_key[0], -kk_key[1])
        if len(heap) < kk:
            heap.append((nk, i))
            if len(heap) == kk:
                heapq.heapify(heap)
                meter.cmp(max(1, kk * max(1, kk.bit_length())))
        else:
            meter.cmp()
            worst = (-heap[0][0][0], -heap[0][0][1])
            if kk_key < worst:
                heapq.heapreplace(heap, (nk, i))
    meter.cmp(kk * max(1, kk.bit_length()))
    return tuple(sorted((i for _, i in heap), key=lambda i: topk_key(scores[i], i)))


def partial_selection(scores: Sequence[int], k: int, meter: Meter) -> tuple[int, ...]:
    """Repeated minimum extraction: the naive partial-selection baseline."""
    n = len(scores)
    kk = max(0, min(k, n))
    taken: set[int] = set()
    out: list[int] = []
    for _ in range(kk):
        best = -1
        for i in range(n):
            meter.exam()
            if i in taken:
                continue
            if best < 0:
                best = i
                continue
            meter.cmp()
            if topk_key(scores[i], i) < topk_key(scores[best], best):
                best = i
        out.append(best)
        taken.add(best)
    return tuple(out)


# ==========================================================================
# Domain D — dependency invalidation
# ==========================================================================


def digest_of(payload: int, inputs: Sequence[int]) -> str:
    """Exact node digest.

    Soundness of every digest-comparing guard rests on collision resistance of
    this hash. That assumption is stated wherever it is used and never upgraded
    to a proof. The Rust engine uses BLAKE3; this environment has no ``blake3``
    module, so BLAKE2b-256 stands in and the substitution is disclosed.
    """
    return content_hash({"node": payload, "in": list(inputs)})[:32]


@dataclass(frozen=True)
class DepGraph:
    """A DAG whose inputs always have smaller indices."""

    inputs: tuple[tuple[int, ...], ...]
    payloads: tuple[int, ...]
    norms: tuple[int, ...] = ()

    @property
    def n(self) -> int:
        return len(self.inputs)

    @property
    def edges(self) -> int:
        return sum(len(x) for x in self.inputs)

    def payload_for(self, i: int) -> int:
        """The payload as the digest sees it.

        ``norms[i] == 1`` models an ordinary fact: a changed input that the node
        normalizes away (a timestamp, a comment, a temp name). It creates
        early-cutoff opportunities and is a property of the workload, never of
        the algorithm under test.
        """
        p = self.payloads[i]
        return (p & 1) if (self.norms and i < len(self.norms) and self.norms[i] == 1) else p

    def consumers(self) -> tuple[tuple[int, ...], ...]:
        cons: list[list[int]] = [[] for _ in range(self.n)]
        for i, ins in enumerate(self.inputs):
            for j in ins:
                cons[j].append(i)
        return tuple(tuple(c) for c in cons)

    def with_payloads(self, payloads: Sequence[int]) -> "DepGraph":
        return DepGraph(self.inputs, tuple(payloads), self.norms)


def recompute_all(g: DepGraph, meter: Meter | None = None) -> tuple[str, ...]:
    """Independent oracle: recompute every digest from scratch."""
    digests: list[str] = []
    for i in range(g.n):
        ins = tuple(digests[j] for j in g.inputs[i])
        if meter is not None:
            meter.exam(1 + len(ins))
        digests.append(digest_of(g.payload_for(i), ins))
    return tuple(digests)


def affected_cone(g: DepGraph, changed: Sequence[int]) -> set[int]:
    """Strict transitive consumers of the changed leaves."""
    cons = g.consumers()
    seen: set[int] = set()
    stack = list(changed)
    while stack:
        u = stack.pop()
        for v in cons[u]:
            if v not in seen:
                seen.add(v)
                stack.append(v)
    return seen


def backward_cone(g: DepGraph, target: int) -> set[int]:
    """Strict transitive inputs of a target."""
    seen: set[int] = set()
    stack = [target]
    while stack:
        u = stack.pop()
        for v in g.inputs[u]:
            if v not in seen:
                seen.add(v)
                stack.append(v)
    return seen


def leaf_digest(g: DepGraph, i: int, payload: int) -> str:
    """Digest of a leaf under a (possibly new) payload. Free: the caller holds it."""
    return digest_of((payload & 1) if (g.norms and i < len(g.norms) and g.norms[i] == 1) else payload, ())


def payload_after(g: DepGraph, i: int, changed: Mapping[int, int]) -> int:
    """The payload node ``i`` has *after* the update, normalized as its digest sees it."""
    p = changed.get(i, g.payloads[i])
    return (p & 1) if (g.norms and i < len(g.norms) and g.norms[i] == 1) else p


def verify_target_guarded(
    g: DepGraph,
    old: Sequence[str],
    changed: Mapping[int, int],
    target: int,
    meter: Meter,
) -> tuple[str, int]:
    """Verify one target by recomputing only the *intersection* of the two cones.

    Let ``C`` be the changed leaves and ``S = cone(C) ∩ (cone(t) ∪ {t})``.
    Every node outside ``S`` either has no changed leaf beneath it — and then its
    digest cannot have moved, because a consumer of a changed leaf is by
    definition in ``cone(C)`` (Lemma D1) — or it is irrelevant to ``t``. So
    recomputing ``S`` in topological order and reading everything else from the
    stored state yields the exact digest of ``t``.

    Cost is ``Σ_{v ∈ S}(1 + |inputs(v)|)``: at most ``min(|cone(C)|, |cone(t)|)``
    and in structured graphs far below either. Leaves are free because the query
    supplies their new payloads; a leaf's digest has no inputs to read.

    Requires ``C`` to be *complete*. An incomplete ``C`` silently returns the
    stored digest — which is exactly the missing-dependency fault injected on
    purpose in ``verify.py``, and exactly the defect Phase 12 found in the
    engine's own hidden channels.
    """
    affected = affected_cone(g, list(changed))
    live = backward_cone(g, target) | {target}
    work = sorted(affected & live)
    digests = list(old)
    fresh: dict[int, str] = {i: leaf_digest(g, i, v) for i, v in changed.items()}
    visits = 0
    for v in work:
        ins = tuple(fresh[j] if j in fresh else digests[j] for j in g.inputs[v])
        meter.exam(1 + len(ins))
        digests[v] = digest_of(payload_after(g, v, changed), ins)
        fresh[v] = digests[v]
        visits += 1
    return fresh[target] if target in fresh else digests[target], visits


def verify_target_naive(
    g: DepGraph, old: Sequence[str], changed: Mapping[int, int], target: int, meter: Meter
) -> tuple[str, int]:
    """Baseline: recompute the whole backward cone of the target, no pruning."""
    live = sorted(backward_cone(g, target) | {target})
    digests = list(old)
    fresh: dict[int, str] = {i: leaf_digest(g, i, v) for i, v in changed.items()}
    for v in live:
        ins = tuple(fresh[j] if j in fresh else digests[j] for j in g.inputs[v])
        meter.exam(1 + len(ins))
        digests[v] = digest_of(payload_after(g, v, changed), ins)
        fresh[v] = digests[v]
    return fresh[target] if target in fresh else digests[target], len(live)


def verify_target_stale(g: DepGraph, old: Sequence[str], target: int, meter: Meter) -> tuple[str, int]:
    """Deliberately unsound: reuse the stored digest without any dependency check.

    Not a strawman. This is the single most common real defect in incremental
    systems — reusing a value because nothing *known* changed — and it is what
    Phase 12 found in the engine's hidden channels. Injected on purpose so the
    verifier can be shown to reject it.
    """
    return old[target], 0


def propagate_recompute(
    g: DepGraph, old: Sequence[str], changed: Mapping[int, int], meter: Meter
) -> tuple[str, ...]:
    """Forward worklist invalidation with early cutoff. Exact by construction."""
    digests = list(old)
    cons = g.consumers()
    for i, v in changed.items():
        digests[i] = leaf_digest(g, i, v)
        meter.exam(0)
    frontier = sorted(set(changed))
    while frontier:
        dirty = set()
        for u in frontier:
            for v in cons[u]:
                dirty.add(v)
        nxt: list[int] = []
        for v in sorted(dirty):
            ins = tuple(digests[j] for j in g.inputs[v])
            meter.exam(1 + len(ins))
            new_d = digest_of(payload_after(g, v, changed), ins)
            if new_d != digests[v]:
                digests[v] = new_d
                nxt.append(v)
        frontier = nxt
    return tuple(digests)


def dep_query(
    g: DepGraph,
    old_state: Sequence[str],
    changed: Mapping[int, int],
    target: int,
    strategy: str,
    meter: Meter,
) -> tuple[str, bool]:
    """Run one verification strategy for one target, checked against the oracle.

    The change set is applied to the graph *before* the strategy runs, so
    ``recompute`` means "recompute everything from the new payloads" — the strong
    baseline — rather than "return the old digests", which is what the ``stale``
    control does deliberately. Getting this wrong made the strongest baseline look
    like a broken control, and the report showed it as 12/126 correct.
    """
    payloads = list(g.payloads)
    for i, v in changed.items():
        payloads[i] = v
    new_g = g.with_payloads(payloads)
    truth = recompute_all(new_g)[target]  # oracle, unmetered
    if strategy == "guarded":
        got, _ = verify_target_guarded(g, old_state, changed, target, meter)
    elif strategy == "naive":
        got, _ = verify_target_naive(g, old_state, changed, target, meter)
    elif strategy == "stale":
        got, _ = verify_target_stale(g, old_state, target, meter)
    elif strategy == "propagate":
        got = propagate_recompute(g, old_state, changed, meter)[target]
    elif strategy == "recompute":
        got = recompute_all(new_g, meter)[target]
    else:
        raise ValueError(strategy)
    return got, got == truth



# ==========================================================================
# Candidate execution
# ==========================================================================


@dataclass
class Outcome:
    ok: bool
    illegal: bool
    meter: Meter
    detail: str = ""
    scans: int = 0
    repairs: int = 0


def run_topk_policy(policy: Any, case: TopKCase, changes: Mapping[int, int]) -> Outcome:
    host = TopKHost(case)
    host.cold_start()
    result, meter, illegal = host.run(policy, changes)
    ok_result = verify_topk_full(case.scores, case.k, result)
    ok_cert, why = verify_topk_certificate(case.scores, case.k, host.cert)
    return Outcome(
        ok=ok_result and ok_cert and not illegal,
        illegal=illegal,
        meter=meter,
        detail=why if ok_result else "result differs from the oracle",
        scans=host.scans,
        repairs=host.repairs,
    )


def grade_policy(policy: Any, cases: Sequence[tuple[TopKCase, Mapping[int, int]]]) -> dict[str, Any]:
    total = Meter()
    wrong = illegal = scans = repairs = 0
    first_bad: dict[str, Any] | None = None
    for case, changes in cases:
        out = run_topk_policy(policy, case, changes)
        total.merge(out.meter)
        scans += out.scans
        repairs += out.repairs
        if not out.ok:
            if out.illegal:
                illegal += 1
            else:
                wrong += 1
            if first_bad is None:
                first_bad = {
                    "scores": list(case.scores),
                    "k": case.k,
                    "changes": dict(changes),
                    "detail": out.detail,
                    "illegal": out.illegal,
                }
    n = len(cases) or 1
    return {
        "cases": len(cases),
        "wrong": wrong,
        "illegal": illegal,
        "ok": wrong == 0 and illegal == 0,
        "mean_examinations": total.examinations / n,
        "mean_comparisons": total.comparisons / n,
        "mean_writes": total.writes / n,
        "mean_scans": scans / n,
        "mean_repairs": repairs / n,
        "totals": total.as_dict(),
        "first_failure": first_bad,
    }


def analyse_policy(policy: Any) -> dict[str, Any]:
    t = check(policy, "int")
    canon = canonicalize(policy)
    return {
        "type": t,
        "nodes": _nodes(policy),
        "actions": sorted(set(iter_actions(policy))),
        "hash": content_hash({"ir": "tj-ir/1", "canonical": canon}),
        "canonical": canonical_json(canon),
    }


def _nodes(expr: Any) -> int:
    if not isinstance(expr, tuple):
        return 1
    return 1 + sum(_nodes(c) for c in expr[1:] if isinstance(c, tuple))
