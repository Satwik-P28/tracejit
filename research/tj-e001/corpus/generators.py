"""TJ-E001 frozen corpus generators, revision 1.3.1.

Deterministic input materialisation for the registered population. The input
bytes are frozen by this implementation and its arguments, not by a seed number
alone. Every produced file is recorded in ``input-manifest.json`` with its
SHA-256 before any workload executes.

This module creates bytes only. It never runs a registered workload, a
benchmark or the production binary. Preparation commands for derived toolchain
fixtures live in ``DERIVED`` and are executed by ``corpus/prepare.py`` with the
pinned toolchain; they are setup, not experimental invocations.

Rules:
* Only the Python standard library. No network access.
* Every generator is a pure function of its explicit arguments.
* Archives and compressed fixtures carry fixed member metadata (mtime 0,
  uid/gid 0) so their bytes are reproducible.
* Empty starting directories are explicit input metadata, not an accident of
  the generator.
* ``manifest_for()`` computes the expected manifest. ``generate()`` writes the
  inputs. Only ``prepare.py`` may compare them, and verification never
  rewrites the expected manifest.
"""

from __future__ import annotations

import bz2
import difflib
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
MANIFEST_FORMAT_VERSION = 3
INPUT_ROOT_DEFAULT = "/tmp/tj-e001-inputs"

# One fixed timestamp for every generated entry, so a rebuild reproduces the
# registered metadata as well as the registered bytes.
FIXED_MTIME_NS = 1_704_067_200 * 1_000_000_000
FILE_MODE = 0o644
DIR_MODE = 0o755
SYMLINK_MODE = 0o777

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


def owner() -> tuple:
    """The pinned execution-host user. Ownership is registered, never chowned."""
    return os.getuid(), os.getgid()


def computed_metadata(kind: str) -> dict:
    """Metadata a generated entry of ``kind`` is registered and built with."""
    if kind not in ("file", "dir", "symlink"):
        raise ValueError("unregistered entry kind: %r" % (kind,))
    uid, gid = owner()
    mode = {"file": FILE_MODE, "dir": DIR_MODE, "symlink": SYMLINK_MODE}[kind]
    return {"mode": mode, "uid": uid, "gid": gid, "mtime_ns": FIXED_MTIME_NS}


def actual_metadata(path, kind: str) -> dict:
    """Registered metadata read from an existing entry."""
    stat = os.lstat(path)
    return {"mode": stat.st_mode & 0o777, "uid": stat.st_uid, "gid": stat.st_gid,
            "mtime_ns": stat.st_mtime_ns}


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
    return {n: _text(seed + i, 200, 6) for i, n in enumerate(("a.txt", "b.txt", "c.txt"))}


def two_texts(seed: int) -> dict:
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

def source_tree(seed: int, files: int = 400, with_copy: bool = False) -> dict:
    """400-file tree: C sources, headers, objects, a symlink and a stamp.

    ``with_copy`` adds an identical copy of the tree at ``copy/`` so that
    ``diff -r src-tree copy`` has a real counterpart to compare.
    """
    out = {}
    for i in range(files):
        ext = (".c", ".h", ".o", ".txt", ".data")[i % 5]
        out[f"src-tree/dir{i % 20:02d}/file{i:04d}{ext}"] = _text(seed + i, 8, 5)
    out["src-tree/main.c"] = _text(seed, 120, 6)
    out["src-tree/a.txt"] = _text(seed + 1, 50, 6)
    out["src-tree/b.txt"] = _text(seed + 2, 50, 6)
    out["src-tree/link"] = b"dir00/file0000.c"  # materialised as a symlink
    out["stamp.txt"] = b"1700000000\n"
    if with_copy:
        for name, data in list(out.items()):
            if name.startswith("src-tree/"):
                out["copy/" + name[len("src-tree/"):]] = data
    return out


def source_tree_pair(seed: int) -> dict:
    return source_tree(seed)


