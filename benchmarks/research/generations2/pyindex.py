#!/usr/bin/env python3
"""Deterministic Python-source indexer used as the CPython build/analysis workload.

Reads every ``*.py`` file under the tree, parses it, and writes one JSON document containing,
for each file: its SHA-256, line and byte counts, imported module names, defined function and
class names, and a token count.  Output is sorted and independent of filesystem order, mtimes and
process hash randomisation, so it can be compared byte for byte between two revisions and between
native execution and any cached replay.
"""

from __future__ import annotations

import ast
import hashlib
import io
import json
import os
import sys
import tokenize
from pathlib import Path


def imports(tree: ast.AST) -> list[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module.split(".")[0])
    return sorted(found)


def definitions(tree: ast.AST) -> dict[str, list[str]]:
    functions = sorted(node.name for node in ast.walk(tree)
                       if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)))
    classes = sorted(node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef))
    return {"functions": functions, "classes": classes}


def index(root: Path) -> dict:
    files = []
    for directory, dirnames, names in os.walk(root):
        dirnames.sort()
        for name in sorted(names):
            if not name.endswith(".py"):
                continue
            path = Path(directory) / name
            rel = str(path.relative_to(root))
            payload = path.read_bytes()
            try:
                tree = ast.parse(payload, filename=rel)
                info = {"parsed": True, "imports": imports(tree), **definitions(tree)}
            except (SyntaxError, ValueError, RecursionError, MemoryError) as error:
                # CPython's Lib contains deliberate syntax fixtures; ``ast.parse`` raises
                # ValueError (not only SyntaxError) for a few of them on 3.12.
                info = {"parsed": False, "error": f"{type(error).__name__}: {str(error)[:80]}"}
            try:
                tokens = sum(1 for _ in tokenize.generate_tokens(io.StringIO(
                    payload.decode("utf-8", "replace")).readline))
            except (tokenize.TokenError, IndentationError):
                tokens = -1
            files.append({
                "path": rel,
                "sha256": hashlib.sha256(payload).hexdigest(),
                "bytes": len(payload),
                "lines": payload.count(b"\n"),
                "tokens": tokens,
                **info,
            })
    return {"files": files, "count": len(files),
            "total_bytes": sum(entry["bytes"] for entry in files),
            "total_lines": sum(entry["lines"] for entry in files)}


def main(argv: list[str]) -> int:
    root = Path(argv[0])
    out = Path(argv[1])
    document = index(root)
    payload = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    out.write_bytes(payload + b"\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
