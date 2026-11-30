#!/usr/bin/env python3
"""Deterministic wikitext indexing/compression workload (Wikipedia revision corpus).

Parses every ``*.wikitext`` file, extracts a term frequency map over lower-cased word tokens
(stop words removed), builds an inverted index, and writes a zstd-compressed JSON document.
Output is sorted and reproducible, so native execution and any replay can be compared byte for
byte.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

TOKEN = re.compile(r"[A-Za-z][A-Za-z'-]{2,}")
STOP = frozenset(
    "the and for that with from this were which have has had was are not but they their there "
    "been into other than also when more some such only its can may will would could should "
    "these those then them his her she him who whom whose what where while about after before "
    "over under between during within without through against".split()
)
TEMPLATE = re.compile(r"\{\{[^{}]*\}\}")
REF = re.compile(r"<ref[^>]*>.*?</ref>", re.S)


def tokens(text: str) -> list[str]:
    text = TEMPLATE.sub(" ", REF.sub(" ", text))
    return [token.lower() for token in TOKEN.findall(text) if token.lower() not in STOP]


def build(root: Path) -> dict:
    postings: dict[str, dict[str, int]] = {}
    documents = []
    for directory, dirnames, names in os.walk(root):
        dirnames.sort()
        for name in sorted(names):
            if not name.endswith(".wikitext"):
                continue
            path = Path(directory) / name
            rel = name
            payload = path.read_bytes()
            counts = Counter(tokens(payload.decode("utf-8", "replace")))
            documents.append({"doc": rel, "sha256": hashlib.sha256(payload).hexdigest(),
                              "terms": len(counts), "tokens": sum(counts.values())})
            for term, count in counts.items():
                postings.setdefault(term, {})[rel] = count
    index = {term: dict(sorted(docs.items())) for term, docs in sorted(postings.items())}
    return {"documents": documents, "index": index,
            "unique_terms": len(index),
            "total_postings": sum(len(docs) for docs in index.values())}


def main(argv: list[str]) -> int:
    root, out = Path(argv[0]), Path(argv[1])
    document = build(root)
    payload = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix == ".zst":
        subprocess.run(["zstd", "-q", "-19", "-f", "-o", str(out)], input=payload, check=True)
    else:
        out.write_bytes(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
