"""Content addressing, cost metering, and the restricted algorithm IR.

The IR is the only format a synthesized candidate may take. It is a small,
total, side-effect-free expression language over *domain primitives*. There is
no I/O primitive, no reflection, no import, no string concatenation and no
facility for creating processes, so an IR program cannot escape the verifier.

Three properties are enforced structurally rather than by convention:

* **Totality.** Every operator is defined on all values of its input types.
  ``nth``/``head`` on a short list return a documented sentinel; division is
  restricted at type-check time to a non-zero constant divisor. Iteration is
  bounded by a literal constant no larger than ``MAX_LOOP``.
* **Determinism.** Evaluation depends only on the bound environment; there is
  no clock, randomness or global state.
* **Boundedness.** The interpreter carries a fuel counter. A program that
  exhausts its fuel raises ``Fault`` and the candidate is rejected; it can
  never hang the search.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator, Mapping, Sequence

MAX_LOOP = 16
MAX_NODES = 96
DEFAULT_FUEL = 4096


# --------------------------------------------------------------------------
# Content addressing
# --------------------------------------------------------------------------


def canonical_json(obj: Any) -> str:
    """Stable serialization: sorted keys, no whitespace, no float ambiguity."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def content_hash(obj: Any) -> str:
    """32-byte content address.

    TraceJIT's Rust side uses BLAKE3. This environment has no ``blake3``
    module and no network, so the research engine uses BLAKE2b-256 and says so
    everywhere a hash appears in evidence. Both are 256-bit collision-resistant
    digests; the choice is disclosed rather than hidden.
    """
    h = hashlib.blake2b(canonical_json(obj).encode("utf-8"), digest_size=32)
    return h.hexdigest()


def short(h: str) -> str:
    return h[:12]


# --------------------------------------------------------------------------
# Cost metering
# --------------------------------------------------------------------------


@dataclass
class Meter:
    """Deterministic operation counters.

    The primary metric in this phase is ``examinations``: one examination is
    one read of a stored element that the algorithm did not already hold. That
    is the quantity that dominates cost in the workloads of interest (cache
    miss, disk seek, remote fetch) and, unlike wall time, it is exactly
    reproducible, so it can be used inside a search loop without noise.

    ``comparisons`` and ``writes`` are secondary and always reported.
    """

    examinations: int = 0
    comparisons: int = 0
    writes: int = 0
    steps: int = 0

    def exam(self, n: int = 1) -> None:
        self.examinations += n

    def cmp(self, n: int = 1) -> None:
        self.comparisons += n

    def write(self, n: int = 1) -> None:
        self.writes += n

    def as_dict(self) -> dict[str, int]:
        return {
            "examinations": self.examinations,
            "comparisons": self.comparisons,
            "writes": self.writes,
            "steps": self.steps,
        }

    def merge(self, other: "Meter") -> None:
        self.examinations += other.examinations
        self.comparisons += other.comparisons
        self.writes += other.writes
        self.steps += other.steps

    def copy(self) -> "Meter":
        return Meter(self.examinations, self.comparisons, self.writes, self.steps)


class Fault(Exception):
    """Raised on an execution bound violation. Always a candidate rejection."""


# --------------------------------------------------------------------------
# IR
# --------------------------------------------------------------------------

#: Types. ``opt`` is a nullable int (sentinel-carrying), needed because every
#: total operator must have a defined result.
T_INT = "int"
T_BOOL = "bool"
T_LIST = "list"
T_SET = "set"
TYPES = (T_INT, T_BOOL, T_LIST, T_SET)

#: Arithmetic/relational operators with an operand type signature.
BINARY = {
    "add": (T_INT, T_INT, T_INT),
    "sub": (T_INT, T_INT, T_INT),
    "mul": (T_INT, T_INT, T_INT),
    "div": (T_INT, T_INT, T_INT),
    "min": (T_INT, T_INT, T_INT),
    "max": (T_INT, T_INT, T_INT),
    "lt": (T_INT, T_INT, T_BOOL),
    "le": (T_INT, T_INT, T_BOOL),
    "gt": (T_INT, T_INT, T_BOOL),
    "ge": (T_INT, T_INT, T_BOOL),
    "eq": (T_INT, T_INT, T_BOOL),
}

COMMUTATIVE = {"add", "mul", "min", "max", "eq", "and", "or", "union", "inter"}

#: Operators that return a closed-form identity element / absorbing element.
IDENTITY = {
    "add": 0,
    "mul": 1,
    "sub_right": 0,
    "and": True,
    "or": False,
}

