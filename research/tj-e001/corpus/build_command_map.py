"""Build the frozen command-to-fixture map for TJ-E001 revision 1.3.0.

The auto-derived candidate is only a starting point. Every specification whose
command has a non-obvious read, write, created directory or literal argument is
listed in OVERRIDES below. The resulting ``command-map.json`` is frozen data;
``validate.py`` checks the population and the input manifest against it and
never rewrites it.

Run from the study root:

    python3 corpus/build_command_map.py
"""

import json
import shlex
from pathlib import Path

from validate import freeze_argv

HERE = Path(__file__).resolve().parent
STUDY_ROOT = HERE.parent
OUT = HERE / "command-map.json"

# id -> program / reads / writes / creates_dirs / arguments.
# Missing keys are taken from the auto-derived candidate.
OVERRIDES = {
    "E001-012": {"program": "sh"},
    "E001-021": {"writes": ["dst-tree"]},
    "E001-034": {"reads": ["fix.patch", "src-tree/main.c"], "writes": []},
    "E001-035": {"reads": ["build"]},
    "E001-040": {
        "program": "sh",
        "reads": ["data/real.txt"],
        "writes": ["out/alias.txt"],
        "creates_dirs": ["out"],
        "arguments": ["../data/real.txt"],
    },
    "E001-041": {"writes": ["lines.txt.gz"]},
    "E001-042": {"writes": ["blob.bin.gz"]},
    "E001-045": {"writes": ["blob.bin.bz2"]},
    "E001-048": {"writes": ["blob.bin.xz"]},
    "E001-049": {"writes": ["blob.bin.xz"]},
    "E001-050": {"writes": ["blob.bin.xz"]},
    "E001-051": {"writes": ["blob.bin.xz"]},
    "E001-057": {"writes": ["blob.bin"]},
    "E001-058": {"writes": ["blob.bin"]},
    "E001-059": {"writes": ["blob.bin"]},
    "E001-060": {"program": "sh", "reads": ["blob.bin"], "writes": ["roundtrip.bin"]},
    "E001-062": {"writes": ["bundle.tar.gz"]},
    "E001-063": {"reads": ["bundle.tar"]},
    "E001-064": {"reads": ["bundle.tar"], "writes": []},
    "E001-067": {"reads": ["bundle.zip"], "writes": []},
    "E001-069": {"reads": ["zlib-1.3.1.tar.gz"], "writes": []},
    "E001-070": {"writes": ["bundle.tar.xz"]},
    "E001-072": {"reads": ["bundle.zip"], "writes": []},
    "E001-073": {"reads": ["bundle.tar.gz"]},
    "E001-075": {"reads": ["bundle.zip"], "writes": []},
    "E001-078": {"reads": ["bundle.tar"], "writes": ["a.txt"]},
    "E001-079": {"reads": ["bundle.zip"], "writes": [], "arguments": ["a.txt"]},
    "E001-080": {"program": "sh", "reads": ["src-tree"], "writes": []},
    "E001-101": {"reads": ["small.c", "small.h"]},
    "E001-103": {"reads": ["main.c", "notes.h"]},
    "E001-104": {"reads": ["small.c", "small.h"]},
    "E001-105": {"reads": ["small.c", "small.h"]},
    "E001-106": {"reads": ["main.c", "include/notes.h"]},
    "E001-110": {"reads": ["small.c", "small.h"]},
    "E001-112": {"reads": ["small.c", "small.h"]},
    "E001-113": {"reads": ["small.c", "small.h"]},
    "E001-114": {"reads": ["small.c", "small.h"]},
    "E001-115": {"reads": ["main.c", "util.c"], "writes": ["main.o", "util.o"]},
    "E001-116": {"reads": ["small.c", "small.h"]},
    "E001-117": {"reads": ["small.c", "small.h"]},
    "E001-119": {"reads": ["small.c", "small.h"]},
    "E001-123": {"reads": ["libutil.a"], "writes": ["main.o", "util.o"]},
    "E001-137": {"reads": ["libutil.a"], "writes": [], "arguments": ["util.o"]},
    "E001-141": {"reads": ["Makefile", "main.c", "util.c"],
                 "writes": ["app", "main.o", "util.o", "libutil.a"],
                 "arguments": ["build"]},
    "E001-142": {"reads": ["Makefile"], "writes": []},
    "E001-143": {"reads": ["Makefile", "main.c", "util.c"],
                 "writes": ["app", "main.o", "util.o", "libutil.a"]},
    "E001-144": {"reads": ["Makefile", "main.c", "util.c"],
                 "writes": ["app", "main.o", "util.o", "libutil.a"],
                 "arguments": ["build"]},
    "E001-145": {"reads": ["Makefile"], "writes": [], "arguments": ["build"]},
    "E001-146": {"reads": ["Makefile", "main.c", "util.c"],
                 "writes": ["app", "main.o", "util.o", "libutil.a"],
                 "arguments": ["build"]},
    "E001-147": {"reads": ["Makefile", "main.c", "util.c"],
                 "writes": ["dst/usr/local/bin/app"], "creates_dirs": ["dst/usr/local/bin"]},
    "E001-148": {"reads": ["Makefile", "main.c", "util.c"],
                 "writes": ["app", "main.o", "util.o", "libutil.a"]},
    "E001-149": {"reads": ["subdir/Makefile"], "writes": [], "arguments": ["build"]},
    "E001-150": {"reads": ["alt.mk"], "writes": [], "arguments": ["build"]},
    "E001-151": {"reads": ["Makefile", "main.c", "util.c"],
                 "writes": ["app", "main.o", "util.o", "libutil.a"]},
    "E001-152": {"reads": ["Makefile", "main.c", "util.c"],
                 "writes": ["app", "main.o", "util.o", "libutil.a"],
                 "arguments": ["build"]},
    "E001-153": {"reads": ["Makefile"], "writes": [], "arguments": ["build"]},
    "E001-154": {"reads": ["Makefile", "util.c"], "writes": ["util.o"]},
    "E001-155": {"reads": ["Makefile", "main.c", "util.c"],
                 "writes": ["main.o", "util.o", "libutil.a"]},
    "E001-156": {"reads": ["Makefile", "main.c", "util.c"],
                 "writes": ["app", "main.o", "util.o", "libutil.a"],
                 "arguments": ["build"]},
    "E001-157": {"reads": ["Makefile", "main.c", "util.c"],
                 "writes": ["app", "main.o", "util.o", "libutil.a"],
                 "arguments": ["build"]},
    "E001-158": {"reads": ["Makefile", "main.c", "util.c"],
                 "writes": ["app", "main.o", "util.o", "libutil.a"]},
    "E001-159": {"reads": ["Makefile", "main.c", "util.c"],
                 "writes": ["app", "main.o", "util.o", "libutil.a", "dist.tar"]},
    "E001-160": {"reads": ["Makefile", "tests.sh"], "writes": []},
    "E001-161": {"reads": ["modules/module.py"], "writes": ["modules/__pycache__"]},
    "E001-162": {"reads": ["pkg"], "writes": ["pkg/__pycache__"]},
    "E001-167": {"reads": ["tests"], "writes": ["tests/__pycache__"]},
    "E001-176": {"reads": ["pkg"], "writes": ["pkg/__pycache__"]},
    "E001-188": {"reads": ["sums.txt", "blob0.bin", "blob1.bin", "blob2.bin"]},
    "E001-193": {"reads": ["fix.patch", "src-tree/main.c"], "writes": []},
    "E001-195": {"program": "sh", "reads": ["src-tree"]},
    "E001-197": {"reads": ["sums.md5", "blob0.bin", "blob1.bin", "blob2.bin"]},
    "E001-200": {"program": "sh", "reads": ["blob0.bin", "blob1.bin", "blob2.bin"],
                 "writes": ["sums.out"]},
}


