"""Registered executable correctness controls for TJ-E001 revision 1.3.1.

Review item E001-B9. The controls are separate from the 20 economic pilot
specifications. They use their own synthetic fixture, their own commands and
their own cache roots. A control execution is never added to the economic
sample.

Four controls are frozen:

``forced_hit_readonly``
    A read-only command must reuse on its second invocation, and the reused
    observation must equal the native reference.

``forced_hit_output``
    A command that creates an output file must reuse on its second invocation;
    the restored output must equal the native reference byte for byte.

``forced_miss_read``
    After the first invocation, a registered dependency (``lines.txt``) is
    mutated. The second invocation must not reuse, and its output must equal a
    native run on the mutated input.

``forced_miss_output``
    The same dependency mutation for the output-producing command. Restoring a
    stale output would be an incorrect hit, so reuse must not survive.

Every control records the actual reuse flag, the recomputed oracle state and the
observed dependency that it mutated. A control is not executable in revision
1.3.1 until a reviewed guard-instrumentation procedure exists, because the
controlled path needs the nine measured components.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

from . import oracle
from .adapter import ProductionAdapter, native_argv

FIXTURE_SHAPE = "text_lines"
FIXTURE_PARAMS = {"seed": 991, "lines": 64, "width": 6}
FIXTURE_DIRS: tuple = ()


@dataclass(frozen=True)
class ControlSpec:
    kind: str
    name: str
    command: str
    mutates: tuple
    output: Optional[str] = None


CONTROLS = (
    ControlSpec("forced_hit_readonly", "read-only repeat",
                "sed -n '1,10p' lines.txt", ()),
    ControlSpec("forced_hit_output", "output-producing repeat",
                "sed 's/a/b/g' lines.txt > output.txt", (), "output.txt"),
    ControlSpec("forced_miss_read", "mutated read dependency",
                "sed -n '1,10p' lines.txt", ("lines.txt",)),
    ControlSpec("forced_miss_output", "mutated output dependency",
                "sed 's/a/b/g' lines.txt > output.txt", ("lines.txt",), "output.txt"),
)


class ControlError(RuntimeError):
    """A control cannot be evaluated as registered."""


def _build_fixture(root: Path) -> None:
    import sys

    from .registry import STUDY_ROOT
    corpus = str(STUDY_ROOT / "corpus")
    if corpus not in sys.path:
        sys.path.insert(0, corpus)
    import generators

    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    generators.build(FIXTURE_SHAPE, FIXTURE_PARAMS, root, FIXTURE_DIRS)


def _mutate(root: Path, paths) -> None:
    for relative in paths:
        target = root / relative
        if not target.is_file():
            raise ControlError("mutated dependency is not in the fixture: %s" % relative)
        data = target.read_bytes()
        target.write_bytes(data + b"mutation\n")


def _observe(root: Path, result) -> oracle.Observation:
    observation = oracle.capture_tree(root)
    observation.stdout = result.stdout
    observation.stderr = result.stderr
    observation.exit_status = result.exit_status
    return observation


def _run_native(invoker, command: str, *, cwd: Path, env: Mapping[str, str], timeout_s: float):
    return invoker.run(native_argv(command), cwd=str(cwd), env=env, timeout_s=timeout_s)


def evaluate_controls(*, invoker, adapter: ProductionAdapter, work_root, environment,
                      base_env: Mapping[str, str], timeout_s: float) -> list:
    """Run every registered control. Returns plain recorded results."""
    root = Path(work_root)
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    results = []
    for control in CONTROLS:
        directory = root / control.kind
        _build_fixture(directory)
        cache = root / ("cache-%s" % control.kind)
        cache.mkdir()
        env = dict(base_env)
        env["TRACEJIT_CACHE_DIR"] = str(cache)
        env["LC_ALL"] = "C"
        env["LANG"] = "C"
        env["TZ"] = "UTC"
        env["TRACEJIT_ADMISSION"] = "always"

        first = adapter.run(control.command, cwd=str(directory), env=env,
                            timeout_s=timeout_s)
        first_report = first.report or adapter.parse_report(first.stdout)
        if first_report.reused:
            raise ControlError("control %s reused on its cold first invocation"
                               % control.kind)

        if control.mutates:
            _mutate(directory, control.mutates)
            reference_dir = root / ("native-%s" % control.kind)
            oracle.restore_tree(directory, reference_dir)
            reference_prestate = oracle.capture_tree(reference_dir)
            reference_result = _run_native(invoker, control.command, cwd=reference_dir,
                                           env=env, timeout_s=timeout_s)
            reference = _observe(reference_dir, reference_result)
        else:
            reference_dir = directory
            reference_prestate = oracle.capture_tree(directory)
            reference_result = _run_native(invoker, control.command, cwd=reference_dir,
                                           env=env, timeout_s=timeout_s)
            reference = _observe(reference_dir, reference_result)

        prestate = oracle.capture_tree(directory)
        delivered = adapter.run(control.command, cwd=str(directory), env=env,
                                timeout_s=timeout_s)
        report = delivered.report or adapter.parse_report(delivered.stdout)
        observation = _observe(directory, delivered)

        comparison = oracle.compare(
            reference, observation,
            fresh_prestate=reference_prestate,
            reuse_prestate=prestate,
        )
        if control.kind.startswith("forced_miss"):
            expected_reuse = False
            reason = ("dependency mutation prevented reuse"
                      if not report.reused else "reuse survived a dependency mutation")
        else:
            expected_reuse = True
            reason = ("known-positive control reused" if report.reused
                      else "known-positive control did not reuse")
        if report.reused != expected_reuse:
            ok = False
        elif comparison.status != oracle.PASS:
            ok = False
            reason = "%s; observation %s: %s" % (
                reason, comparison.status, "; ".join(comparison.mismatches))
        else:
            ok = True
        results.append({
            "kind": control.kind,
            "name": control.name,
            "reused": report.reused,
            "oracle": comparison.status,
            "mutated": list(control.mutates),
            "observed_dependencies": ["lines.txt"],
            "ok": ok,
            "reason": reason,
        })
    return results
