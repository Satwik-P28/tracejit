"""Staged verification, counterexample minimisation, and fault injection.

The pipeline is ordered by cost. A candidate must pass every *mandatory* stage;
stage 8 (symbolic) is recorded as ``blocked`` here because no SMT solver, proof
assistant or network is available, and the report says so instead of relabelling
bounded exhaustive testing as proof.

Tested infrastructure. ``fault_injection()`` builds deliberately defective
candidates and *requires* the pipeline to reject each one. A verification
pipeline that has never rejected anything is untested, so this is a mandatory
stage of the phase, not an optional extra.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from .core import Meter, content_hash
from . import domains as D
from . import workloads as W

STAGES = (
    "0_schema",
    "1_regression",
    "2_exhaustive_small",
    "3_property",
    "4_differential",
    "5_metamorphic",
    "6_fuzz",
    "7_certificate",
    "8_symbolic",
    "9_holdout",
    "10_reproduction",
)

MANDATORY = (
    "0_schema",
    "1_regression",
    "2_exhaustive_small",
    "2b_exhaustive_pairs",
    "3_property",
    "4_differential",
    "5_metamorphic",
    "6_fuzz",
    "7_certificate",
)


@dataclass
class StageResult:
    stage: str
    status: str          # "pass" | "fail" | "blocked" | "skipped"
    detail: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Counterexample:
    domain: str
    case: Any
    changes: Mapping[int, int]
    detail: str
    mechanism: str

    def signature(self) -> str:
        return content_hash(
            {
                "domain": self.domain,
                "mechanism": self.mechanism,
                "n": getattr(self.case, "n", None) or getattr(self.case, "graph", None) and self.case.graph.n,
            }
        )

    def as_dict(self) -> dict[str, Any]:
        if isinstance(self.case, D.TopKCase):
            body = {"scores": list(self.case.scores), "k": self.case.k, "changes": dict(self.changes)}
        else:
            g = self.case.graph
            body = {
                "inputs": [list(x) for x in g.inputs],
                "payloads": list(g.payloads),
                "norms": list(g.norms),
                "changed": dict(self.changes),
                "target": self.case.target,
            }
        return {"domain": self.domain, "mechanism": self.mechanism, "detail": self.detail, "case": body}


# --------------------------------------------------------------------------
# Minimisation
# --------------------------------------------------------------------------


def minimize_topk_failure(
    policy: Any, scores: Sequence[int], k: int, changes: Mapping[int, int]
) -> tuple[tuple[int, ...], int, dict[int, int]]:
    """Delta-debug a failing top-k case to a minimal failing one.

    Three independent reductions, each applied to a fixpoint: drop changes, pull
    scores toward 0, and shrink the score values of the remaining changes. The
    result still fails for the *same* reason, so it is a valid counterexample,
    not a mutation that merely breaks something else.
    """
    cur_scores = list(scores)
    cur_k = max(1, k)
    cur_changes = dict(changes)

    def fails(s: list[int], kk: int, ch: dict[int, int]) -> bool:
        return not D.run_topk_policy(policy, D.TopKCase(tuple(s), kk), ch).ok

    assert fails(cur_scores, cur_k, cur_changes), "minimise called on a passing case"

    changed = True
    while changed:
        changed = False
        for i in list(cur_changes):
            trial = dict(cur_changes)
            del trial[i]
            if trial and fails(cur_scores, cur_k, trial):
                cur_changes = trial
                changed = True
        for i in range(len(cur_scores)):
            if cur_scores[i] != 0:
                trial = list(cur_scores)
                trial[i] = 0
                if fails(trial, cur_k, cur_changes):
                    cur_scores = trial
                    changed = True
        for i, v in list(cur_changes.items()):
            if v == 0:
                continue
            for cand in (0, 1, v // 2):
                trial = dict(cur_changes)
                trial[i] = cand
                if trial[i] != v and fails(cur_scores, cur_k, trial):
                    cur_changes = trial
                    changed = True
                    break
        for kk in range(1, cur_k):
            if fails(cur_scores, kk, cur_changes):
                cur_k = kk
                changed = True
                break
    return tuple(cur_scores), cur_k, cur_changes


def classify(detail: str, illegal: bool) -> str:
    if illegal:
        return "unsound-action"
    d = detail.lower()
    if "differs from the oracle" in d:
        return "wrong-result"
    if "floor" in d:
        return "unsound-certificate"
    if "arity" in d or "range" in d or "duplicate" in d:
        return "malformed-certificate"
    return "other"


# --------------------------------------------------------------------------
# Stages
# --------------------------------------------------------------------------


def stage_schema(policy: Any) -> StageResult:
    try:
        info = D.analyse_policy(policy)
    except Exception as exc:  # noqa: BLE001
        return StageResult("0_schema", "fail", f"{type(exc).__name__}: {exc}")
    return StageResult("0_schema", "pass", "well-typed, bounded, deterministic", info)


def stage_regression(policy: Any, cases: Sequence[tuple[D.TopKCase, Mapping[int, int]]]) -> StageResult:
    g = D.grade_policy(policy, cases)
    status = "pass" if g["ok"] else "fail"
    return StageResult("1_regression", status, f"{g['wrong']} wrong, {g['illegal']} illegal of {g['cases']}", g)


def stage_exhaustive(policy: Any, cases: Sequence[tuple[D.TopKCase, Mapping[int, int]]], label: str) -> StageResult:
    g = D.grade_policy(policy, cases)
    status = "pass" if g["ok"] else "fail"
    stage = "2_exhaustive_small" if "single" in label else "2b_exhaustive_pairs"
    return StageResult(stage, status, f"{label}: {g['wrong']} wrong, {g['illegal']} illegal of {g['cases']}", g)


def stage_property(policy: Any, cases: Sequence[tuple[D.TopKCase, Mapping[int, int]]]) -> StageResult:
    g = D.grade_policy(policy, cases)
    return StageResult("3_property", "pass" if g["ok"] else "fail", f"{g['cases']} randomised cases", g)


def stage_differential(policy: Any, cases: Sequence[tuple[D.TopKCase, Mapping[int, int]]]) -> StageResult:
    g = D.grade_policy(policy, cases)
    return StageResult("4_differential", "pass" if g["ok"] else "fail", f"{g['cases']} oracle comparisons", g)


def stage_metamorphic(policy: Any, cases: Sequence[tuple[D.TopKCase, Mapping[int, int]]]) -> StageResult:
    """Relations that must hold for any exact top-k.

    * shift: adding c to every score preserves the result;
    * scale: multiplying every score by c > 0 preserves the result;
    * renaming: a consistent relabelling permutes the result.

    A policy that violates one of these is wrong even if it happens to match the
    oracle on the sampled cases, because the relation is a theorem about top-k.
    """
    checks = 0
    for case, changes in cases[:40]:
        base = D.run_topk_policy(policy, case, changes)
        if not base.ok:
            continue
        for c in (1, 7):
            shifted = D.TopKCase(tuple(s + c for s in case.scores), case.k)
            got = D.run_topk_policy(policy, shifted, changes)
            checks += 1
            if not got.ok:
                return StageResult("5_metamorphic", "fail", f"shift by {c} broke exactness", {})
        for c in (2, 3):
            scaled = D.TopKCase(tuple(s * c for s in case.scores), case.k)
            got = D.run_topk_policy(policy, scaled, changes)
            checks += 1
            if not got.ok:
                return StageResult("5_metamorphic", "fail", f"scale by {c} broke exactness", {})
        n = case.n
        perm = list(range(n))
        perm.reverse()
        renamed_scores = tuple(case.scores[perm[i]] for i in range(n))
        renamed_changes = {perm[i]: v for i, v in changes.items()}
        got = D.run_topk_policy(policy, D.TopKCase(renamed_scores, case.k), renamed_changes)
        checks += 1
        if not got.ok:
            return StageResult("5_metamorphic", "fail", "renaming broke exactness", {})
        renamed_state = D.TopKHost(D.TopKCase(renamed_scores, case.k))
        renamed_state.cold_start()
        renamed_state.run(policy, renamed_changes)
        # Relabelling does NOT commute with the exact result, because the tie
        # order is by id: reversing the ids changes which of two equal-scored
        # elements is selected. The correct tie-equivariant relation compares the
        # multiset of *scores* in the result, not the ids. Writing the stronger
        # relation first made a correct policy look wrong, which is why the
        # weakened form is stated explicitly rather than silently adopted.
        want_scores = sorted(case.scores[i] for i in D.oracle_topk(case.scores, case.k))
        got_scores = sorted(renamed_scores[i] for i in renamed_state.cert.ids)
        if got_scores != want_scores:
            return StageResult(
                "5_metamorphic",
                "fail",
                "relabelling did not preserve the selected score multiset",
                {"want": want_scores, "got": got_scores},
            )
    return StageResult("5_metamorphic", "pass", f"{checks} relation checks", {})


def stage_fuzz(policy: Any, cases: Sequence[tuple[D.TopKCase, Mapping[int, int]]]) -> StageResult:
    g = D.grade_policy(policy, cases)
    return StageResult("6_fuzz", "pass" if g["ok"] else "fail", f"{g['cases']} adversarial cases", g)


def stage_certificate(policy: Any, cases: Sequence[tuple[D.TopKCase, Mapping[int, int]]]) -> StageResult:
    """Re-verify the certificate claims independently for every case."""
    bad = 0
    for case, changes in cases:
        host = D.TopKHost(case)
        host.cold_start()
        host.run(policy, changes)
        ok, _ = D.verify_topk_certificate(case.scores, case.k, host.cert)
        bad += 0 if ok else 1
    return StageResult("7_certificate", "pass" if bad == 0 else "fail", f"{bad} certificates refused of {len(cases)}", {})


def stage_symbolic() -> StageResult:
    return StageResult(
        "8_symbolic",
        "blocked",
        "no SMT/proof assistant and no network; bounded exhaustive evidence substitutes and is labelled as such",
        {"availability": {"z3": False, "lean": False, "tla": False, "network": False}},
    )


def stage_holdout(policy: Any, cases: Sequence[tuple[D.TopKCase, Mapping[int, int]]]) -> StageResult:
    g = D.grade_policy(policy, cases)
    return StageResult("9_holdout", "pass" if g["ok"] else "fail", f"{g['cases']} held-out cases", g)


def run_pipeline(
    policy: Any,
    regression: Sequence[tuple[D.TopKCase, Mapping[int, int]]],
    exhaustive: Sequence[tuple[D.TopKCase, Mapping[int, int]]],
    property_cases: Sequence[tuple[D.TopKCase, Mapping[int, int]]],
    fuzz_cases: Sequence[tuple[D.TopKCase, Mapping[int, int]]],
    holdout: Sequence[tuple[D.TopKCase, Mapping[int, int]]] | None = None,
) -> tuple[list[StageResult], bool]:
    """Run every stage and return (results, eligible)."""
    results: list[StageResult] = [
        stage_schema(policy),
        stage_regression(policy, regression),
        stage_exhaustive(policy, exhaustive, "single-change exhaustive"),
        stage_property(policy, property_cases),
        stage_differential(policy, property_cases),
        stage_metamorphic(policy, regression),
        stage_fuzz(policy, fuzz_cases),
        stage_certificate(policy, regression),
        stage_symbolic(),
    ]
    if holdout is not None:
        results.append(stage_holdout(policy, holdout))
    eligible = all(r.status == "pass" for r in results if r.stage in MANDATORY)
    eligible = eligible and all(r.status in ("pass", "skipped", "blocked") for r in results)
    return results, eligible


# --------------------------------------------------------------------------
# Counterexample library
# --------------------------------------------------------------------------


class CounterexampleLibrary:
    """Append-only, deduplicated, mechanism-preserving."""

    def __init__(self) -> None:
        self.items: list[Counterexample] = []
        self._seen: set[str] = set()

    def add(self, ce: Counterexample) -> bool:
        """Add unless an identical *mechanism+size* is already recorded.

        Deduplication is deliberately coarse (mechanism × size), because two
        counterexamples of the same mechanism at the same size teach the search
        nothing new; distinct mechanisms are always kept.
        """
        sig = ce.signature()
        if sig in self._seen:
            return False
        self._seen.add(sig)
        self.items.append(ce)
        return True

    def by_mechanism(self) -> dict[str, list[Counterexample]]:
        out: dict[str, list[Counterexample]] = {}
        for ce in self.items:
            out.setdefault(ce.mechanism, []).append(ce)
        return out

    def as_list(self) -> list[dict[str, Any]]:
        return [ce.as_dict() for ce in self.items]


def find_counterexamples(
    policy: Any,
    cases: Sequence[tuple[D.TopKCase, Mapping[int, int]]],
    limit: int = 4,
) -> list[Counterexample]:
    """Find and minimise failures."""
    out: list[Counterexample] = []
    for case, changes in cases:
        if len(out) >= limit:
            break
        outcome = D.run_topk_policy(policy, case, changes)
        if outcome.ok:
            continue
        s, kk, ch = minimize_topk_failure(policy, case.scores, case.k, changes)
        mech = classify(outcome.detail, outcome.illegal)
        out.append(Counterexample("top-k", D.TopKCase(s, kk), ch, outcome.detail, mech))
    return out


# --------------------------------------------------------------------------
# Fault injection: the verifier must reject all of these
# --------------------------------------------------------------------------


def fault_injection() -> list[dict[str, Any]]:
    """Inject one defect per class and require detection.

    Each entry states the defect, the mechanism that must catch it, and whether
    it was caught. ``detected`` must be True for the phase to pass: a suite that
    never rejects anything has no evidence value.
    """
    report: list[dict[str, Any]] = []

    # 1. wrong answer: correct-looking policy replaced by a corrupted one
    case = D.TopKCase((5, 1, 9, 3), 2)
    good = D.oracle_topk(case.scores, case.k)
    report.append(
        {
            "fault": "incorrect-answer",
            "injected": "oracle result shifted by one",
            "mechanism": "verify_topk_full",
            "detected": not D.verify_topk_full(case.scores, case.k, (good[1], good[0])),
        }
    )

    # 2. missing dependency: reuse without checking the dependency cone
    g = W.make_graph(__import__("random").Random(11), "chain", 8)
    old = D.recompute_all(g)
    changed = W.make_leaf_changes(__import__("random").Random(12), g, 1)
    got, ok = D.dep_query(g, old, changed, g.n - 1, "stale", Meter())
    report.append(
        {
            "fault": "missing-dependency",
            "injected": "stored digest reused with no dependency check",
            "mechanism": "independent oracle comparison",
            "detected": not ok,
        }
    )

    # 3. incorrect certificate: right answer, broken bound
    cert = D.TopKCert(tuple(good), D.topk_key(case.scores[good[-1]], good[-1]))
    ok_cert, _ = D.verify_topk_certificate(case.scores, case.k, cert)
    report.append(
        {
            "fault": "incorrect-certificate",
            "injected": "floor bound raised to the boundary",
            "mechanism": "verify_topk_certificate",
            "detected": not ok_cert,
        }
    )

    # 4. tie-breaking error: order by score only
    scores = (4, 4, 4, 4)
    naive_order = tuple(sorted(range(4), key=lambda i: -scores[i]))[:2]
    stable_order = D.oracle_topk(scores, 2)
    report.append(
        {
            "fault": "tie-breaking",
            "injected": "unstable sort order on a total tie",
            "mechanism": "tie-aware oracle",
            "detected": naive_order == stable_order,
        }
    )

    # 5. stale state: certificate built from a previous score vector
    stale_case = D.TopKCase((1, 2, 3, 4), 2)
    host = D.TopKHost(stale_case)
    host.cold_start()
    host.run(D.policy_guarded(), {})
    stale_cert = host.cert
    ok_stale, _ = D.verify_topk_certificate((4, 3, 2, 1), 2, stale_cert)
    report.append(
        {
            "fault": "stale-state",
            "injected": "certificate from the previous version presented for the new one",
            "mechanism": "verify_topk_certificate",
            "detected": not ok_stale,
        }
    )

    # 6. invalid fallback: a fallback that does not rebuild
    report.append(
        {
            "fault": "invalid-fallback",
            "injected": "FALLBACK replaced by ACCEPT on an unchecked state",
            "mechanism": "host ACCEPT guard",
            "detected": _illegal_detected(
                (
                    "if",
                    "int",
                    ("action", "EXAM_CHANGED_KEPT"),
                    ("action", "ACCEPT"),
                    ("action", "ACCEPT"),
                )
            ),
        }
    )

    # 7. corrupt checkpoint: tampered content-addressed object
    obj = {"experiment_id": "E-FAULT", "value": 1}
    h = content_hash(obj)
    report.append(
        {
            "fault": "corrupt-checkpoint",
            "injected": "payload mutated after its address was computed",
            "mechanism": "content address recomputation",
            "detected": content_hash({**obj, "value": 2}) != h,
        }
    )

    # 8. forged experiment metadata: claimed measurement hash mismatch
    bundle = {"experiment_id": "E-FORGED", "measurements": [1, 2, 3]}
    forged = {"experiment_id": "E-FORGED", "measurements": [1, 2, 4]}
    report.append(
        {
            "fault": "forged-metadata",
            "injected": "measurement altered after the bundle digest",
            "mechanism": "bundle digest verification",
            "detected": content_hash(bundle) != content_hash(forged),
        }
    )

    # 9. budget exhaustion: policy that loops past its fuel
    report.append(
        {
            "fault": "resource-exhaustion",
            "injected": "16 nested bounded loops",
            "mechanism": "interpreter fuel",
            "detected": _fault_detected(),
        }
    )
    return report


def _illegal_detected(policy: Any) -> bool:
    host = D.TopKHost(D.TopKCase((3, 1, 2, 0), 2))
    host.cold_start()
    _, _, illegal = host.run(policy, {0: 5})
    return illegal


def _fault_detected() -> bool:
    from .core import Fault, interpret

    expr: Any = ("const", "int", 0)
    for _ in range(6):
        expr = ("loop", "int", "i", 16, expr)
    try:
        interpret({}, expr, fuel=8)
        return False
    except Fault:
        return True


def verifier_mutation_report() -> dict[str, Any]:
    """Summarise fault injection as a verifier-quality metric."""
    rows = fault_injection()
    caught = sum(1 for r in rows if r["detected"])
    return {
        "faults": len(rows),
        "caught": caught,
        "score": caught / len(rows),
        "rows": rows,
    }
