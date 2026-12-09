"""TJ-E001 frozen corpus generators.

Deterministic, dependency-free input materialisation for the registered population.
The input bytes are frozen by this implementation and its arguments, not by a seed
number alone: the same call reproduces identical bytes, and every produced file is
recorded in ``input-manifest.json`` with its SHA-256 before any workload executes.

Rules:
* Only the Python standard library. No network access.
* Every generator is a pure function of its explicit arguments.
* Archives and compressed fixtures carry fixed member metadata (mtime 0, uid/gid 0)
  so their bytes are reproducible.
* Nothing here executes a workload, benchmark or production binary.

Prebuilt toolchain fixtures (``app``, ``main.o``, ``util.o``, ``util-pic.o``,
``libutil.a``, ``libutil.so``) are *derived* fixtures: their recipes are frozen
here, and their hashes are recorded by the setup step before the pilot.
"""

from __future__ import annotations

import bz2
import gzip
import hashlib
import io
import json
import lzma
import os
import random
import tarfile
import zipfile
from pathlib import Path

STUDY = "TJ-E001"
INPUT_ROOT_DEFAULT = "/tmp/tj-e001-inputs"

_LOWER = "abcdefghijklmnopqrstuvwxyz"
_SYLLABLES = [a + b for a in "bcdfghjklmnprstvwz" for b in "aeiou"]
_LEVELS = ("INFO", "WARN", "ERROR", "DEBUG")


def _rng(seed: int) -> random.Random:
    return random.Random(seed)


def _word(rng: random.Random) -> str:
    return "".join(rng.choice(_SYLLABLES) for _ in range(rng.randint(1, 3)))


def _line(rng: random.Random, width: int) -> str:
    return " ".join(_word(rng) for _ in range(width))


def _text(seed: int, lines: int, width: int) -> bytes:
    rng = _rng(seed)
    return "".join(_line(rng, width) + "\n" for _ in range(lines)).encode()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- #
# Text and tabular shapes
# --------------------------------------------------------------------------- #

def text_lines(seed: int, lines: int, width: int = 8) -> dict:
    return {"lines.txt": _text(seed, lines, width)}


def integers(seed: int, count: int = 20000, lo: int = -1_000_000, hi: int = 1_000_000) -> dict:
    rng = _rng(seed)
    return {"numbers.txt": "".join(f"{rng.randint(lo, hi)}\n" for _ in range(count)).encode()}


def csv_rows(seed: int, rows: int = 5000) -> dict:
    rng = _rng(seed)
    items = ["widget", "gadget", "sprocket", "flange", "bearing", "gasket"]
    out = ["id,item,quantity,amount"]
    for i in range(rows):
        out.append(f"{i},{rng.choice(items)},{rng.randint(1, 50)},{rng.randint(1, 500000) / 100:.2f}")
    return {"sales.csv": ("\n".join(out) + "\n").encode()}


def words(seed: int, count: int = 10000) -> dict:
    rng = _rng(seed)
    seen, out = set(), []
    while len(out) < count:
        w = _line(rng, 1)
        if w not in seen:
            seen.add(w)
            out.append(w)
    return {"words.txt": ("\n".join(out) + "\n").encode()}


def words_sorted(seed: int, count: int = 10000) -> dict:
    rng = _rng(seed)
    seen, out = set(), []
    while len(out) < count:
        w = _line(rng, 1)
        if w not in seen:
            seen.add(w)
            out.append(w)
    out.sort()
    return {"sorted-words.txt": ("\n".join(out) + "\n").encode()}


def ids_names(seed: int, rows: int = 5000, ordered: bool = False) -> dict:
    rng = _rng(seed)
    pairs = [(f"{i:06d}", _line(rng, 2)) for i in range(rows)]
    if ordered:
        pairs.sort()
    return {
        "ids.txt": ("\n".join(p[0] for p in pairs) + "\n").encode(),
        "names.txt": ("\n".join(p[1] for p in pairs) + "\n").encode(),
    }


def logs(seed: int, lines: int = 40000) -> dict:
    rng = _rng(seed)
    out = []
    for i in range(lines):
        out.append(f"2026-12-09T00:{i // 60 % 60:02d}:{i % 60:02d}Z {rng.choice(_LEVELS)} "
                   f"worker{i % 8} {_line(rng, 5)}")
    return {"logs.txt": ("\n".join(out) + "\n").encode()}