def candidate(population: dict, manifest: dict) -> dict:
    def key(spec):
        declared = spec["input"]
        return "%s|%s|%s" % (
            declared["shape"],
            json.dumps(declared.get("params", {}), sort_keys=True, separators=(",", ":")),
            json.dumps(sorted(declared.get("dirs", ())), separators=(",", ":")),
        )

    def tokens_of(command):
        top = shlex.split(command, posix=True)
        if top[:2] == ["sh", "-c"] and len(top) > 2:
            return top, shlex.split(top[2], posix=True)
        return top, top

    def looks(token):
        if not token or token.startswith("-"):
            return False
        if any(ch in token for ch in "*?[]$(){}|;&=<>@%'\" "):
            return False
        if token.startswith(("s/", "y/")) or token == ".":
            return False
        return token.endswith((
            ".c", ".h", ".o", ".a", ".so", ".i", ".s", ".txt", ".json", ".csv",
            ".bin", ".gz", ".bz2", ".xz", ".tar", ".zip", ".py", ".js", ".mk",
            ".out", ".debug", ".pyz", ".keep",
        )) or "/" in token or token in {
            "Makefile", "app", "copy", "dst", "src-tree", "build", "extracted", "out",
            "out2", "pkg", "tests", "modules", "src-tree/link",
        }

    commands = {}
    for spec in population["specs"]:
        record = manifest["shapes"][key(spec)]
        provided = {entry["path"] for entry in record["files"]} | {
            entry["path"].rsplit("/", 1)[-1] for entry in record["files"]
        }
        top, inner = tokens_of(spec["command"])
        program = top[0] if top else ""
        reads, writes, arguments = [], [], []
        index = 1
        while index < len(inner):
            token = inner[index]
            if token in (">", ">>"):
                if index + 1 < len(inner):
                    writes.append(inner[index + 1])
                index += 2
                continue
            if token == "-o" and index + 1 < len(inner):
                writes.append(inner[index + 1])
                index += 2
                continue
            if looks(token):
                if token in provided:
                    reads.append(token)
                else:
                    writes.append(token)
            index += 1
        commands[spec["id"]] = {
            "id": spec["id"],
            "program": program,
            "shell": freeze_argv(spec["command"])[0],
            "argv": freeze_argv(spec["command"])[1],
            "reads": sorted(set(reads)),
            "writes": sorted(set(writes) - set(reads)),
            "creates_dirs": [],
            "arguments": sorted(set(arguments)),
        }
    return commands


def main() -> None:
    population = json.loads((STUDY_ROOT / "population.json").read_text())
    manifest = json.loads((HERE / "input-manifest.json").read_text())
    commands = candidate(population, manifest)
    for spec_id, override in OVERRIDES.items():
        commands[spec_id].update(override)
    OUT.write_text(json.dumps(
        {"study": "TJ-E001", "revision": "1.3.3",
         "note": ("Frozen command-to-fixture map. Every path-like token in every registered "
                  "command is a declared read, write or literal argument; every read is "
                  "provided by the specification's frozen input. Each entry also freezes the "
                  "explicit argument vector and whether an explicit shell interprets the "
                  "registered command. Shell interpretation is decided by a quote-aware "
                  "scanner: only an actual operator outside quotes, an active expansion or "
                  "glob, or an explicit `sh -c` requests a shell."),
         "commands": commands},
        indent=2) + "\n")
    print("wrote", OUT, len(commands), "commands")


if __name__ == "__main__":
    main()