SET_OPS = ("union", "inter", "diff")


def node_count(expr: Any) -> int:
    if not isinstance(expr, tuple):
        return 1
    return 1 + sum(node_count(c) for c in expr[1:] if isinstance(c, (tuple,)))


def free_vars(expr: Any) -> set[str]:
    out: set[str] = set()

    def walk(e: Any, bound: set[str]) -> None:
        if not isinstance(e, tuple):
            return
        tag = e[0]
        if tag == "var":
            if e[2] not in bound:
                out.add(e[2])
        elif tag == "let":
            walk(e[3], bound)
            walk(e[4], bound | {e[2]})
        elif tag == "loop":
            walk(e[4], bound | {e[2]})
        else:
            for c in e[1:]:
                if isinstance(c, tuple):
                    walk(c, bound)

    walk(expr, set())
    return out


class TypeCheckError(Exception):
    pass


def type_of(expr: Any, env: Mapping[str, str]) -> str:
    """Static type of an IR node, or raise ``TypeCheckError``."""
    if not isinstance(expr, tuple):
        raise TypeCheckError(f"not an IR node: {expr!r}")
    tag = expr[0]
    if tag == "const":
        if expr[1] not in TYPES:
            raise TypeCheckError(f"bad const type {expr[1]!r}")
        return expr[1]
    if tag == "var":
        if expr[2] not in env:
            raise TypeCheckError(f"unbound variable {expr[2]!r}")
        return env[expr[2]]
    if tag == "let":
        _, t, name, value, body = expr
        if type_of(value, env) != t:
            raise TypeCheckError(f"let {name}: declared {t}, got {type_of(value, env)}")
        return type_of(body, {**env, name: t})
    if tag == "loop":
        _, t, name, count, body = expr
        if not isinstance(count, int) or isinstance(count, bool) or not (0 <= count <= MAX_LOOP):
            raise TypeCheckError(f"loop bound must be a literal in 0..{MAX_LOOP}")
        if type_of(body, {**env, name: T_INT}) != t:
            raise TypeCheckError("loop body type mismatch")
        return t
    if tag == "if":
        _, t, cond, then, els = expr
        if type_of(cond, env) != T_BOOL:
            raise TypeCheckError("if condition is not bool")
        if type_of(then, env) != t or type_of(els, env) != t:
            raise TypeCheckError("if branches disagree with declared type")
        return t
    if tag in ("and", "or"):
        if type_of(expr[1], env) != T_BOOL or type_of(expr[2], env) != T_BOOL:
            raise TypeCheckError(f"{tag} operands must be bool")
        return T_BOOL
    if tag == "not":
        if type_of(expr[1], env) != T_BOOL:
            raise TypeCheckError("not operand must be bool")
        return T_BOOL
    if tag in BINARY:
        lhs, rhs, result = BINARY[tag]
        if type_of(expr[1], env) != lhs or type_of(expr[2], env) != rhs:
            raise TypeCheckError(f"{tag} operand types")
        if tag == "div":
            d = expr[2]
            # Division is total only for a non-zero literal divisor.
            if not (isinstance(d, tuple) and d[0] == "const" and d[1] == T_INT and d[2] != 0):
                raise TypeCheckError("div requires a non-zero literal divisor")
        return result
    if tag == "len":
        if type_of(expr[1], env) != T_LIST:
            raise TypeCheckError("len operand")
        return T_INT
    if tag == "size":
        if type_of(expr[1], env) != T_SET:
            raise TypeCheckError("size operand")
        return T_INT
    if tag == "member":
        if type_of(expr[1], env) != T_SET or type_of(expr[2], env) != T_INT:
            raise TypeCheckError("member operands")
        return T_BOOL
    if tag == "contains":
        if type_of(expr[1], env) != T_LIST or type_of(expr[2], env) != T_INT:
            raise TypeCheckError("contains operands")
        return T_BOOL
    if tag == "nth":
        if type_of(expr[1], env) != T_LIST or type_of(expr[2], env) != T_INT:
            raise TypeCheckError("nth operands")
        return T_INT
    if tag == "head":
        if type_of(expr[1], env) != T_LIST:
            raise TypeCheckError("head operand")
        return T_INT
    if tag == "take":
        if type_of(expr[1], env) != T_LIST or type_of(expr[2], env) != T_INT:
            raise TypeCheckError("take operands")
        return T_LIST
    if tag in SET_OPS:
        if type_of(expr[1], env) != T_SET or type_of(expr[2], env) != T_SET:
            raise TypeCheckError(f"{tag} operands")
        return T_SET
    if tag == "empty_set":
        return T_SET
    if tag == "empty_list":
        return T_LIST
    if tag == "action":
        if expr[1] not in ACTIONS:
            raise TypeCheckError(f"unknown action {expr[1]!r}")
        return ACTIONS[expr[1]]
    raise TypeCheckError(f"unknown IR node {tag!r}")


