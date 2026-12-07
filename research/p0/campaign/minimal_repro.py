#!/usr/bin/env python3
"""Minimal, harness-independent reproduction of the P0 mode divergence.

Not used by the campaign. It exists so a reviewer can see the counterexample without reading the
harness: record one producer, hit it, then change only the file-creation mask and compare the
restored file's mode with a fresh execution's.

Expected on a correct implementation: both files have the mode the fresh execution produces
(0666 & ~umask). Observed: the restored file keeps the recorded 0644 while the fresh execution
produces 0600 under umask 077.
"""
import json
import os
import pathlib
import resource
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent.parent
TRACEJIT = REPO / "target/release/tracejit"
DRIVER = HERE / "bin" / "p0-driver"
WORK = HERE / "work" / "minimal-repro"
CACHE = HERE / "cache" / "minimal-repro"


def setup(umask):
    def apply():
        os.umask(umask)

    return apply


def invoke(cache, umask):
    return subprocess.run(
        [str(TRACEJIT), "run", "--admission", "always", "--json", "--", str(DRIVER),
         "create_out", "out.txt", "payload"],
        cwd=WORK,
        env={
            "PATH": os.environ["PATH"],
            "TRACEJIT_CACHE_DIR": str(cache),
            "GLIBC_TUNABLES": "glibc.malloc.tcache_count=0",
        },
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=setup(umask),
    )


def mode(path):
    return oct(pathlib.Path(path).stat().st_mode & 0o777)


def main():
    if not TRACEJIT.exists():
        sys.exit(f"build the CLI first: {TRACEJIT} is missing")
    if not DRIVER.exists():
        DRIVER.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        str(HERE / "p0_driver.c"), "-o", str(DRIVER)], check=True)
    shutil.rmtree(WORK, ignore_errors=True)
    shutil.rmtree(CACHE, ignore_errors=True)
    WORK.mkdir(parents=True)
    CACHE.mkdir(parents=True)

    first = json.loads(invoke(CACHE, 0o022).stdout)
    second = json.loads(invoke(CACHE, 0o022).stdout)
    # The recorded observation is now 0644. Change nothing but the umask and delete the output
    # so the next execution must create it, exactly as a fresh run in a clean workspace would.
    (WORK / "out.txt").unlink()
    hit = json.loads(invoke(CACHE, 0o077).stdout)
    restored_mode = mode(WORK / "out.txt")

    (WORK / "out.txt").unlink()
    subprocess.run(
        [str(DRIVER), "create_out", "out.txt", "payload"],
        cwd=WORK,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        preexec_fn=setup(0o077),
    )
    fresh_mode = oct((WORK / "out.txt").stat().st_mode & 0o777)

    print(f"record decision          {first['cache_decision']}")
    print(f"warm decision (umask 022) {second['cache_decision']}  kind={second['kind']}")
    print(f"decision (umask 077)      {hit['cache_decision']}  kind={hit['kind']}")
    print(f"restored mode             {restored_mode}")
    print(f"fresh executed mode       {fresh_mode}")
    print("divergence" if restored_mode != fresh_mode else "no divergence")
    sys.exit(0 if restored_mode != fresh_mode else 1)


if __name__ == "__main__":
    main()