def paragraphs(seed: int, count: int = 2000, per: int = 5) -> dict:
    rng = _rng(seed)
    return {"paragraphs.txt": "".join(
        " ".join(_line(rng, 12) for _ in range(per)) + "\n\n" for _ in range(count)).encode()}


def sorted_pair(seed: int, lines: int = 10000) -> dict:
    rng = _rng(seed)
    a = sorted(_line(rng, 4) for _ in range(lines))
    b = sorted(a + [_line(rng, 4) for _ in range(50)])
    return {"sorted-a.txt": ("\n".join(a) + "\n").encode(),
            "sorted-b.txt": ("\n".join(b) + "\n").encode()}


def text_pair(seed: int, lines: int = 2000) -> dict:
    rng = _rng(seed)
    old = [_line(rng, 6) for _ in range(lines)]
    new = list(old)
    for k in (3, lines // 3, lines - 5):
        new[k] = _line(rng, 6)
    return {"old.txt": ("\n".join(old) + "\n").encode(),
            "new.txt": ("\n".join(new) + "\n").encode()}


def triple_text(seed: int) -> dict:
    rng = _rng(seed)
    return {n: _text(seed + i, 200, 6) for i, n in enumerate(("a.txt", "b.txt", "c.txt"))}


def two_texts(seed: int) -> dict:
    rng = _rng(seed)
    del rng
    return {"a.txt": _text(seed, 200, 6), "b.txt": _text(seed + 1, 200, 6)}


def touched(seed: int) -> dict:
    del seed
    return {"touched.txt": b"touched\n"}


def real_txt(seed: int, lines: int = 500) -> dict:
    return {"data/real.txt": _text(seed, lines, 7)}


# --------------------------------------------------------------------------- #
# Binary shapes
# --------------------------------------------------------------------------- #

def blob(seed: int, size: int = 1 << 20, incompressible: bool = True) -> dict:
    if incompressible:
        rng = _rng(seed)
        data = bytes(rng.getrandbits(8) for _ in range(size))
    else:
        unit = _text(seed, 64, 6)
        data = (unit * (size // len(unit) + 1))[:size]
    return {"blob.bin": data}


def blob_pair(seed: int, size: int = 1 << 20) -> dict:
    rng = _rng(seed)
    a = bytes(rng.getrandbits(8) for _ in range(size))
    b = bytearray(a)
    b[size // 2] ^= 0xFF
    return {"a.bin": a, "b.bin": bytes(b)}


def blob_set(seed: int, count: int = 3, size: int = 1 << 20, sums: str = "") -> dict:
    out = {}
    for i in range(count):
        out[f"blob{i}.bin"] = blob(seed + i, size)["blob.bin"]
    if sums == "sha256":
        out["sums.txt"] = "".join(f"{_sha(v)}  {k}\n" for k, v in sorted(out.items())).encode()
    elif sums == "md5":
        out["sums.md5"] = "".join(
            f"{hashlib.md5(v).hexdigest()}  {k}\n" for k, v in sorted(out.items())).encode()
    return out


# --------------------------------------------------------------------------- #
# Archives and compressed fixtures (fixed metadata, reproducible bytes)
# --------------------------------------------------------------------------- #

def _tar_bytes(members: dict) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.GNU_FORMAT) as tf:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size, info.mtime, info.uid, info.gid = len(data), 0, 0, 0
            info.mode, info.uname, info.gname = 0o644, "root", "root"
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def tar_fixture(seed: int) -> dict:
    return {"bundle.tar": _tar_bytes(two_texts(seed))}


def tgz_fixture(seed: int) -> dict:
    return {"bundle.tar.gz": gzip.compress(tar_fixture(seed)["bundle.tar"], mtime=0)}


def zip_fixture(seed: int) -> dict:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in two_texts(seed).items():
            zi = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            zi.external_attr = 0o644 << 16
            zf.writestr(zi, data)
    return {"bundle.zip": buf.getvalue()}


def blob_gz(seed: int, size: int = 1 << 20) -> dict:
    data = blob(seed, size)["blob.bin"]
    return {"blob.bin.gz": gzip.compress(data, compresslevel=9, mtime=0)}


def blob_bz2(seed: int, size: int = 1 << 20) -> dict:
    return {"blob.bin.bz2": bz2.compress(blob(seed, size)["blob.bin"], compresslevel=9)}


def blob_xz(seed: int, size: int = 1 << 20) -> dict:
    return {"blob.bin.xz": lzma.compress(blob(seed, size)["blob.bin"], preset=3)}


# --------------------------------------------------------------------------- #
# Trees
# --------------------------------------------------------------------------- #

def source_tree(seed: int, files: int = 400) -> dict:
    """400-file tree: C sources, headers, objects, a symlink and a stamp."""
    rng = _rng(seed)
    out = {}
    for i in range(files):
        ext = (".c", ".h", ".o", ".txt", ".data")[i % 5]
        out[f"src-tree/dir{i % 20:02d}/file{i:04d}{ext}"] = _text(seed + i, 8, 5)
    out["src-tree/main.c"] = _text(seed, 120, 6)
    out["src-tree/a.txt"] = _text(seed + 1, 50, 6)
    out["src-tree/b.txt"] = _text(seed + 2, 50, 6)
    out["src-tree/link"] = b"dir00/file0000.c"  # materialised as a symlink
    out["stamp.txt"] = b"1700000000\n"
    del rng
    return out


def source_tree_pair(seed: int) -> dict:
    return source_tree(seed)


def tree_patch(seed: int) -> dict:
    """A copy of the source tree plus a unified diff that changes main.c."""
    base = source_tree(seed)
    old = _text(seed + 50, 60, 6)
    new = old.replace(b"\n", b" /* patched */\n", 3)
    diff = (
        b"--- a/src-tree/main.c\n+++ b/src-tree/main.c\n"
        + b"".join(b"-" + ln + b"\n" for ln in old.splitlines(keepends=False)[:3])
        + b"".join(b"+" + ln + b"\n" for ln in new.splitlines(keepends=False)[:3])
    )
    out = {f"src-tree copy/{k.split('/', 1)[1]}": v for k, v in base.items() if k.startswith("src-tree/")}
    out["src-tree copy/main.c"] = old
    out["fix.patch"] = diff
    return out


def build_tree(seed: int) -> dict:
    return {"build/out.bin": _text(seed, 200, 6), "build/notes.txt": _text(seed + 1, 40, 5)}


def project_tree(seed: int, variant: str = "plain") -> dict:
    out = {
        "project/Makefile": (
            "all: app\napp: main.o util.o\n\t$(CC) -O2 main.o util.o -o app\n"
            "main.o: main.c\n\t$(CC) -O2 -c main.c\nutil.o: util.c\n\t$(CC) -O2 -c util.c\n"
            "clean:\n\trm -f app main.o util.o\n").encode(),
        "project/main.c": _text(seed, 40, 6),
        "project/util.c": _text(seed + 1, 40, 6),
        "project/notes.txt": _text(seed + 2, 30, 5),
    }
    if variant == "dst":
        out["project/dst/.keep"] = b""
    elif variant == "subdir":
        out["project/subdir/module.c"] = _text(seed + 3, 30, 5)
    elif variant == "altmk":
        out["project/alt.mk"] = b"all:\n\t@true\n"
    elif variant == "outputs":
        out["project/app"] = _text(seed + 4, 40, 6)
        out["project/main.o"] = _text(seed + 5, 20, 5)
        out["project/util.o"] = _text(seed + 6, 20, 5)
    elif variant == "tests":
        out["project/tests.sh"] = (
            "#!/bin/sh\nset -e\nfor i in 1 2 3; do test -f notes.txt; done\n").encode()
    return out


def c_bundle(seed: int, variant: str = "small") -> dict:
    out = {
        "small.c": (
            "#include \"small.h\"\nint small_add(int a, int b) { return a + b; }\n"
            "int main(void) { return small_add(1, 2) == 3 ? 0 : 1; }\n").encode(),
        "small.h": b"#ifndef SMALL_H\n#define SMALL_H\nint small_add(int a, int b);\n#endif\n",
        "main.c": (
            "#include <stdio.h>\nint util_value(void);\n"
            "int main(void) { printf(\"%d\\n\", util_value()); return 0; }\n").encode(),
        "util.c": b"int util_value(void) { return 42; }\n",
    }
    out["notes.h"] = b"/* frozen generated header */\n"
    if variant == "private_include":
        out["private/notes.h"] = b"/* private include */\n"
    if variant == "include":
        out["include/notes.h"] = b"/* include dir */\n"
    if variant == "util_only":
        return {k: out[k] for k in ("util.c",)}
    if variant == "small":
        return {k: out[k] for k in ("small.c", "small.h")}
    if variant == "main":
        return {k: out[k] for k in ("main.c", "notes.h")}
    return out


def py_modules(seed: int, count: int = 24) -> dict:
    out = {}
    for i in range(count):
        out[f"pkg/mod{i:02d}.py"] = (
            f"VALUE = {i}\n\ndef compute(x):\n    return x + VALUE\n").encode()
    out["pkg/__init__.py"] = b""
    return out


def py_module_pair(seed: int, count: int = 3) -> dict:
    out = {}
    for i, name in enumerate(("alpha", "beta", "gamma")[:count]):
        out[f"modules/{name}.py"] = (
            f"ID = \"{name}\"\n\ndef run():\n    return {i}\n").encode()
    return out


def py_app(seed: int) -> dict:
    out = {"app/__init__.py": b"", "app/main.py": (
        "def main():\n    return 0\n\nif __name__ == \"__main__\":\n    raise SystemExit(main())\n").encode()}
    return out


def py_single_module(seed: int) -> dict:
    return {"modules/module.py": (
        "VALUE = 7\n\ndef compute(x):\n    return x * VALUE\n").encode()}


def nothing(seed: int = 0) -> dict:
    del seed
    return {}


def py_tests(seed: int, count: int = 12) -> dict:
    return {f"tests/test_{i:02d}.py": (
        f"def test_{i:02d}():\n    assert {i} == {i}\n").encode() for i in range(count)}


def rows_json(seed: int, count: int = 3000) -> dict:
    rng = _rng(seed)
    rows = [{"id": i, "name": _line(rng, 2), "active": rng.random() < 0.5,
             "amount": rng.randint(1, 100000)} for i in range(count)]
    return {"rows.json": (json.dumps(rows) + "\n").encode()}


def orders_json(seed: int, count: int = 1500) -> dict:
    rng = _rng(seed)
    rows = [{"order": i, "sku": _line(rng, 1), "qty": rng.randint(1, 9),
             "price": rng.randint(100, 90000)} for i in range(count)]
    return {"orders.json": (json.dumps(rows) + "\n").encode()}


def _script(name: str, body: str) -> dict:
    return {name: body.encode()}


def lines_script(seed: int, lines: int = 20000) -> dict:
    out = text_lines(seed, lines)
    out["script.py"] = (
        "import sys\nfrom pathlib import Path\n"
        "data = Path('lines.txt').read_text().splitlines()\n"
        "print(len(data))\n").encode()
    return out


def sales_script(seed: int) -> dict:
    out = csv_rows(seed)
    out["script.py"] = (
        "import csv\n\ntotal = 0\n"
        "with open('sales.csv', newline='') as f:\n"
        "    for row in csv.DictReader(f):\n        total += int(row['quantity'])\n"
        "print(total)\n").encode()
    return out


def rows_script(seed: int, count: int = 3000) -> dict:
    out = rows_json(seed, count)
    out["script.py"] = (
        "import json, pathlib\n"
        "rows = json.loads(pathlib.Path('rows.json').read_text())\n"
        "print(sum(r['amount'] for r in rows if r['active']))\n").encode()
    return out


# --------------------------------------------------------------------------- #
# Derived toolchain fixtures (recipe frozen; hash recorded before the pilot)
# --------------------------------------------------------------------------- #

DERIVED = {
    "object_main": {
        "sources": ["main.c"],
        "command": "gcc -O2 -c main.c -o main.o",
        "outputs": ["main.o"],
    },
    "object_util": {
        "sources": ["util.c"],
        "command": "gcc -O2 -c util.c -o util.o",
        "outputs": ["util.o"],
    },
    "object_util_pic": {
        "sources": ["util.c"],
        "command": "gcc -O2 -fPIC -c util.c -o util-pic.o",
        "outputs": ["util-pic.o"],
    },
    "app": {
        "sources": ["main.c", "util.c"],
        "command": "gcc -O2 main.c util.c -o app",
        "outputs": ["app"],
    },
    "archive": {
        "sources": ["main.o", "util.o"],
        "command": "ar rcs libutil.a main.o util.o",
        "outputs": ["libutil.a"],
    },
    "shared": {
        "sources": ["util-pic.o"],
        "command": "gcc -shared -o libutil.so util-pic.o",
        "outputs": ["libutil.so"],
    },
}


def derived(shape: str, params: dict) -> dict:
    if shape not in DERIVED:
        raise KeyError(shape)
    return {k: v for k, v in DERIVED[shape].items()}


# --------------------------------------------------------------------------- #
# Registry and materialisation
# --------------------------------------------------------------------------- #

GENERATORS = {
    "text_lines": text_lines,
    "integers": integers,
    "csv_rows": csv_rows,
    "words": words,
    "words_sorted": words_sorted,
    "ids_names": ids_names,
    "logs": logs,
    "paragraphs": paragraphs,
    "sorted_pair": sorted_pair,
    "text_pair": text_pair,
    "triple_text": triple_text,
    "two_texts": two_texts,
    "touched": touched,
    "real_txt": real_txt,
    "blob": blob,
    "blob_pair": blob_pair,
    "blob_set": blob_set,
    "tar_fixture": tar_fixture,
    "tgz_fixture": tgz_fixture,
    "zip_fixture": zip_fixture,
    "blob_gz": blob_gz,
    "blob_bz2": blob_bz2,
    "blob_xz": blob_xz,
    "source_tree": source_tree,
    "tree_patch": tree_patch,
    "build_tree": build_tree,
    "project_tree": project_tree,
    "c_bundle": c_bundle,
    "py_modules": py_modules,
    "py_module_pair": py_module_pair,
    "py_single_module": py_single_module,
    "none": nothing,
    "py_app": py_app,
    "py_tests": py_tests,
    "rows_json": rows_json,
    "orders_json": orders_json,
    "lines_script": lines_script,
    "sales_script": sales_script,
    "rows_script": rows_script,
}

SYMLINKS = {"src-tree/link": "dir00/file0000.c"}


def build(shape: str, params: dict, root: Path) -> list:
    """Materialise one shape into ``root``; return manifest entries."""
    root = Path(root)
    if shape in DERIVED:
        raise ValueError(f"{shape} is derived; see DERIVED")
    fn = GENERATORS[shape]
    files = fn(**params)
    if not isinstance(files, dict):
        raise TypeError(shape)
    entries = []
    for rel, data in sorted(files.items()):
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if rel in SYMLINKS:
            link = SYMLINKS[rel]
            if target.is_symlink() or target.exists():
                target.unlink()
            os.symlink(link, target)
            entries.append({"path": rel, "kind": "symlink", "target": link,
                            "bytes": 0, "sha256": _sha(link.encode())})
            continue
        target.write_bytes(data)
        entries.append({"path": rel, "kind": "file", "bytes": len(data), "sha256": _sha(data)})
    return entries


def main() -> None:
    root = Path(os.environ.get("TJ_E001_INPUT_ROOT", INPUT_ROOT_DEFAULT))
    pop = json.loads((Path(__file__).resolve().parent.parent / "population.json").read_text())
    keyed = {}
    for spec in pop["specs"]:
        spec_input = spec["input"]
        key = spec_input["shape"] + "|" + json.dumps(spec_input.get("params", {}), sort_keys=True)
        keyed[key] = spec_input
    manifest = {
        "study": STUDY,
        "generated_by": "corpus/generators.py",
        "generator_sha256": _sha(Path(__file__).read_bytes()),
        "input_root": str(root),
        "frozen_before_execution": True,
        "note": "Inputs are frozen by this implementation and its arguments, not by a seed number alone.",
        "shapes": {},
        "derived": DERIVED,
    }
    total = 0
    for key, spec_input in sorted(keyed.items()):
        shape, params_json = key.split("|", 1)
        params = json.loads(params_json)
        out = root / key.replace("|", "_").replace("{", "").replace("}", "").replace('"', "").replace(":", "-").replace(",", "-").replace(" ", "")
        if shape == "derived":
            manifest["shapes"][key] = {"shape": shape, "params": params,
                                       "derived": True, "files": [],
                                       "hash_rule": "recorded_at_materialisation_before_pilot"}
            continue
        if shape == "pinned":
            manifest["shapes"][key] = {"shape": shape, "params": params,
                                       "fetched": True, "files": [],
                                       "note": "pinned upstream artifact, never generated"}
            continue
        entries = build(shape, params, out)
        total += sum(e["bytes"] for e in entries)
        manifest["shapes"][key] = {"shape": shape, "params": params, "root": str(out), "files": entries}
    manifest["entry_count"] = sum(len(v["files"]) for v in manifest["shapes"].values())
    manifest["total_bytes"] = total
    (Path(__file__).resolve().parent / "input-manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n")
    print("shapes", len(manifest["shapes"]), "files", manifest["entry_count"], "bytes", total)


if __name__ == "__main__":
    main()