def tree_patch(seed: int) -> dict:
    """The source tree plus a valid unified diff against src-tree/main.c.

    The base tree is materialised at its real path (``src-tree/``), so
    ``patch -p1 -i fix.patch`` applies to a file that exists. The old main.c
    bytes match the diff's removed lines exactly.
    """
    base = source_tree(seed)
    old = _text(seed + 50, 120, 6)
    new = old.replace(b"\n", b" /* patched */\n", 3)
    diff = "".join(
        difflib.unified_diff(
            old.decode().splitlines(keepends=True),
            new.decode().splitlines(keepends=True),
            fromfile="a/src-tree/main.c",
            tofile="b/src-tree/main.c",
        )
    ).encode()
    out = dict(base)
    out["src-tree/main.c"] = old
    out["fix.patch"] = diff
    return out


def build_tree(seed: int) -> dict:
    return {"build/out.bin": _text(seed, 200, 6), "build/notes.txt": _text(seed + 1, 40, 5)}


_MAKEFILE = (
    "CC ?= cc\n"
    "CFLAGS ?= -O2\n"
    "DESTDIR ?=\n"
    "\n"
    "all: app libutil.a\n"
    "\n"
    "app: main.o util.o\n"
    "\t$(CC) $(CFLAGS) main.o util.o -o app\n"
    "\n"
    "main.o: main.c\n"
    "\t$(CC) $(CFLAGS) -c main.c\n"
    "\n"
    "util.o: util.c\n"
    "\t$(CC) $(CFLAGS) -c util.c\n"
    "\n"
    "libutil.a: main.o util.o\n"
    "\tar rcs libutil.a main.o util.o\n"
    "\n"
    "build: all\n"
    "\n"
    "rebuild: clean all\n"
    "\n"
    "dist: all\n"
    "\ttar -cf dist.tar app libutil.a\n"
    "\n"
    "install: app\n"
    "\tmkdir -p $(DESTDIR)/usr/local/bin\n"
    "\tcp app $(DESTDIR)/usr/local/bin/app\n"
    "\n"
    "test:\n"
    "\tsh tests.sh\n"
    "\n"
    "clean:\n"
    "\trm -f app main.o util.o libutil.a dist.tar\n"
    "\n"
    ".PHONY: all build rebuild dist install test clean\n"
)


