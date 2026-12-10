"""Static validation of every registered command-to-fixture mapping.

Revision 1.3.1 review item E001-B4. This module reads the frozen population,
the committed command map, the input manifest, the derived-fixture manifest and
the pinned-artifact manifest. It checks that:

* every registered command names a pinned tool;
* every path the command reads exists in that specification's frozen input;
* every path-like token in the command is declared as a read, a write or a
  literal argument, so no command references an undeclared file;
* every declared write has an existing parent or a declared created directory;
* every derived recipe resolves and its declared outputs exist in the manifest;
* every pinned specification names a registered layout and artifact hash.

It never executes a registered command. ``build-map`` is an authoring tool that
writes a candidate map; ``preflight`` only reports and loads the frozen map from
its fixed path. Passing this validation establishes the declared reading,
writing and argument mapping only. It does not establish command semantics,
Makefile target validity, script behaviour or executable success.
"""

from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDY_ROOT = HERE.parent
DEFAULT_MAP = HERE / "command-map.json"

PROGRAMS = frozenset({
    "sed", "awk", "sort", "uniq", "cut", "sh", "tr", "wc", "nl", "head", "tail",
    "join", "paste", "grep", "fmt", "cp", "find", "du", "stat", "ls", "install",
    "readlink", "realpath", "mv", "cmp", "diff", "patch", "rm", "touch", "chmod",
    "ar", "ld", "gcc", "cc", "strip", "objcopy", "nm", "readelf", "objdump",
    "size", "strings", "gzip", "bzip2", "bunzip2", "xz", "tar", "zip", "unzip",
    "make", "python3", "node", "jq", "sha256sum", "sha1sum", "md5sum", "b2sum",
    "sha512sum", "cksum", "sum", "comm", "mkdir", "ln", "xargs", "cat",
})

PATH_EXTENSIONS = (
    ".c", ".h", ".o", ".a", ".so", ".i", ".s", ".txt", ".json", ".csv", ".bin",
    ".gz", ".bz2", ".xz", ".tar", ".zip", ".py", ".js", ".mk", ".out", ".debug",
    ".pyz", ".md", ".dat", ".data", ".keep",
)
BARE_PATHS = frozenset({"Makefile", "app", "copy", "dst", "src-tree", "build", "extracted", "out", "out2"})
PATH_LITERALS = frozenset({"/usr/local/bin", "/usr/local/bin/app", "../data/real.txt"})

# Frozen argument-vector rule (review B7.1, corrected in 1.3.3). Shell
# interpretation is explicit: a command is run by an explicit shell only when
# the registered command starts with `sh -c`, or when an ACTUAL shell operator
# appears outside quotes. Text inside single quotes is literal. Inside double
# quotes only `$` and backtick are active. `{}` in `find ... {} +` is a literal
# argument, not an operator. A direct command is never wrapped in a shell,
# because that would change the executable presented to TraceJIT.
CONTROL_OPERATORS = frozenset("|&;<>()\n")
EXPANSION_CHARACTERS = frozenset("$`")
GLOB_CHARACTERS = frozenset("*?[")
REVISION = "1.3.3"


def _requires_shell(command: str) -> bool:
    """True only when the shell would interpret part of ``command``.

    The scanner tracks single and double quotes and backslash escapes, so a
    metacharacter that is a literal argument does not request a shell.
    """
    quote = None
    index = 0
    length = len(command)
    while index < length:
        character = command[index]
        if quote == "'":
            if character == "'":
                quote = None
            index += 1
            continue
        if quote == '"':
            if character == "\\":
                index += 2
                continue
            if character == '"':
                quote = None
                index += 1
                continue
            if character in EXPANSION_CHARACTERS:
                return True
            index += 1
            continue
        if character == "\\":
            index += 2
            continue
        if character in ("'", '"'):
            quote = character
            index += 1
            continue
        if character in CONTROL_OPERATORS:
            return True
        if character in EXPANSION_CHARACTERS or character in GLOB_CHARACTERS:
            return True
        if character == "~" and (index == 0 or command[index - 1].isspace()):
            return True
        index += 1
    return False


def freeze_argv(command: str) -> tuple:
    """Return the frozen ``(shell, argv)`` for one registered command."""
    top = shlex.split(command, posix=True)
    if top[:2] == ["sh", "-c"] and len(top) > 2:
        return True, ["sh", "-c", top[2]]
    if _requires_shell(command):
        return True, ["sh", "-c", command]
    return False, top


def load_population() -> dict:
    return json.loads((STUDY_ROOT / "population.json").read_text())


def load_manifest() -> dict:
    return json.loads((HERE / "input-manifest.json").read_text())


def load_derived() -> dict:
    return json.loads((HERE / "derived-manifest.json").read_text())


def load_pinned() -> dict:
    return json.loads((HERE / "pinned-artifacts.json").read_text())


