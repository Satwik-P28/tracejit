"""Restricted native translation of typed top-k policies.

Only the same bounded, whitelisted IR accepted by Python codegen is translated.
The native function cannot read files, start processes, or fabricate host facts.
Its sole external capability is the caller-supplied action callback.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
from pathlib import Path

from .core import check

ACTION_IDS = {
    name: i for i, name in enumerate(sorted({
        "EXAM_CHANGED_KEPT", "EXAM_CHANGED_UNKEPT", "CHECK_FRONTIER",
        "EXPAND_FRONTIER", "REPAIR_BOUNDARY", "REBUILD_FULL", "RECOMPUTE",
        "ACCEPT", "FALLBACK",
    }))
}
NAMES = {value: name for name, value in ACTION_IDS.items()}
CALLBACK = ctypes.CFUNCTYPE(ctypes.c_int64, ctypes.c_uint32)


def rust_expression(node):
    tag = node[0]
    if tag == "action" and node[1] in ACTION_IDS:
        return f"act({ACTION_IDS[node[1]]}u32)"
    if tag == "const" and node[1] in ("bool", "int") and type(node[2]) in (bool, int):
        value = int(node[2])
        if -(1 << 63) <= value < (1 << 63):
            return f"{value}i64" if value != -(1 << 63) else "i64::MIN"
    if tag == "if":
        c, a, b = (rust_expression(x) for x in node[2:5])
        return f"if ({c}) != 0 {{ {a} }} else {{ {b} }}"
    if tag == "not":
        return f"((({rust_expression(node[1])}) == 0) as i64)"
    if tag in ("and", "or"):
        a, b = (rust_expression(x) for x in node[1:3])
        op = "&&" if tag == "and" else "||"
        return f"((({a}) != 0 {op} ({b}) != 0) as i64)"
    raise ValueError(f"unsupported native codegen node: {tag}")


def source(policy):
    check(policy, "int")
    expr = rust_expression(policy)
    return (
        "// Generated from typed TraceJIT research IR. No production promotion.\n"
        "#[no_mangle]\n"
        'pub extern "C" fn decide(act: extern "C" fn(u32) -> i64) -> i64 {\n'
        f"    {expr}\n"
        "}\n"
    )


def compile_policy(policy, directory: Path):
    code = source(policy)
    path = directory / "candidate.rs"
    library = directory / "libcandidate.so"
    path.write_text(code)
    subprocess.run(
        ["rustc", "--edition=2021", "--crate-type=cdylib", "-C", "opt-level=2",
         "-o", str(library), str(path)],
        check=True, timeout=30, capture_output=True, env=dict(os.environ),
    )
    lib = ctypes.CDLL(str(library))
    fun = lib.decide
    fun.argtypes = [CALLBACK]
    fun.restype = ctypes.c_int64

    def decide(act):
        errors = []
        @CALLBACK
        def callback(action_id):
            if errors:
                return 0
            try:
                return int(act(NAMES[action_id]))
            except Exception as exc:
                errors.append(exc)
                return 0
        result = fun(callback)
        if errors:
            raise errors[0]
        return result

    return code, decide
