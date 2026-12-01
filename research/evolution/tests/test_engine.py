"""Tests for the research engine.

Standard library only:

    python3 -m unittest discover -s research/evolution/tests -v

These test the *infrastructure*: the IR's totality and bounds, the oracles and
verifiers, the fail-closed host, minimisation, fault injection, determinism, the
ledger's idempotency and corruption detection, intake validation, the scheduler's
safety interlocks, and the constitution audit. Scientific claims live in the
campaign evidence, not here.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from tj_evolve import constitution as C  # noqa: E402
from tj_evolve import domains as D  # noqa: E402
from tj_evolve import knowledge as K  # noqa: E402
from tj_evolve import learning as L  # noqa: E402
from tj_evolve import ledger as LED  # noqa: E402
from tj_evolve import mathlab as M  # noqa: E402
from tj_evolve import orchestrator as O  # noqa: E402
from tj_evolve import publish as P  # noqa: E402
from tj_evolve import repair as R  # noqa: E402
from tj_evolve import synthesis as S  # noqa: E402
from tj_evolve import verify as V  # noqa: E402
from tj_evolve import workloads as W  # noqa: E402
from tj_evolve.core import (  # noqa: E402
    Fault,
    Meter,
    TypeCheckError,
    canonicalize,
    check,
    content_hash,
    interpret,
    program_hash,
)


class TestIR(unittest.TestCase):
    def test_typecheck_rejects_unbounded_division(self):
        with self.assertRaises(TypeCheckError):
            check(("div", ("const", "int", 4), ("var", "int", "x")), "int")

    def test_typecheck_rejects_unbound_variable(self):
        with self.assertRaises(TypeCheckError):
            check(("var", "int", "nope"), "int")

    def test_loop_bound_is_literal_and_bounded(self):
        with self.assertRaises(TypeCheckError):
            check(("loop", "int", "i", 99, ("const", "int", 0)), "int")

    def test_fuel_exhaustion_is_a_fault(self):
        expr = ("const", "int", 0)
        for _ in range(5):
            expr = ("loop", "int", "i", 16, expr)
        with self.assertRaises(Fault):
            interpret({}, expr, fuel=16)

    def test_canonicalization_is_idempotent(self):
        p = ("if", "int", ("action", "EXAM_CHANGED_KEPT"), ("action", "REBUILD_FULL"), ("action", "ACCEPT"))
        once = canonicalize(p)
        self.assertEqual(canonicalize(once), once)

    def test_commutative_operands_are_sorted(self):
        a = ("and", ("action", "CHECK_FRONTIER"), ("action", "EXAM_CHANGED_KEPT"))
        b = ("and", ("action", "EXAM_CHANGED_KEPT"), ("action", "CHECK_FRONTIER"))
        self.assertEqual(program_hash(a), program_hash(b))

    def test_identity_elimination(self):
        canon = canonicalize(("add", ("const", "int", 0), ("const", "int", 5)))
        self.assertEqual(canon, ("const", "int", 5))

    def test_program_hash_is_stable(self):
        p = D.policy_guarded()
        self.assertEqual(program_hash(p), program_hash(canonicalize(p)))


class TestOraclesAndVerifiers(unittest.TestCase):
    def test_oracle_matches_tie_aware_order(self):
        self.assertEqual(D.oracle_topk((5, 5, 5), 2), (0, 1))
        self.assertEqual(D.oracle_topk((0, 9, 9, 1), 2), (1, 2))

    def test_full_verifier_rejects_wrong_order(self):
        self.assertFalse(D.verify_topk_full((5, 1, 9, 3), 2, (0, 2)))
        self.assertTrue(D.verify_topk_full((5, 1, 9, 3), 2, (2, 0)))

    def test_certificate_verifier_rejects_broken_floor(self):
        scores = (5, 1, 9, 3)
        good = D.TopKCert((2, 0), D.topk_key(3, 3))
        self.assertTrue(D.verify_topk_certificate(scores, 2, good)[0])
        bad = D.TopKCert((2, 0), D.topk_key(5, 0))
        self.assertFalse(D.verify_topk_certificate(scores, 2, bad)[0])

    def test_empty_certificate_is_accepted_for_k_zero(self):
        ok, why = D.verify_topk_certificate((4,), 0, D.TopKCert((), D.topk_key(4, 0)))
        self.assertTrue(ok, why)

    def test_host_refuses_unchecked_accept(self):
        # A policy that runs both mandatory checks is legal even when it is wrong:
        # legality and correctness are separate judgements on purpose.
        host = D.TopKHost(D.TopKCase((3, 1, 2), 2))
        host.cold_start()
        _, _, illegal = host.run(D.policy_repair(), {0: 9})
        self.assertFalse(illegal)
        # A policy that answers without checking is refused by the host, so it can
        # never return a result at all.
        host2 = D.TopKHost(D.TopKCase((3, 1, 2), 2))
        host2.cold_start()
        _, _, illegal2 = host2.run(("action", "ACCEPT"), {0: 9})
        self.assertTrue(illegal2)

    def test_reference_policy_is_exact_on_the_exhaustive_box(self):
        g = D.grade_policy(D.policy_guarded(), W.exhaustive_small_topk(3, 4, 2))
        self.assertTrue(g["ok"], g["first_failure"])

    def test_unsound_repair_has_a_counterexample(self):
        g = D.grade_policy(D.policy_repair(), W.exhaustive_pairs(3, 4, 2))
        self.assertFalse(g["ok"])
        s, k, ch = D.TopKCase((10, 10, 5, 9), 2), 2, {0: 0, 2: 8}
        self.assertFalse(D.run_topk_policy(D.policy_repair(), s, ch).ok)
        self.assertTrue(D.run_topk_policy(D.policy_guarded(), s, ch).ok)

    def test_dependency_strategies_are_exact_except_the_unsound_one(self):
        import random

        g = W.make_graph(random.Random(5), "layered", 24)
        old = D.recompute_all(g)
        changed = W.make_leaf_changes(random.Random(6), g, 2)
        for strat in ("guarded", "naive", "propagate"):
            m = Meter()
            _, ok = D.dep_query(g, old, changed, g.n - 1, strat, m)
            self.assertTrue(ok, strat)
        m = Meter()
        _, ok = D.dep_query(g, old, changed, g.n - 1, "stale", m)
        self.assertFalse(ok)

    def test_dependency_guarded_never_costs_more_than_naive(self):
        import random

        for fam in W.GRAPH_FAMILIES:
            for n in (16, 64):
                g = W.make_graph(random.Random(f"{fam}{n}"), fam, n)
                old = D.recompute_all(g)
                changed = W.make_leaf_changes(random.Random(f"c{fam}{n}"), g, 1)
                mg, mn = Meter(), Meter()
                D.verify_target_guarded(g, old, changed, g.n - 1, mg)
                D.verify_target_naive(g, old, changed, g.n - 1, mn)
                self.assertLessEqual(mg.examinations, mn.examinations, f"{fam}/{n}")


class TestMinimisationAndRepair(unittest.TestCase):
    def test_minimisation_preserves_failure_and_shrinks(self):
        scores, k, changes = V.minimize_topk_failure(
            D.policy_repair(), (10, 10, 5, 9), 2, {0: 0, 2: 8}
        )
        self.assertFalse(D.run_topk_policy(D.policy_repair(), D.TopKCase(scores, k), changes).ok)
        self.assertLessEqual(len(changes), 2)

    def test_repair_operators_produce_a_verified_policy(self):
        ces = V.find_counterexamples(D.policy_repair(), W.exhaustive_pairs(3, 4, 2), limit=1)
        self.assertTrue(ces)
        rec = R.repair(D.policy_repair(), ces, W.exhaustive_small_topk(3, 4, 2), W.exhaustive_small_topk(3, 4, 2))
        self.assertTrue(rec["accepted"])
        chosen = rec["chosen"]
        self.assertEqual(chosen["name"], "fallback-for-repair")

    def test_repair_never_touches_the_oracle(self):
        before = D.oracle_topk((1, 2, 3), 2)
        V.find_counterexamples(D.policy_repair(), W.exhaustive_pairs(3, 4, 2), limit=1)
        self.assertEqual(D.oracle_topk((1, 2, 3), 2), before)


class TestFaultInjection(unittest.TestCase):
    def test_every_injected_fault_is_detected(self):
        report = V.verifier_mutation_report()
        self.assertEqual(report["caught"], report["faults"])
        for row in report["rows"]:
            self.assertTrue(row["detected"], row["fault"])


class TestSynthesis(unittest.TestCase):
    def test_enumeration_produces_many_distinct_programs(self):
        progs = S.enumerate_policies(max_depth=1, max_programs=400)
        self.assertGreater(len(progs), 20)
        hashes = {program_hash(p) for p in progs}
        self.assertEqual(len(hashes), len(progs))

    def test_evolution_is_deterministic_for_a_seed(self):
        cases = W.topk_suite(sizes=((8, 3),), partition="development", per_cell=1, queries=2)
        a = S.evolve(cases, seed=99, budget=12)
        b = S.evolve(cases, seed=99, budget=12)
        self.assertEqual(a.best().hash, b.best().hash)
        self.assertEqual(a.operators, b.operators)

    def test_archive_keeps_only_correct_frontier_members(self):
        arch = S.Archive()
        cases = W.topk_suite(sizes=((8, 3),), partition="development", per_cell=1, queries=2)
        for p in S.enumerate_policies(max_depth=1, max_programs=60):
            arch.offer(S.make_individual(p, [], "t", S.score_policy(p, cases)))
        for ind in arch.frontier():
            self.assertTrue(ind.score.ok)


class TestLearning(unittest.TestCase):
    def test_equal_budgets_and_full_policy_set(self):
        cases = W.topk_suite(sizes=((8, 3),), partition="development", per_cell=1, queries=2)[:20]
        out = L.compare_allocators(cases, seeds=(1, 2), budget=8)
        self.assertEqual(set(out["policies"]), set(L.BANDITS))
        for row in out["policies"].values():
            self.assertEqual(row["paired_vs_uniform"]["wins"] + row["paired_vs_uniform"]["losses"]
                             + row["paired_vs_uniform"]["ties"], 2)

    def test_holm_adjustment_is_monotone_and_bounded(self):
        adj = L.holm({"a": 0.01, "b": 0.04, "c": 0.03})
        self.assertTrue(all(0 <= v <= 1 for v in adj.values()))
        self.assertLessEqual(adj["a"], adj["c"])
        self.assertLessEqual(adj["c"], adj["b"])

    def test_bootstrap_interval_contains_the_mean(self):
        lo, hi = L.bootstrap_ci([1.0, 2.0, 3.0, 4.0, 5.0], seed=3)
        self.assertLessEqual(lo, 3.0)
        self.assertGreaterEqual(hi, 3.0)


class TestLedger(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tj-ledger-"))
        self.ledger = LED.Ledger(self.tmp)

    def tearDown(self):
        self.ledger.close()

    def _bundle(self, eid="E1", decision="VERIFIED"):
        return LED.make_bundle(
            experiment_id=eid,
            domain="top-k",
            candidate=D.policy_guarded(),
            commit="deadbeef",
            seed=7,
            hypothesis_id="A1",
            manifest_hash="m" * 64,
            verification={"ok": True},
            measurements={"score": {"examinations": 1.0}},
            decision=decision,
        )

    def test_ingest_is_idempotent(self):
        self.assertEqual(self.ledger.ingest(self._bundle())["outcome"], "accepted")
        self.assertEqual(self.ledger.ingest(self._bundle())["outcome"], "duplicate")
        self.assertEqual(self.ledger.count(), 1)

    def test_conflicting_content_is_refused_not_overwritten(self):
        self.ledger.ingest(self._bundle())
        other = self._bundle()
        other["decision"] = "REJECTED"
        self.assertEqual(self.ledger.ingest(other)["outcome"], "conflict")
        self.assertEqual(self.ledger.replay("E1")["decision"], "VERIFIED")

    def test_schema_violation_is_rejected(self):
        out = self.ledger.ingest({"experiment_id": "E2"})
        self.assertEqual(out["outcome"], "rejected")

    def test_corruption_is_detected(self):
        self.ledger.ingest(self._bundle())
        path = next((self.tmp / "store" / "objects").rglob("*.json"))
        path.write_text(path.read_text().replace('"VERIFIED"', '"FORGED"'))
        self.assertFalse(self.ledger.audit()["ok"])

    def test_replay_round_trips(self):
        self.ledger.ingest(self._bundle())
        self.assertEqual(self.ledger.replay("E1")["experiment_id"], "E1")


class TestIntake(unittest.TestCase):
    def test_valid_and_invalid_proposals(self):
        good, bad = P.seed_example_proposals()
        domains = ["top-k", "dependency-invalidation"]
        self.assertEqual(P.validate_proposal(good, domains), [])
        self.assertTrue(P.validate_proposal(bad, domains))


class TestConstitution(unittest.TestCase):
    def test_manifest_pins_components_and_audits_clean(self):
        m = C.write_manifest()
        self.assertEqual(len(m["protected"]), 5)
        self.assertTrue(C.audit()["ok"])

    def test_manifest_is_deterministic(self):
        self.assertEqual(C.manifest()["integrity"], C.manifest()["integrity"])


class TestOrchestrator(unittest.TestCase):
    def test_pause_short_circuits_cycles(self):
        tmp = Path(tempfile.mkdtemp(prefix="tj-orch-"))
        coord = O.Coordinator(tmp, profile="local-research")
        calls = {"n": 0}

        def task(ctx):
            calls["n"] += 1
            return {}

        table = {"discover": O.TaskSpec("discover", task, 1, 10)}
        coord.pause("test")
        self.assertTrue(coord.cycle(table)["paused"])
        self.assertEqual(calls["n"], 0)
        coord.resume()
        coord.cycle(table)
        self.assertEqual(calls["n"], 1)

    def test_budget_exhaustion_prevents_dispatch(self):
        tmp = Path(tempfile.mkdtemp(prefix="tj-orch2-"))
        coord = O.Coordinator(tmp, profile="ci-smoke")
        coord.ctx.compute["used_seconds"] = 10 ** 9
        table = {"discover": O.TaskSpec("discover", lambda c: {}, 1, 10)}
        out = coord.cycle(table)
        self.assertEqual(out["executed"], [])

    def test_stale_lease_is_reclaimed(self):
        tmp = Path(tempfile.mkdtemp(prefix="tj-orch3-"))
        coord = O.Coordinator(tmp, profile="local-research")
        self.assertTrue(coord.acquire("discover"))
        self.assertFalse(coord.acquire("discover"))
        body = json.loads((coord.lease_dir / "discover.lease.json").read_text())
        # Phase 16 leases carry an explicit heartbeat timestamp; zero both names so the
        # test keeps testing staleness rather than which field the reader prefers.
        body["at"] = 0
        body["heartbeat_at"] = 0
        body["started_at"] = 0
        (coord.lease_dir / "discover.lease.json").write_text(json.dumps(body))
        self.assertIn("discover", coord.reclaim_stale_leases(ttl=1))
        self.assertTrue(coord.acquire("discover"))

    def test_circuit_breaker_suspends_a_failing_task(self):
        tmp = Path(tempfile.mkdtemp(prefix="tj-orch4-"))
        coord = O.Coordinator(tmp, profile="local-research")

        def boom(ctx):
            raise RuntimeError("boom")

        table = {"discover": O.TaskSpec("discover", boom, 1, 10)}
        for _ in range(3):
            coord.cycle(table)
        out = coord.cycle(table)
        self.assertIn("discover", out["suspended"])
        self.assertEqual(out["executed"], [])


class TestDeterminism(unittest.TestCase):
    def test_session_measurements_are_reproducible(self):
        a = M.session_topk(64, 3, 2, 8, "uniform", 1234)
        b = M.session_topk(64, 3, 2, 8, "uniform", 1234)
        self.assertEqual(a, b)

    def test_manifest_digest_is_stable(self):
        cases = W.topk_suite(sizes=((8, 3),), partition="development", per_cell=1, queries=1)
        self.assertEqual(W.manifest(cases, "x")["digest"], W.manifest(cases, "x")["digest"])

    def test_knowledge_generation_is_deterministic(self):
        a = K.build()
        b = K.build()
        self.assertEqual(a, b)


class TestRaisedByThisPhase(unittest.TestCase):
    """Regressions for defects found by running the pipeline, not by reading it."""

    def test_k_zero_and_k_n_are_handled(self):
        for case, changes in [
            (D.TopKCase((5, 3), 0), {}),
            (D.TopKCase((5, 3), 2), {0: 1}),
            (D.TopKCase((), 0), {}),
        ]:
            self.assertTrue(D.run_topk_policy(D.policy_guarded(), case, changes).ok)

    def test_metamorphic_relation_is_tie_equivariant(self):
        # Relabelling must preserve the selected *score multiset*, not the ids,
        # because the tie order is by id.
        reg = W.topk_suite(sizes=((8, 3),), partition="development", per_cell=1, queries=2)
        self.assertEqual(V.stage_metamorphic(D.policy_guarded(), reg).status, "pass")

    def test_distinct_actions_are_not_behaviourally_identical(self):
        codes = {
            S._probe_act(False, False, False)(name)
            for name in ("ACCEPT", "REBUILD_FULL", "REPAIR_BOUNDARY", "FALLBACK")
        }
        self.assertEqual(len(codes), 4)


if __name__ == "__main__":
    unittest.main()