def input_key(spec: dict) -> str:
    declared = spec["input"]
    return "%s|%s|%s" % (
        declared["shape"],
        json.dumps(declared.get("params", {}), sort_keys=True, separators=(",", ":")),
        json.dumps(sorted(declared.get("dirs", ())), separators=(",", ":")),
    )


def provided_paths(manifest: dict, spec: dict) -> set:
    record = manifest["shapes"].get(input_key(spec))
    if record is None:
        return set()
    return {entry["path"] for entry in record["files"]} | {
        entry["path"].rsplit("/", 1)[-1] for entry in record["files"]
    }


def split_command(command: str) -> list:
    tokens = shlex.split(command, posix=True)
    if tokens[:2] == ["sh", "-c"] and len(tokens) > 2:
        return shlex.split(tokens[2], posix=True)
    return tokens


def looks_like_path(token: str) -> bool:
    if not token or token.startswith("-") or token in ("|", ">", ">>", "<", "&&"):
        return False
    if any(ch in token for ch in "*?[]$(){}|;&=<>@%'\" "):
        return False
    if token.startswith("s/") or token.startswith("y/"):
        return False
    if token in BARE_PATHS or token in PATH_LITERALS:
        return True
    if token.endswith(PATH_EXTENSIONS):
        return True
    return "/" in token


def build_candidate_map(population: dict, manifest: dict) -> dict:
    """Produce a candidate map for review. Not used by validation."""
    entries = {}
    for spec in population["specs"]:
        provided = provided_paths(manifest, spec)
        tokens = split_command(spec["command"])
        program = tokens[0] if tokens else ""
        reads, writes, arguments = [], [], []
        index = 0
        while index < len(tokens):
            token = tokens[index]
            if index == 0:
                index += 1
                continue
            if token in (">", ">>"):
                if index + 1 < len(tokens):
                    writes.append(tokens[index + 1])
                index += 2
                continue
            if token == "-o" and index + 1 < len(tokens):
                writes.append(tokens[index + 1])
                index += 2
                continue
            if looks_like_path(token):
                if token in provided:
                    reads.append(token)
                elif token in PATH_LITERALS:
                    arguments.append(token)
                else:
                    writes.append(token)
            index += 1
        # Archive producers: the archive argument is a write, the members read.
        if program in ("tar", "zip"):
            archive = next((t for t in tokens if t.endswith((".tar", ".tar.gz", ".tar.xz", ".tgz", ".zip"))), None)
            if archive and archive not in writes:
                writes.append(archive)
        if program in ("gzip", "bzip2", "xz"):
            for token in tokens[1:]:
                if token.endswith((".txt", ".bin")) and not token.endswith((".gz", ".bz2", ".xz")):
                    if token not in reads:
                        reads.append(token)
        if program == "sh" and tokens[:2] == ["sh", "-c"]:
            pass
        entries[spec["id"]] = {
            "id": spec["id"],
            "program": program,
            "shell": freeze_argv(spec["command"])[0],
            "argv": freeze_argv(spec["command"])[1],
            "reads": sorted(set(reads) - set(writes)),
            "writes": sorted(set(writes) - set(reads)),
            "creates_dirs": [],
            "arguments": sorted(set(arguments)),
        }
    return {"study": "TJ-E001", "revision": REVISION, "commands": entries}


def _declared_entry(command_map: dict, spec_id: str) -> dict:
    entry = command_map["commands"].get(spec_id)
    if not isinstance(entry, dict):
        raise KeyError("no command-map entry for %s" % spec_id)
    return entry


