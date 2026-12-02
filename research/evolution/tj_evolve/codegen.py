"""Bounded source synthesis from a typed candidate, never from arbitrary text.

The host still owns correctness, actions and all cache semantics. The generated
module is an experimental artifact, not a production TraceJIT patch. Unsupported
IR operations are reported instead of silently translated.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from . import domains as D
from . import native_codegen as NC
from .core import check, program_hash, interpret

TOPK_ACTIONS = {
    "EXAM_CHANGED_KEPT", "EXAM_CHANGED_UNKEPT", "CHECK_FRONTIER",
    "EXPAND_FRONTIER", "REPAIR_BOUNDARY", "REBUILD_FULL", "RECOMPUTE",
    "ACCEPT", "FALLBACK",
}


class Unsupported(ValueError):
    pass


def expression(node):
    tag = node[0]
    if tag == "action" and node[1] in TOPK_ACTIONS:
        return "act(" + repr(node[1]) + ")"
    if tag == "const" and node[1] in ("bool", "int") and type(node[2]) in (bool, int):
        return repr(node[2])
    if tag == "if":
        return "(" + expression(node[3]) + " if " + expression(node[2]) + " else " + expression(node[4]) + ")"
    if tag == "not":
        return "(not " + expression(node[1]) + ")"
    if tag in ("and", "or"):
        # Match the interpreter's short-circuit evaluation and Boolean result.
        a, b = expression(node[1]), expression(node[2])
        return "((" + a + " != 0) " + tag + " (" + b + " != 0))"
    raise Unsupported(f"unsupported codegen node: {tag}")


def source(policy):
    check(policy, "int")
    return "# Generated from typed TraceJIT research IR.\ndef decide(act):\n    return " + expression(policy) + "\n"


def compile_policy(policy):
    code = source(policy)
    scope = {"__builtins__": {}}
    exec(compile(code, "<typed-research-policy>", "exec"), scope)
    return code, scope["decide"]


def export_verified(policy, candidate_hash, directory: Path, cases):
    if program_hash(policy) != candidate_hash:
        raise ValueError("candidate identity mismatch")
    try:
        code, decide = compile_policy(policy)
    except Unsupported as exc:
        return {"status": "unsupported", "reason": str(exc), "hash": candidate_hash}
    checked = 0
    with tempfile.TemporaryDirectory(prefix="tj-native-policy-") as tmp:
        try:
            rust, native = NC.compile_policy(policy, Path(tmp))
        except Exception as exc:
            return {"status": "failed", "hash": candidate_hash, "checked": 0,
                    "reason": f"native compile: {type(exc).__name__}: {exc}"}
        for case, changes in cases:
            # Three independent host instances, identical initial observations.
            hosts = [D.TopKHost(case) for _ in range(3)]
            for host in hosts:
                host.cold_start()
                host._changes = dict(changes)
                host._kept_bad = host._unkept_bad = None
            actions = [[], [], []]

            def wrap(host, trace):
                def act(name):
                    value = host._act(name)
                    trace.append((name, value))
                    return value
                return act

            try:
                expected, _ = interpret({"__act__": wrap(hosts[0], actions[0]),
                                         "changes": len(changes), "k": hosts[0].k,
                                         "n": case.n}, policy, fuel=4096)
                actual = decide(wrap(hosts[1], actions[1]))
                compiled = native(wrap(hosts[2], actions[2]))
            except Exception as exc:
                return {"status": "failed", "hash": candidate_hash, "checked": checked,
                        "reason": type(exc).__name__ + ": " + str(exc)}
            if (expected != actual or expected != compiled
                    or actions[0] != actions[1] or actions[0] != actions[2]
                    or any(h.cert != hosts[0].cert or h.meter.as_dict() != hosts[0].meter.as_dict()
                           for h in hosts[1:])
                    or any(not D.verify_topk_full(case.scores, case.k, h.cert.ids)
                           or not D.verify_topk_certificate(case.scores, case.k, h.cert)[0]
                           for h in hosts)):
                return {"status": "failed", "hash": candidate_hash, "checked": checked,
                        "reason": "interpreter/Python/Rust or independent oracle disagreement"}
            checked += 1
    if checked == 0:
        raise ValueError("empty differential suite")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ("policy_" + candidate_hash + ".py")
    native_path = directory / ("policy_" + candidate_hash + ".rs")
    path.write_text(code)
    native_path.write_text(rust)
    result = {"status": "passed", "hash": candidate_hash, "checked": checked,
              "source": path.name, "rust_source": native_path.name, "native_checked": checked,
              "scope": "experimental Python and compiled Rust decision policies; no production promotion"}
    (directory / ("policy_" + candidate_hash + ".json")).write_text(json.dumps(result, indent=2) + "\n")
    return result
