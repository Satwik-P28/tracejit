"""``tracejit-evolve`` — the command interface.

Every command prints a human summary by default and a single JSON object with
``--json``, so a scheduler or an external supervisor can consume it without
parsing prose.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Sequence

from . import constitution as C
from . import knowledge as K
from . import orchestrator as O
from . import publish as P
from .core import canonical_json, content_hash
from .engine import ResearchEngine, build_suites, _tupleize
from .ledger import Ledger, LedgerError

ROOT = Path(__file__).resolve().parent.parent


def _root(arg: str | None) -> Path:
    return Path(arg).resolve() if arg else ROOT


def _emit(obj: dict[str, Any], as_json: bool, lines: Sequence[str] = ()) -> int:
    if as_json:
        print(canonical_json(obj))
    else:
        for line in lines:
            print(line)
        if not lines:
            print(json.dumps(obj, indent=2, sort_keys=True))
    return 0 if obj.get("ok", True) else 1


def cmd_doctor(args) -> int:
    root = _root(args.root)
    checks: dict[str, Any] = {}
    checks["python"] = {"version": sys.version.split()[0], "ok": sys.version_info >= (3, 12)}
    checks["git"] = {"present": shutil.which("git") is not None}
    checks["cargo"] = {"present": shutil.which("cargo") is not None,
                       "note": "absent here, so no Rust build or engine test is claimed"}
    checks["smt"] = {"present": shutil.which("z3") is not None, "note": "absent: symbolic stage is blocked, not faked"}
    checks["network"] = {"assumed_offline": True, "note": "the engine makes no network calls by construction"}
    checks["workspace"] = {"root": str(root), "writable": os.access(root, os.W_OK)}
    checks["ledger"] = {"present": (root / "ledger" / "evidence.sqlite").exists()}
    checks["paused"] = (root / "state" / "PAUSE").exists()
    checks["constitution"] = C.audit()
    checks["ok"] = all(
        [checks["python"]["ok"], checks["workspace"]["writable"], checks["constitution"]["ok"]]
    )
    lines = [
        "tracejit-evolve doctor",
        f"  python      {checks['python']['version']} {'ok' if checks['python']['ok'] else 'TOO OLD'}",
        f"  git         {'present' if checks['git']['present'] else 'absent'}",
        f"  cargo       {'present' if checks['cargo']['present'] else 'absent (no Rust claims)'}",
        f"  solver      {'present' if checks['smt']['present'] else 'absent (stage 8 blocked)'}",
        f"  workspace   {root}",
        f"  constitution {'ok' if checks['constitution']['ok'] else 'VIOLATED'}",
        f"  paused      {checks['paused']}",
    ]
    return _emit(checks, args.json, lines)


def cmd_inventory(args) -> int:
    hashes = K.build()
    out = {"ok": True, "files": hashes, "count": len(hashes)}
    lines = ["tracejit-evolve inventory", f"  wrote {len(hashes)} knowledge files under {K.KNOWLEDGE}"]
    for name in sorted(hashes):
        lines.append(f"    {name}  {hashes[name][:12]}")
    return _emit(out, args.json, lines)


def cmd_init(args) -> int:
    root = _root(args.root)
    for sub in ("state", "ledger", "reports", "knowledge", "intake/pending", "intake/accepted",
                "intake/rejected", "intake/completed", "evidence/campaign", "constitution"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    m = C.write_manifest()
    P.ensure_intake()
    ledger = Ledger(root / "ledger")
    count = ledger.count()
    ledger.close()
    out = {"ok": True, "protected": len(m["protected"]), "experiments": count, "root": str(root)}
    return _emit(out, args.json, [
        "tracejit-evolve init",
        f"  protected components pinned: {len(m['protected'])}",
        f"  experiments already recorded: {count}",
    ])


def cmd_status(args) -> int:
    root = _root(args.root)
    path = root / "state" / "latest.md"
    if path.exists():
        body = path.read_text()
        if args.json:
            latest = json.loads((root / "state" / "latest.json").read_text())
            return _emit({"ok": True, "state": latest}, True)
        print(body)
        return 0
    engine_state = root / "state" / "engine_state.json"
    if engine_state.exists():
        st = json.loads(engine_state.read_text())
        out = {"ok": True, "engine_state_keys": sorted(st), "experiments": len(st.get("experiments", []))}
        return _emit(out, args.json, [
            "tracejit-evolve status",
            f"  experiments: {out['experiments']}",
            f"  keys: {', '.join(out['engine_state_keys'])}",
            "  no published state yet; run `report`",
        ])
    return _emit({"ok": False, "reason": "not initialised"}, args.json,
                 ["tracejit-evolve status", "  not initialised; run `init`"])


def _engine(args) -> ResearchEngine:
    root = _root(args.root)
    commit = os.environ.get("TRACEJIT_COMMIT") or _git_head(root)
    branch = os.environ.get("TRACEJIT_BRANCH") or _git_branch(root)
    fraction = min(1.0, max(0.2, (args.budget_seconds or 60) / 60.0))
    return ResearchEngine(root, commit=commit, branch=branch, profile=args.profile, fraction=fraction)


def _git_head(root: Path) -> str:
    try:
        import subprocess

        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(root), capture_output=True, text=True, check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def _git_branch(root: Path) -> str:
    try:
        import subprocess

        return subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(root), capture_output=True, text=True, check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def cmd_search(args) -> int:
    eng = _engine(args)
    try:
        out = eng.discover(None)
    finally:
        eng.close()
    out["ok"] = bool(out.get("best_ok"))
    out["domain"] = args.domain
    out["seed"] = args.seed
    out["budget_seconds"] = args.budget_seconds
    lines = [
        f"tracejit-evolve search --domain {args.domain} --seed {args.seed}",
        f"  enumerated         {out['enumerated']}",
        f"  archive cells      {out['archive_cells']}",
        f"  best hash          {out['best_hash']}",
        f"  best correct       {out['best_ok']}",
        f"  best examinations  {out['best_examinations']}",
    ]
    return _emit(out, args.json, lines)


def cmd_verify(args) -> int:
    eng = _engine(args)
    try:
        out = eng.verify(None)
    finally:
        eng.close()
    out["ok"] = bool(out.get("eligible"))
    return _emit(out, args.json, [
        "tracejit-evolve verify",
        f"  stages run     {out.get('stages')}",
        f"  failed stage   {out.get('failed_stage')}",
        f"  eligible       {out.get('eligible')}",
        f"  holdout uses   {out.get('holdout_exposures')}",
    ])


def cmd_repair(args) -> int:
    eng = _engine(args)
    try:
        out = eng.repair(None)
    finally:
        eng.close()
    out["ok"] = bool(out.get("verified"))
    return _emit(out, args.json, [
        "tracejit-evolve repair",
        f"  counterexamples {out.get('counterexamples')}",
        f"  proposals       {out.get('proposals')}",
        f"  accepted        {out.get('accepted')}",
        f"  verified        {out.get('verified')}",
    ])


def cmd_benchmark(args) -> int:
    eng = _engine(args)
    try:
        out = eng.benchmark(None)
    finally:
        eng.close()
    out["ok"] = True
    return _emit(out, args.json, [
        "tracejit-evolve benchmark",
        f"  sessions  {out['sessions']}",
        f"  baselines {out['baselines']}",
        f"  dependency examinations: {out['dependency_examinations']}",
    ])


def cmd_learn(args) -> int:
    eng = _engine(args)
    try:
        out = eng.learn(None)
    finally:
        eng.close()
    out["ok"] = True
    return _emit(out, args.json, [f"tracejit-evolve learn: {json.dumps(out, sort_keys=True)}"])


def cmd_reproduce(args) -> int:
    root = _root(args.root)
    ledger = Ledger(root / "ledger")
    try:
        ids = [args.experiment] if args.experiment else [
            r[0] for r in ledger._conn.execute("SELECT experiment_id FROM experiments ORDER BY created_ns").fetchall()
        ]
        if not ids:
            return _emit({"ok": False, "reason": "no experiments recorded"}, args.json,
                         ["tracejit-evolve reproduce: nothing recorded yet"])
        eid = ids[-1]
        bundle = ledger.replay(eid)
        suites = build_suites()
        from . import domains as D, workloads as W
        from .core import content_hash

        policy = _tupleize(bundle["candidate_representation"]["canonical"])
        g = D.grade_policy(policy, suites.holdout)
        recorded = bundle["raw_measurements"].get("score", {})
        agree = abs(g["mean_examinations"] - float(recorded.get("examinations", g["mean_examinations"]))) < 1e-9
        out = {
            "ok": bool(agree and g["ok"]),
            "experiment_id": eid,
            "replayed_correct": g["ok"],
            "recorded_examinations": recorded.get("examinations"),
            "replayed_examinations": g["mean_examinations"],
            "agrees": agree,
            "bundle_hash": content_hash(bundle),
            "manifest": W.manifest(suites.holdout, "holdout")["digest"],
        }
        return _emit(out, args.json, [
            "tracejit-evolve reproduce",
            f"  experiment        {eid}",
            f"  replayed correct  {g['ok']}",
            f"  agrees with record {agree}",
            f"  bundle hash       {out['bundle_hash'][:16]}",
        ])
    except LedgerError as exc:
        return _emit({"ok": False, "reason": str(exc)}, args.json, [f"tracejit-evolve reproduce: {exc}"])
    finally:
        ledger.close()


def cmd_ingest(args) -> int:
    root = _root(args.root)
    ledger = Ledger(root / "ledger")
    try:
        bundle = json.loads(Path(args.bundle).read_text())
        out = ledger.ingest(bundle)
        out["ok"] = out["outcome"] in ("accepted", "duplicate")
        return _emit(out, args.json, [f"tracejit-evolve ingest: {out['outcome']} ({out.get('experiment_id')})"])
    finally:
        ledger.close()


def cmd_report(args) -> int:
    eng = _engine(args)
    try:
        out = eng.report(None)
    finally:
        eng.close()
    out["ok"] = True
    return _emit(out, args.json, [
        "tracejit-evolve report",
        f"  reports written {out['reports']}",
        f"  state generated {out['state_generated_at']}",
    ])


def cmd_checkpoint(args) -> int:
    root = _root(args.root)
    dest = root / "evidence" / "checkpoints"
    dest.mkdir(parents=True, exist_ok=True)
    stamps = {}
    for rel in ("state/engine_state.json", "state/latest.json", "state/latest.md"):
        src = root / rel
        if src.exists():
            body = src.read_bytes()
            h = __import__("hashlib").sha256(body).hexdigest()
            out = dest / f"{h[:16]}.json"
            shutil.copyfile(src, out)
            stamps[rel] = h
    out = {"ok": True, "checkpointed": stamps}
    return _emit(out, args.json, [f"tracejit-evolve checkpoint: {len(stamps)} files pinned"])


def cmd_recover(args) -> int:
    root = _root(args.root)
    ledger = Ledger(root / "ledger")
    try:
        rec = ledger.recover()
        audit = ledger.audit()
    finally:
        ledger.close()
    coord = O.Coordinator(root)
    stale = coord.reclaim_stale_leases(ttl=args.ttl)
    out = {"ok": audit["ok"], "ledger": rec, "ledger_audit": audit, "stale_leases_reclaimed": stale}
    return _emit(out, args.json, [
        "tracejit-evolve recover",
        f"  temp files removed     {rec['temp_files_removed']}",
        f"  interrupted ingests    {len(rec['interrupted_ingests'])}",
        f"  stale leases reclaimed {len(stale)}",
        f"  ledger audit           {'ok' if audit['ok'] else 'FAILED'}",
    ])


def cmd_audit(args) -> int:
    root = _root(args.root)
    ledger = Ledger(root / "ledger")
    try:
        audit = ledger.audit()
        logs = ledger.log()
    finally:
        ledger.close()
    cons = C.audit()
    from . import verify as V

    faults = V.verifier_mutation_report()
    out = {
        "ok": audit["ok"] and cons["ok"] and faults["caught"] == faults["faults"],
        "ledger": audit,
        "constitution": cons,
        "verifier_faults": {"faults": faults["faults"], "caught": faults["caught"], "score": faults["score"]},
        "ingest_log": logs[-20:],
    }
    return _emit(out, args.json, [
        "tracejit-evolve audit",
        f"  constitution     {'ok' if cons['ok'] else 'VIOLATED'}",
        f"  ledger           {'ok' if audit['ok'] else 'FAILED'} ({audit['experiments']} experiments)",
        f"  verifier faults  {faults['caught']}/{faults['faults']} detected",
    ])


def cmd_pause(args) -> int:
    root = _root(args.root)
    coord = O.Coordinator(root)
    out = coord.pause(args.reason) if not args.resume else coord.resume()
    out["ok"] = True
    return _emit(out, args.json, [f"tracejit-evolve {'resume' if args.resume else 'pause'}: {out}"])


def cmd_run(args) -> int:
    root = _root(args.root)
    eng = _engine(args)
    coord = O.Coordinator(root, profile=args.profile, commit=eng.commit, branch=eng.branch)
    table = eng.task_table()
    cycles = []
    try:
        for _ in range(args.cycles):
            res = coord.cycle(table)
            cycles.append(res)
    finally:
        eng.close()
    out = {"ok": True, "cycles": len(cycles), "profile": args.profile, "results": cycles}
    return _emit(out, args.json, [
        f"tracejit-evolve run --profile {args.profile} --cycles {args.cycles}",
        *[
            f"  tick {c['tick']}: executed {[e['task'] for e in c['executed']]} skipped {len(c['skipped'])}"
            for c in cycles
        ],
    ])


def cmd_phase16(args) -> int:
    """Run the Phase 16 campaigns through the CLI."""
    root = _root(args.root)
    sys.path.insert(0, str(root.parent))
    import campaigns16

    argv = ["--root", str(root), "--campaign", args.campaign]
    if getattr(args, "binary", None):
        argv += ["--binary", args.binary]
    if args.json:
        argv.append("--json")
    return campaigns16.main(argv)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tracejit-evolve", description="TraceJIT autonomous research engine")
    p.add_argument("--root", default=None, help="research engine root (default: research/evolution)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    sub = p.add_subparsers(dest="command", required=True)

    def engine_args(sp: argparse.ArgumentParser) -> argparse.ArgumentParser:
        sp.add_argument("--profile", default="local-research", choices=list(O.PROFILES))
        sp.add_argument("--budget-seconds", type=int, default=60)
        return sp

    sub.add_parser("doctor").set_defaults(func=cmd_doctor)
    sub.add_parser("inventory").set_defaults(func=cmd_inventory)
    sub.add_parser("init").set_defaults(func=cmd_init)
    sub.add_parser("status").set_defaults(func=cmd_status)
    sub.add_parser("audit").set_defaults(func=cmd_audit)
    sub.add_parser("checkpoint").set_defaults(func=cmd_checkpoint)
    for name, fn in (("verify", cmd_verify), ("repair", cmd_repair), ("benchmark", cmd_benchmark),
                     ("learn", cmd_learn), ("report", cmd_report)):
        sp = sub.add_parser(name)
        engine_args(sp)
        sp.set_defaults(func=fn)

    s = engine_args(sub.add_parser("search"))
    s.add_argument("--domain", default="top-k", choices=["top-k", "dependency-invalidation"])
    s.add_argument("--seed", type=int, default=42)
    s.set_defaults(func=cmd_search)

    r = sub.add_parser("reproduce")
    r.add_argument("--experiment", default=None)
    r.set_defaults(func=cmd_reproduce)

    i = sub.add_parser("ingest")
    i.add_argument("--bundle", required=True)
    i.set_defaults(func=cmd_ingest)

    rec = sub.add_parser("recover")
    rec.add_argument("--ttl", type=float, default=900.0)
    rec.set_defaults(func=cmd_recover)

    pa = sub.add_parser("pause")
    pa.add_argument("--reason", default="manual")
    pa.add_argument("--resume", action="store_true")
    pa.set_defaults(func=cmd_pause)

    ph = sub.add_parser("phase16", help="run the Phase 16 campaigns A-G")
    ph.add_argument("--campaign", default="all", choices=["all", "A", "B", "C", "D", "E", "F", "G"])
    ph.add_argument("--binary", default=None, help="built tracejit binary for Campaign E")
    ph.set_defaults(func=cmd_phase16)

    run = sub.add_parser("run")
    run.add_argument("--profile", default="local-research", choices=list(O.PROFILES))
    run.add_argument("--cycles", type=int, default=3)
    run.add_argument("--budget-seconds", type=int, default=60)
    run.set_defaults(func=cmd_run)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not hasattr(args, "profile"):
        args.profile = "local-research"
    if not hasattr(args, "budget_seconds"):
        args.budget_seconds = 60
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