#: Primitive actions. A candidate *decides*; the host *acts*. Actions return
#: observations, never results, so no candidate can fabricate an answer.
#: name -> return type
ACTIONS: dict[str, str] = {
    # Predicates (T_BOOL) observe; commands (T_INT) transition. A policy is a
    # T_INT program whose conditions are predicate subexpressions, so a policy
    # can never treat an observation as a result.
    # --- domain A (dynamic top-k) ---
    "EXAM_CHANGED_KEPT": T_BOOL,       # does a changed kept id leave the top-k?
    "EXAM_CHANGED_UNKEPT": T_BOOL,     # does a changed unkept id enter the top-k?
    "CHECK_FRONTIER": T_BOOL,          # is the stored floor bound still exact?
    "EXPAND_FRONTIER": T_INT,          # grow the shadow set, returns new size
    "REPAIR_BOUNDARY": T_INT,          # local swap repair, returns moves
    "REBUILD_FULL": T_INT,             # full recompute, returns examinations
    "RECOMPUTE": T_INT,                # alias kept explicit for baselines
    "ACCEPT": T_INT,                   # emit the stored result (host-guarded)
    "FALLBACK": T_INT,                 # refuse and recompute from scratch
    # --- domain D (dependency invalidation) ---
    "CHECK_SUMMARY": T_BOOL,           # O(1) subtree summary check
    "EXPAND_TO_LEAVES": T_INT,         # descend to exact per-input checks
    "CHECK_DIRECT_INPUTS": T_BOOL,     # exact check of one node's inputs
    "MARK_DIRTY": T_INT,               # propagate dirtiness, returns nodes
    "EARLY_CUTOFF": T_BOOL,            # stop when a recomputed digest matches
    "VALIDATE_WORKLIST": T_INT,        # drain the invalidation frontier
}


def check(expr: Any, expected: str | None = None, env: Mapping[str, str] | None = None) -> str:
    """Type-check a program and enforce the structural size bound."""
    env = dict(env or {})
    if node_count(expr) > MAX_NODES:
        raise TypeCheckError(f"program has {node_count(expr)} nodes > {MAX_NODES}")
    t = type_of(expr, env)
    if expected is not None and t != expected:
        raise TypeCheckError(f"expected {expected}, program is {t}")
    return t


# --------------------------------------------------------------------------
# Canonicalization
# --------------------------------------------------------------------------


def _const(t: str, v: Any) -> tuple:
    return ("const", t, v)


def _truth(expr: tuple) -> bool | None:
    if expr[0] == "const" and expr[1] == T_BOOL:
        return bool(expr[2])
    return None


def _const_int(expr: tuple) -> int | None:
    if expr[0] == "const" and expr[1] == T_INT:
        return int(expr[2])
    return None


def has_action(expr: Any) -> bool:
    """Host actions observe and mutate state; their order and count are semantic."""
    return isinstance(expr, tuple) and (
        expr[0] == "action" or any(has_action(c) for c in expr[1:] if isinstance(c, tuple))
    )