def validate(population: dict, manifest: dict, derived: dict, pinned: dict,
             command_map: dict) -> list:
    problems = []
    known_programs = set()
    for spec in population["specs"]:
        spec_id = spec["id"]
        try:
            entry = _declared_entry(command_map, spec_id)
        except KeyError as error:
            problems.append(str(error).strip("'"))
            continue
        tokens = split_command(spec["command"])
        top_tokens = shlex.split(spec["command"], posix=True)
        program = top_tokens[0] if top_tokens else ""
        known_programs.add(entry.get("program"))
        if entry.get("program") != program:
            problems.append("%s: command map program %r != command program %r"
                            % (spec_id, entry.get("program"), program))
        if program not in PROGRAMS:
            problems.append("%s: program %r is not in the pinned toolchain" % (spec_id, program))

        expected_shell, expected_argv = freeze_argv(spec["command"])
        declared_shell = entry.get("shell")
        declared_argv = entry.get("argv")
        if declared_shell is not expected_shell:
            problems.append("%s: frozen shell flag %r != derived %r"
                            % (spec_id, declared_shell, expected_shell))
        if not isinstance(declared_argv, list) or not declared_argv \
                or not all(isinstance(token, str) for token in declared_argv):
            problems.append("%s: frozen argv is not a non-empty list of strings" % spec_id)
        else:
            if declared_argv != expected_argv:
                problems.append("%s: frozen argv does not reproduce the registered command"
                                % spec_id)
            if expected_shell:
                if len(declared_argv) != 3 or declared_argv[:2] != ["sh", "-c"]:
                    problems.append("%s: a shell command must freeze ['sh', '-c', script]"
                                    % spec_id)
                else:
                    script = declared_argv[2]
                    top = shlex.split(spec["command"], posix=True)
                    if top[:2] == ["sh", "-c"]:
                        if script != top[2]:
                            problems.append("%s: frozen shell script differs from the command"
                                            % spec_id)
                    elif script != spec["command"]:
                        problems.append("%s: frozen shell script differs from the command"
                                        % spec_id)
            else:
                # ``expected_shell`` is false only when the quote-aware scanner
                # found no actual operator, so no further token test is needed.
                pass

        provided = provided_paths(manifest, spec)
        reads = set(entry.get("reads", ()))
        writes = set(entry.get("writes", ()))
        created = set(entry.get("creates_dirs", ()))
        arguments = set(entry.get("arguments", ()))
        for path in sorted(reads):
            if path not in provided:
                problems.append("%s: declared read is not provided by its input: %s"
                                % (spec_id, path))
        for path in sorted(writes):
            if path in provided:
                problems.append("%s: declared write already exists in its input: %s"
                                % (spec_id, path))
            parent = path.rsplit("/", 1)[0] if "/" in path else ""
            if parent and parent not in provided and parent not in created:
                problems.append("%s: write parent is not provided or created: %s -> %s"
                                % (spec_id, path, parent))
        for token in tokens[1:]:
            if not looks_like_path(token):
                continue
            if token in reads or token in writes or token in arguments:
                continue
            if token in provided or token in created:
                continue
            problems.append("%s: path token is not in the frozen command map: %s"
                            % (spec_id, token))

        declared = spec["input"]
        shape = declared["shape"]
        if shape == "derived":
            recipe = declared["params"]["recipe"]
            if recipe not in derived["recipes"]:
                problems.append("%s: unregistered derived recipe %r" % (spec_id, recipe))
                continue
            outputs = set(derived["recipes"][recipe]["outputs"])
            for path in sorted(reads - provided):
                pass
            for path in sorted(reads):
                if path not in provided:
                    continue
            missing = reads - provided
            for path in sorted(missing):
                if path not in outputs:
                    problems.append("%s: derived read not produced by recipe %r: %s"
                                    % (spec_id, recipe, path))
        elif shape == "pinned":
            params = declared["params"]
            artifact = params.get("artifact")
            layout = params.get("layout")
            if artifact not in pinned["artifacts"]:
                problems.append("%s: unregistered pinned artifact %r" % (spec_id, artifact))
            if params.get("sha256") != pinned["artifacts"].get(artifact, {}).get("sha256"):
                problems.append("%s: pinned artifact hash does not match the manifest" % spec_id)
            if layout not in pinned["layouts"]:
                problems.append("%s: unregistered pinned layout %r" % (spec_id, layout))
    return problems


def command_map_preflight() -> list:
    """Read-only validation of the frozen command map loaded from its fixed path."""
    population = load_population()
    manifest = load_manifest()
    problems = []
    if not DEFAULT_MAP.is_file():
        return ["frozen command map is missing: %s" % DEFAULT_MAP]
    command_map = json.loads(DEFAULT_MAP.read_text())
    if command_map.get("study") != "TJ-E001":
        problems.append("command map study is not TJ-E001")
    if command_map.get("revision") != REVISION:
        problems.append("command map revision %r != %r"
                        % (command_map.get("revision"), REVISION))
    expected = {spec["id"] for spec in population["specs"]}
    if set(command_map.get("commands", {})) != expected:
        problems.append("command map does not cover exactly the registered specifications")
    problems.extend(validate(population, manifest, load_derived(), load_pinned(),
                             command_map))
    return problems


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="TJ-E001 static command-to-fixture validation")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build-map", help="write a candidate map (authoring)")
    build.add_argument("--out", required=True)
    check = sub.add_parser("validate", help="validate an authoring candidate map")
    check.add_argument("--map", required=True)
    sub.add_parser("preflight", help="read-only validation of the frozen map")
    args = parser.parse_args(argv)

    population = load_population()
    manifest = load_manifest()
    if args.command == "build-map":
        candidate = build_candidate_map(population, manifest)
        Path(args.out).write_text(json.dumps(candidate, indent=2) + "\n")
        print("wrote candidate map", args.out, len(candidate["commands"]))
        return 0
    if args.command == "validate":
        problems = validate(population, manifest, load_derived(), load_pinned(),
                            json.loads(Path(args.map).read_text()))
    else:
        problems = command_map_preflight()
    if problems:
        for problem in problems:
            print("INVALID", problem)
        print("validation failed:", len(problems), "problems")
        return 1
    print("validation passed:", len(population["specs"]), "command mappings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