def project_tree(seed: int, variant: str = "plain") -> dict:
    """A make project at the sandbox root, with every registered target."""
    out = {
        "Makefile": _MAKEFILE.encode(),
        "main.c": _text(seed, 40, 6),
        "util.c": _text(seed + 1, 40, 6),
        "notes.txt": _text(seed + 2, 30, 5),
    }
    if variant == "dst":
        out["dst/.keep"] = b""
    elif variant == "subdir":
        out["subdir/Makefile"] = b"build:\n\t@true\n"
        out["subdir/module.c"] = _text(seed + 3, 30, 5)
    elif variant == "altmk":
        out["alt.mk"] = b"build:\n\t@true\n"
    elif variant == "outputs":
        out["app"] = _text(seed + 4, 40, 6)
        out["main.o"] = _text(seed + 5, 20, 5)
        out["util.o"] = _text(seed + 6, 20, 5)
    elif variant == "tests":
        out["tests.sh"] = (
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
    out = {f"tests/test_{i:02d}.py": (
        f"def test_{i:02d}():\n    assert {i} == {i}\n").encode() for i in range(count)}
    out["tests/__init__.py"] = b""
    return out


def rows_json(seed: int, count: int = 3000) -> dict:
    rng = _rng(seed)
    regions = ("eu", "us", "apac")
    rows = [{"id": i, "name": _line(rng, 2), "active": rng.random() < 0.5,
             "region": rng.choice(regions), "amount": rng.randint(1, 100000)}
            for i in range(count)]
    return {"rows.json": (json.dumps(rows) + "\n").encode()}


def orders_json(seed: int, count: int = 1500) -> dict:
    rng = _rng(seed)
    rows = [{"order": i, "sku": _line(rng, 1), "qty": rng.randint(1, 9),
             "price": rng.randint(100, 90000)} for i in range(count)]
    return {"orders.json": (json.dumps({"items": rows}) + "\n").encode()}


# --------------------------------------------------------------------------- #
# Scripted workflows
# --------------------------------------------------------------------------- #

def lines_script(seed: int, lines: int = 20000) -> dict:
    out = text_lines(seed, lines)
    out["scripts/wordcount.py"] = (
        "import sys\nfrom pathlib import Path\n\n"
        "data = Path(sys.argv[1] if len(sys.argv) > 1 else 'lines.txt').read_text().splitlines()\n"
        "print(len(data))\n").encode()
    return out


def sales_script(seed: int) -> dict:
    out = csv_rows(seed)
    out["scripts/csv_to_json.py"] = (
        "import csv, json, sys\n\n"
        "rows = []\n"
        "with open('sales.csv', newline='') as f:\n"
        "    for row in csv.DictReader(f):\n"
        "        rows.append(row)\n"
        "with open('report.json', 'w') as f:\n"
        "    json.dump(rows, f)\n"
        "print(len(rows))\n").encode()
    return out


def sales_report_script(seed: int, rows: int = 5000) -> dict:
    out = csv_rows(seed, rows)
    out["scripts/report.py"] = (
        "import csv, collections\n\n"
        "totals = collections.Counter()\n"
        "with open('sales.csv', newline='') as f:\n"
        "    for row in csv.DictReader(f):\n"
        "        totals[row['item']] += int(row['quantity'])\n"
        "for k in sorted(totals):\n"
        "    print(k, totals[k])\n").encode()
    return out


def sales_summary_script(seed: int, rows: int = 5000) -> dict:
    out = csv_rows(seed, rows)
    out["scripts/csv_summary.py"] = (
        "import csv\n\n"
        "rows = quantity = 0\n"
        "with open('sales.csv', newline='') as f:\n"
        "    for row in csv.DictReader(f):\n"
        "        rows += 1\n"
        "        quantity += int(row['quantity'])\n"
        "print(rows, quantity)\n").encode()
    return out


def rows_script(seed: int, count: int = 3000) -> dict:
    """Kept for compatibility: JSON rows plus a Python summary script."""
    return rows_summary_script(seed, count)


def rows_summary_script(seed: int, count: int = 3000) -> dict:
    out = rows_json(seed, count)
    out["scripts/json_summary.py"] = (
        "import json, pathlib\n\n"
        "rows = json.loads(pathlib.Path('rows.json').read_text())\n"
        "print(len(rows), sum(r['amount'] for r in rows if r['active']))\n").encode()
    return out


def rows_js_script(seed: int, count: int = 3000) -> dict:
    out = rows_json(seed, count)
    out["scripts/aggregate.js"] = (
        "const fs = require('fs');\n"
        "const rows = JSON.parse(fs.readFileSync('rows.json', 'utf8'));\n"
        "console.log(rows.reduce((acc, r) => acc + r.amount, 0));\n").encode()
    return out


def rows_sort_script(seed: int, count: int = 3000) -> dict:
    out = rows_json(seed, count)
    out["scripts/sort_json.py"] = (
        "import json, pathlib\n\n"
        "rows = json.loads(pathlib.Path('rows.json').read_text())\n"
        "rows.sort(key=lambda r: r['amount'])\n"
        "print(json.dumps(rows[:3]))\n").encode()
    return out


def rows_to_csv_script(seed: int, count: int = 3000) -> dict:
    out = rows_json(seed, count)
    out["scripts/json_to_csv.py"] = (
        "import csv, json, pathlib, sys\n\n"
        "rows = json.loads(pathlib.Path(sys.argv[1]).read_text())\n"
        "with open(sys.argv[2], 'w', newline='') as f:\n"
        "    w = csv.DictWriter(f, fieldnames=list(rows[0]))\n"
        "    w.writeheader()\n"
        "    w.writerows(rows)\n"
        "print(len(rows))\n").encode()
    return out


def words_dedupe_script(seed: int, count: int = 10000) -> dict:
    out = words(seed, count)
    out["scripts/dedupe.py"] = (
        "import sys\n\n"
        "lines = open(sys.argv[1]).read().splitlines()\n"
        "print(len(set(lines)))\n").encode()
    return out


def tree_hash_script(seed: int, files: int = 400) -> dict:
    out = source_tree(seed, files)
    out["scripts/hash_tree.py"] = (
        "import hashlib, pathlib, sys\n\n"
        "root = pathlib.Path(sys.argv[1])\n"
        "h = hashlib.sha256()\n"
        "for p in sorted(root.rglob('*')):\n"
        "    if p.is_file():\n"
        "        h.update(p.relative_to(root).as_posix().encode())\n"
        "        h.update(p.read_bytes())\n"
        "print(h.hexdigest())\n").encode()
    return out


# --------------------------------------------------------------------------- #
# Derived toolchain fixtures
# --------------------------------------------------------------------------- #
# Recipe declarations only. corpus/prepare.py materialises them with the
# pinned toolchain and records hashes, sizes, source provenance and the
# toolchain fingerprint in corpus/derived-manifest.json. No experimental
# invocation uses these commands; they are setup.

DERIVED = {
    "object_main": {
        "sources": ["main.c"],
        "source_shape": {"seed": 20261229, "variant": "all"},
        "commands": [["gcc", "-O2", "-c", "main.c", "-o", "main.o"]],
        "outputs": ["main.o"],
    },
    "object_util": {
        "sources": ["util.c"],
        "source_shape": {"seed": 20261229, "variant": "all"},
        "commands": [["gcc", "-O2", "-c", "util.c", "-o", "util.o"]],
        "outputs": ["util.o"],
    },
    "object_util_pic": {
        "sources": ["util.c"],
        "source_shape": {"seed": 20261229, "variant": "all"},
        "commands": [["gcc", "-O2", "-fPIC", "-c", "util.c", "-o", "util-pic.o"]],
        "outputs": ["util-pic.o"],
    },
    "app": {
        "sources": ["main.c", "util.c"],
        "source_shape": {"seed": 20261229, "variant": "all"},
        "commands": [["gcc", "-O2", "main.c", "util.c", "-o", "app"]],
        "outputs": ["app"],
    },
    "archive": {
        "sources": ["main.o", "util.o"],
        "source_shape": {"seed": 20261229, "variant": "all"},
        "requires": ["object_main", "object_util"],
        "commands": [["ar", "rcs", "libutil.a", "main.o", "util.o"]],
        "outputs": ["libutil.a"],
    },
    "shared": {
        "sources": ["util-pic.o"],
        "source_shape": {"seed": 20261229, "variant": "all"},
        "requires": ["object_util_pic"],
        "commands": [["gcc", "-shared", "-o", "libutil.so", "util-pic.o"]],
        "outputs": ["libutil.so"],
    },
    "objects_main_util": {
        "sources": ["main.c", "util.c"],
        "source_shape": {"seed": 20261229, "variant": "all"},
        "requires": ["object_main", "object_util"],
        "commands": [],
        "outputs": ["main.o", "util.o"],
    },
    "app_dst": {
        "sources": ["main.c", "util.c"],
        "source_shape": {"seed": 20261229, "variant": "all"},
        "requires": ["app"],
        "commands": [],
        "outputs": ["app"],
        "dirs": ["dst"],
    },
}

# Registered aliases. The pre-revision strings are repaired here rather than
# left to fail at execution.
DERIVED_ALIASES = {
    "object:util": "object_util",
    "object:util_pic": "object_util_pic",
    "objects:main+util": "objects_main_util",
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
    "sales_report_script": sales_report_script,
    "sales_summary_script": sales_summary_script,
    "rows_script": rows_script,
    "rows_summary_script": rows_summary_script,
    "rows_js_script": rows_js_script,
    "rows_sort_script": rows_sort_script,
    "rows_to_csv_script": rows_to_csv_script,
    "words_dedupe_script": words_dedupe_script,
    "tree_hash_script": tree_hash_script,
}

SYMLINKS = {"src-tree/link": "dir00/file0000.c"}


def shape_key(shape: str, params: dict, dirs) -> str:
    return "%s|%s|%s" % (
        shape,
        json.dumps(params, sort_keys=True, separators=(",", ":")),
        json.dumps(sorted(dirs or ()), separators=(",", ":")),
    )


def root_name(key: str) -> str:
    return "shape-" + _sha(key.encode())[:16]


def spec_inputs(population: dict) -> dict:
    """Map every registered input specification to its frozen declaration."""
    inputs = {}
    for spec in population["specs"]:
        declared = spec["input"]
        shape = declared["shape"]
        params = declared.get("params", {})
        dirs = tuple(declared.get("dirs", ()))
        key = shape_key(shape, params, dirs)
        if key in inputs:
            if inputs[key] != declared:
                raise ValueError("input key collision: %s" % key)
            continue
        inputs[key] = declared
    return dict(sorted(inputs.items()))


def with_parent_dirs(entries: list) -> list:
    """Add every implicit parent directory as an explicit expected entry."""
    known = {item["path"]: item for item in entries}
    for item in list(entries):
        parts = item["path"].split("/")[:-1]
        for index in range(1, len(parts) + 1):
            parent = "/".join(parts[:index])
            if parent and parent not in known:
                known[parent] = {"path": parent, "kind": "dir", "bytes": 0, "sha256": None,
                                 **computed_metadata("dir")}
    return [known[path] for path in sorted(known)]


def compute_entries(declared: dict) -> list:
    """Compute the expected entries of one input shape without writing them."""
    shape = declared["shape"]
    params = declared.get("params", {})
    if shape in ("derived", "pinned"):
        raise ValueError("%s inputs are materialised by their own preparation" % shape)
    if shape not in GENERATORS:
        raise KeyError("unregistered generator shape: %s" % shape)
    files = GENERATORS[shape](**params)
    entries = [{"path": rel, "kind": "dir", "bytes": 0, "sha256": None,
                **computed_metadata("dir")}
               for rel in sorted(declared.get("dirs", ()))]
    for rel, data in sorted(files.items()):
        if rel in SYMLINKS:
            entries.append({"path": rel, "kind": "symlink", "target": SYMLINKS[rel],
                            "bytes": 0, "sha256": _sha(SYMLINKS[rel].encode()),
                            **computed_metadata("symlink")})
        else:
            entries.append({"path": rel, "kind": "file", "bytes": len(data),
                            "sha256": _sha(data), **computed_metadata("file")})
    return with_parent_dirs(entries)


def _apply_metadata(root: Path, entry: dict) -> None:
    """Apply the registered metadata so a rebuild reproduces the manifest."""
    path = root / entry["path"]
    kind = entry["kind"]
    if kind == "dir":
        return
    if kind == "file":
        os.chmod(path, entry["mode"])
        os.utime(path, ns=(entry["mtime_ns"], entry["mtime_ns"]))
        return
    try:
        os.utime(path, ns=(entry["mtime_ns"], entry["mtime_ns"]), follow_symlinks=False)
    except (NotImplementedError, PermissionError):
        # The kernel sets symlink ownership; mode and mtime are best effort.
        pass


def _apply_directory_metadata(root: Path, entries: list) -> None:
    directories = [entry for entry in entries if entry["kind"] == "dir"]
    for entry in sorted(directories, key=lambda item: item["path"].count("/"), reverse=True):
        path = root / entry["path"]
        os.chmod(path, entry["mode"])
        os.utime(path, ns=(entry["mtime_ns"], entry["mtime_ns"]))


def build(shape: str, params: dict, root: Path, dirs=()) -> list:
    """Materialise one shape into ``root``; return its registered entries."""
    root = Path(root)
    if shape in DERIVED or shape in ("derived", "pinned"):
        raise ValueError("%s is not a generated shape" % shape)
    fn = GENERATORS[shape]
    files = fn(**params)
    if not isinstance(files, dict):
        raise TypeError(shape)
    entries = compute_entries({"shape": shape, "params": params, "dirs": list(dirs or ())})
    for entry in entries:
        if entry["kind"] == "dir":
            (root / entry["path"]).mkdir(parents=True, exist_ok=True)
    for rel, data in sorted(files.items()):
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if rel in SYMLINKS:
            link = SYMLINKS[rel]
            if target.is_symlink() or target.exists():
                target.unlink()
            os.symlink(link, target)
            continue
        target.write_bytes(data)
    for entry in entries:
        _apply_metadata(root, entry)
    _apply_directory_metadata(root, entries)
    return entries


def manifest_for(population: dict, root: str = INPUT_ROOT_DEFAULT) -> dict:
    """Expected manifest. Pure computation: no bytes are written."""
    manifest = {
        "study": STUDY,
        "revision": "1.3.2",
        "format_version": MANIFEST_FORMAT_VERSION,
        "generated_by": "corpus/generators.py via corpus/prepare.py author",
        "generator_sha256": _sha(Path(__file__).read_bytes()),
        "frozen_before_execution": True,
        "note": ("Inputs are frozen by this implementation and its arguments, not by a seed "
                 "number alone. Verification compares actual bytes and metadata with this "
                 "manifest and never regenerates the expected hashes."),
        "shapes": {},
        "derived": {"manifest": "corpus/derived-manifest.json", "recipes": sorted(DERIVED)},
        "pinned": {"manifest": "corpus/pinned-artifacts.json"},
    }
    for key, declared in spec_inputs(population).items():
        shape = declared["shape"]
        record = {"shape": shape, "params": declared.get("params", {}),
                  "dirs": sorted(declared.get("dirs", ())), "root": root_name(key)}
        record["files"] = []
        manifest["shapes"][key] = record
        if shape in ("derived", "pinned"):
            if shape == "derived":
                recipe = declared["params"]["recipe"]
                record["recipe"] = DERIVED_ALIASES.get(recipe, recipe)
            continue
        record["files"] = compute_entries(declared)
    return summarize(manifest)


def summarize(manifest: dict) -> dict:
    """Recompute every registered count from the manifest entries."""
    files = symlinks = dirs = total = 0
    for record in manifest["shapes"].values():
        for entry in record["files"]:
            if entry["kind"] == "file":
                files += 1
                total += entry["bytes"]
            elif entry["kind"] == "symlink":
                symlinks += 1
            elif entry["kind"] == "dir":
                dirs += 1
            else:
                raise ValueError("unregistered manifest entry kind: %r" % (entry["kind"],))
    manifest["file_count"] = files
    manifest["symlink_count"] = symlinks
    manifest["dir_count"] = dirs
    manifest["entry_count"] = files
    manifest["filesystem_entry_count"] = files + symlinks + dirs
    manifest["total_bytes"] = total
    return manifest


def generate(root, population: dict) -> dict:
    """Write every generated shape under ``root`` and return the manifest."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    manifest = manifest_for(population, str(root))
    for key, record in manifest["shapes"].items():
        declared = spec_inputs(population)[key]
        if declared["shape"] in ("derived", "pinned"):
            continue
        out = root / record["root"]
        if out.exists():
            import shutil
            shutil.rmtree(out)
        out.mkdir(parents=True)
        record["files"] = build(declared["shape"], declared.get("params", {}),
                                out, declared.get("dirs", ()))
        os.chmod(out, DIR_MODE)
        os.utime(out, ns=(FIXED_MTIME_NS, FIXED_MTIME_NS))
    return summarize(manifest)


def write_manifest(manifest: dict, path) -> None:
    Path(path).write_text(json.dumps(manifest, indent=2) + "\n")


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="TJ-E001 corpus generator (authoring helper)")
    parser.add_argument("root", nargs="?", default=os.environ.get("TJ_E001_INPUT_ROOT", INPUT_ROOT_DEFAULT))
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    population = json.loads((here.parent / "population.json").read_text())
    manifest = generate(args.root, population)
    print("shapes", len(manifest["shapes"]), "files", manifest["file_count"],
          "symlinks", manifest["symlink_count"], "dirs", manifest["dir_count"],
          "entries", manifest["filesystem_entry_count"], "bytes", manifest["total_bytes"])


if __name__ == "__main__":
    main()