def canonicalize(expr: Any) -> Any:
    """Map equivalent programs to one syntactic normal form.

    For pure expressions, rules are local and terminating (not fuel-equivalent): constant folding, identity and
    absorbing elimination, double-negation removal, branch elimination on a
    literal condition, unused-let removal, and operand sorting for the declared
    commutative operators. Anything not covered keeps its structure, so a failed
    canonicalization can only *miss* an equivalence, never create a false one.
    """
    if not isinstance(expr, tuple):
        return expr
    # Preserve the entire ordered effectful program, including fuel behavior.
    # Algebraic identities for pure expressions do not apply to host actions.
    if has_action(expr):
        return expr
    tag = expr[0]

    if tag in ("const", "var", "action", "empty_set", "empty_list"):
        return expr

    if tag == "let":
        _, t, name, value, body = expr
        value = canonicalize(value)
        body = canonicalize(body)
        if name not in free_vars(body):
            return body
        return ("let", t, name, value, body)

    if tag == "loop":
        _, t, name, count, body = expr
        if count == 0:
            return _const(t, 0 if t == T_INT else (False if t == T_BOOL else ([] if t == T_LIST else [])))
        return ("loop", t, name, count, canonicalize(body))

    if tag == "if":
        _, t, cond, then, els = expr
        cond, then, els = canonicalize(cond), canonicalize(then), canonicalize(els)
        tr = _truth(cond)
        if tr is True:
            return then
        if tr is False:
            return els
        if then == els:
            return then
        return ("if", t, cond, then, els)

    if tag == "not":
        inner = canonicalize(expr[1])
        if inner[0] == "not":
            return inner[1]
        return ("not", inner)

    if tag in ("and", "or"):
        a, b = canonicalize(expr[1]), canonicalize(expr[2])
        ta, tb = _truth(a), _truth(b)
        absorbing, identity = (False, True) if tag == "and" else (True, False)
        if ta == absorbing or tb == absorbing:
            return _const(T_BOOL, absorbing)
        if ta == identity:
            return b
        if tb == identity:
            return a
        if a == b:
            return a
        return (tag,) + tuple(sorted((a, b), key=repr))

    if tag in BINARY:
        a, b = canonicalize(expr[1]), canonicalize(expr[2])
        ca, cb = _const_int(a), _const_int(b)
        if ca is not None and cb is not None and tag != "div":
            if tag == "add":
                return _const(T_INT, ca + cb)
            if tag == "sub":
                return _const(T_INT, ca - cb)
            if tag == "mul":
                return _const(T_INT, ca * cb)
            if tag == "min":
                return _const(T_INT, min(ca, cb))
            if tag == "max":
                return _const(T_INT, max(ca, cb))
            if tag == "lt":
                return _const(T_BOOL, ca < cb)
            if tag == "le":
                return _const(T_BOOL, ca <= cb)
            if tag == "gt":
                return _const(T_BOOL, ca > cb)
            if tag == "ge":
                return _const(T_BOOL, ca >= cb)
            if tag == "eq":
                return _const(T_BOOL, ca == cb)
        if ca is not None and cb is not None and tag == "div" and cb != 0:
            return _const(T_INT, int(ca / cb))
        if tag == "add" and cb == 0:
            return a
        if tag == "add" and ca == 0:
            return b
        if tag == "mul" and cb == 1:
            return a
        if tag == "mul" and ca == 1:
            return b
        if tag == "sub" and cb == 0:
            return a
        if tag == "sub" and a == b:
            return _const(T_INT, 0)
        if tag in COMMUTATIVE:
            return (tag,) + tuple(sorted((a, b), key=repr))
        return (tag, a, b)

    if tag in ("len", "size", "head", "not"):
        return (tag, canonicalize(expr[1]))

    if tag in ("member", "contains", "nth", "take"):
        return (tag, canonicalize(expr[1]), canonicalize(expr[2]))

    if tag in SET_OPS:
        a, b = canonicalize(expr[1]), canonicalize(expr[2])
        if a == ("empty_set",) and tag == "union":
            return b
        if b == ("empty_set",) and tag in ("union", "diff"):
            return a
        if a == b:
            return a if tag in ("union", "inter") else ("empty_set",)
        if tag in ("union", "inter"):
            return (tag,) + tuple(sorted((a, b), key=repr))
        return (tag, a, b)

    raise TypeCheckError(f"cannot canonicalize {tag!r}")


def program_hash(expr: Any) -> str:
    return content_hash({"ir": "tj-ir/1", "canonical": canonicalize(expr)})


# --------------------------------------------------------------------------
# Interpreter
# --------------------------------------------------------------------------

#: Sentinel returned by total but partial-looking operators.
SENTINEL = -1
EMPTY_INT = -1


def interpret(env: Mapping[str, Any], expr: Any, fuel: int = DEFAULT_FUEL) -> tuple[Any, int]:
    """Evaluate an IR program. Returns ``(value, fuel_used)``.

    Raises ``Fault`` when fuel is exhausted or a bound is exceeded. Every
    terminal action is resolved by ``env['__act__']``, which the host supplies;
    the interpreter therefore cannot manufacture facts.
    """
    used = [0]

    def spend(n: int = 1) -> None:
        used[0] += n
        if used[0] > fuel:
            raise Fault("fuel exhausted")

    def ev(e: Any, scope: dict[str, Any]) -> Any:
        spend()
        tag = e[0]
        if tag == "const":
            return e[2]
        if tag == "var":
            return scope[e[2]]
        if tag == "let":
            v = ev(e[3], scope)
            return ev(e[4], {**scope, e[2]: v})
        if tag == "loop":
            _, t, name, count, body = e
            last: Any = 0 if t == T_INT else (False if t == T_BOOL else [])
            if count > MAX_LOOP:
                raise Fault("loop bound exceeded")
            for i in range(count):
                last = ev(body, {**scope, name: i})
            return last
        if tag == "if":
            return ev(e[3], scope) if ev(e[2], scope) else ev(e[4], scope)
        if tag == "and":
            return bool(ev(e[1], scope)) and bool(ev(e[2], scope))
        if tag == "or":
            return bool(ev(e[1], scope)) or bool(ev(e[2], scope))
        if tag == "not":
            return not ev(e[1], scope)
        if tag in BINARY:
            a, b = ev(e[1], scope), ev(e[2], scope)
            if tag == "add":
                return a + b
            if tag == "sub":
                return a - b
            if tag == "mul":
                return a * b
            if tag == "div":
                return int(a / b) if b != 0 else 0
            if tag == "min":
                return min(a, b)
            if tag == "max":
                return max(a, b)
            if tag == "lt":
                return a < b
            if tag == "le":
                return a <= b
            if tag == "gt":
                return a > b
            if tag == "ge":
                return a >= b
            if tag == "eq":
                return a == b
        if tag == "len":
            return len(ev(e[1], scope))
        if tag == "size":
            return len(ev(e[1], scope))
        if tag == "member":
            return ev(e[2], scope) in ev(e[1], scope)
        if tag == "contains":
            return ev(e[2], scope) in ev(e[1], scope)
        if tag == "nth":
            lst, i = ev(e[1], scope), ev(e[2], scope)
            return lst[i] if 0 <= i < len(lst) else SENTINEL
        if tag == "head":
            lst = ev(e[1], scope)
            return lst[0] if lst else SENTINEL
        if tag == "take":
            lst, i = ev(e[1], scope), ev(e[2], scope)
            return list(lst[: max(0, i)])
        if tag == "empty_set":
            return frozenset()
        if tag == "empty_list":
            return []
        if tag in SET_OPS:
            a, b = ev(e[1], scope), ev(e[2], scope)
            a, b = frozenset(a), frozenset(b)
            if tag == "union":
                return a | b
            if tag == "inter":
                return a & b
            return a - b
        if tag == "action":
            act = scope.get("__act__")
            if act is None:
                raise Fault("no action resolver bound")
            return act(e[1])
        raise Fault(f"unknown node {tag!r}")

    return ev(expr, dict(env)), used[0]


# --------------------------------------------------------------------------
# Behavioral equivalence
# --------------------------------------------------------------------------


def behavior_signature(expr: Any, probes: Iterable[Mapping[str, Any]]) -> str:
    """Signature over a fixed probe suite.

    Two programs with the same signature agree on every probe. That is a
    *necessary* condition for equivalence, not a proof, so the archive records
    it as a deduplication key and never as a correctness claim.
    """
    outs: list[str] = []
    for probe in probes:
        try:
            value, _ = interpret(probe, expr, fuel=256)
            outs.append(canonical_json({"ok": value if not isinstance(value, frozenset) else sorted(value)}))
        except Fault as exc:
            outs.append(f"fault:{exc}")
        except Exception as exc:  # noqa: BLE001 - recorded, never re-raised
            outs.append(f"error:{type(exc).__name__}")
    return content_hash(outs)


# --------------------------------------------------------------------------
# Small helpers used across modules
# --------------------------------------------------------------------------


def median(xs: Sequence[float]) -> float:
    if not xs:
        raise ValueError("median of empty sequence")
    s = sorted(xs)
    n = len(s)
    return float(s[n // 2]) if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def quantile(xs: Sequence[float], q: float) -> float:
    if not xs:
        raise ValueError("quantile of empty sequence")
    s = sorted(xs)
    if len(s) == 1:
        return float(s[0])
    pos = q * (len(s) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    frac = pos - lo
    return float(s[lo] * (1 - frac) + s[hi] * frac)


def iter_actions(expr: Any) -> Iterator[str]:
    if not isinstance(expr, tuple):
        return
    if expr[0] == "action":
        yield expr[1]
        return
    for c in expr[1:]:
        if isinstance(c, tuple):
            yield from iter_actions(c)
