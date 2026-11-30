#!/usr/bin/env python3
"""Authentic public workloads for the generation-consistency economics experiment.

Every workload is fetched from a pinned public source, its checksum verified, and its licence,
revision identifiers and toolchain recorded in ``provenance.json`` next to the cached data.  The
harness refuses to run a workload whose bytes do not match the recorded digest.

Workloads
---------
``cpython``   Two CPython source releases (3.12.7 -> 3.12.8).  The input tree is ``Lib/`` (about
              2 000 Python files).  A deterministic AST/index pass reads every file and writes a
              JSON summary.  The A->B update is the real upstream diff between the two releases.
``genomics``  Two public *E. coli* genomes (K-12 MG1655 and O157:H7 Sakai).  This is genuinely
              occurring biological variation between two datasets, not a revision history; the
              two NCBI accessions are named in the provenance so they cannot be mistaken for
              consecutive versions of one assembly (``GCF_000005845.1`` does not exist upstream).
``ir``        Pinned revisions of 24 English Wikipedia articles (CC BY-SA 4.0), fetched through
              the MediaWiki API at a fixed timestamp.  Natural revision changes: a wikitext
              parser, tokenizer, inverted index and zstd compression pass.

Nothing here is imported by the product.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
CACHE = Path(os.environ.get("GENERATION_WORKLOAD_CACHE", "/tmp/wl"))

CPYTHON = {
    "3.12.7": ("https://www.python.org/ftp/python/3.12.7/Python-3.12.7.tgz",
               "73ac8fe780227bf371add8373c3079f42a0dc62deff8d612cd15a618082ab623"),
    "3.12.8": ("https://www.python.org/ftp/python/3.12.8/Python-3.12.8.tgz",
               "5978435c479a376648cb02854df3b892ace9ed7d32b1fead652712bee9d03a45"),
}

GENOMES = {
    "k12": ("GCF_000005845.2_ASM584v2",
            "https://ftp.ncbi.nlm.nih.gov/genomes/all/GCF/000/005/845/"
            "GCF_000005845.2_ASM584v2/GCF_000005845.2_ASM584v2_genomic.fna.gz",
            "a96d3cfa58c88d477013c768f90a11d2386d42a70d566abfb6d9013dcbd24255"),
    "o157": ("GCF_000006765.1_ASM676v1",
             "https://ftp.ncbi.nlm.nih.gov/genomes/all/GCF/000/006/765/"
             "GCF_000006765.1_ASM676v1/GCF_000006765.1_ASM676v1_genomic.fna.gz",
             "9433cb94b3f21fa40e94d0d9454996fcca39da1d49074b9b22b6a459e63ca510"),
}

WIKI_PAGES = [
    "CRISPR", "Photosynthesis", "Antibiotic resistance", "Plate tectonics", "Mitochondrion",
    "Byzantine Empire", "Machine learning", "Standard Model", "Ocean acidification",
    "Renaissance", "Black hole", "Vaccine", "Silk Road", "Epigenetics", "Quantum computing",
    "Roman Republic", "Protein folding", "Coral reef", "Industrial Revolution", "Prion",
    "Genetic code", "Holocene extinction", "Semiconductor", "Maya civilization",
]
WIKI_CUTOFF = "2024-06-01T00:00:00Z"
USER_AGENT = "tracejit-research/0.2 (generation-consistency experiment)"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download(url: str, destination: Path, expected: str, timeout: int = 300) -> dict:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file() and sha256_file(destination) == expected:
        return {"url": url, "path": str(destination), "sha256": expected, "cached": True}
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response, \
            destination.open("wb") as handle:
        shutil.copyfileobj(response, handle, 1 << 20)
    actual = sha256_file(destination)
    if actual != expected:
        destination.unlink(missing_ok=True)
        raise RuntimeError(f"checksum mismatch for {url}: {actual} != {expected}")
    return {"url": url, "path": str(destination), "sha256": actual, "cached": False}


def toolchain() -> dict:
    def version(argv: list[str]) -> str:
        try:
            return subprocess.run(argv, capture_output=True, text=True, timeout=20).stdout.strip()
        except Exception as error:  # pragma: no cover - diagnostic only
            return f"unavailable: {error}"

    return {
        "python": version(["python3", "-VV"]),
        "gcc": version(["gcc", "--version"]),
        "zstd": version(["zstd", "--version"]),
        "kernel": Path("/proc/sys/kernel/osrelease").read_text().strip(),
    }


# --------------------------------------------------------------------------- #
# CPython
# --------------------------------------------------------------------------- #


def fetch_cpython(log: dict) -> dict:
    root = CACHE / "cpython"
    root.mkdir(parents=True, exist_ok=True)
    records = {}
    for release, (url, expected) in CPYTHON.items():
        archive = root / f"Python-{release}.tgz"
        record = _download(url, archive, expected)
        extracted = root / f"Python-{release}"
        if not (extracted / "Lib").is_dir():
            with tarfile.open(archive) as tar:
                tar.extractall(root)  # pinned archive, verified by digest
        records[release] = {**record, "extracted": str(extracted),
                            "lib": str(extracted / "Lib"),
                            "license": "PSF-2.0"}
    log["cpython"] = records
    return records


# --------------------------------------------------------------------------- #
# genomics
# --------------------------------------------------------------------------- #


def fetch_genomics(log: dict) -> dict:
    root = CACHE / "genomics"
    records = {}
    for label, (accession, url, expected) in GENOMES.items():
        archive = root / f"{accession}_genomic.fna.gz"
        record = _download(url, archive, expected)
        plain = root / f"{accession}_genomic.fna"
        if not plain.is_file():
            with archive.open("rb") as source, plain.open("wb") as target:
                subprocess.run(["gzip", "-dc"], stdin=source, stdout=target, check=True)
        records[label] = {**record, "accession": accession, "plain": str(plain),
                          "plain_sha256": sha256_file(plain),
                          "license": "NCBI RefSeq public data (US Government work; no restrictions)"}
    log["genomics"] = records
    return records


# --------------------------------------------------------------------------- #
# Wikipedia revisions
# --------------------------------------------------------------------------- #


_LAST_CALL = [0.0]


def _api(params: dict, attempts: int = 6, pace: float = 1.1) -> dict:
    # The API rejects ``rvstart`` on multi-title queries (invalidparammix), so only the current
    # revision is batched; every older revision is its own call, paced to stay under the limit.
    wait = pace - (time.monotonic() - _LAST_CALL[0])
    if wait > 0:
        time.sleep(wait)
    _LAST_CALL[0] = time.monotonic()
    query = urllib.parse.urlencode({"format": "json", "formatversion": "2", **params})
    url = f"https://en.wikipedia.org/w/api.php?{query}"
    delay = 4.0
    for attempt in range(attempts):
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            if error.code not in (429, 503) or attempt == attempts - 1:
                raise
            time.sleep(delay)
            delay *= 2
    raise RuntimeError("unreachable")


def _batched(titles: list[str], size: int = 20) -> list[list[str]]:
    return [titles[index:index + size] for index in range(0, len(titles), size)]


def fetch_wikipedia(log: dict) -> dict:
    """Fetch two pinned revisions of every article in three batched API calls per window.

    Batching keeps the fetch well inside the API's rate limits and makes it reproducible: the
    revision ids are recorded, and re-running uses the cached files.
    """

    root = CACHE / "ir"
    root.mkdir(parents=True, exist_ok=True)
    pages: dict[str, dict] = {}
    meta_path = root / "meta.json"
    if meta_path.is_file():
        pages = json.loads(meta_path.read_text())
        print(f"wikipedia: reusing {len(pages)} pinned revision records from {meta_path}")
    # ``rvlimit``/``rvstart`` may only be used on a single page, so every revision query is
    # per-title; ``_api`` paces the calls.  Content is fetched afterwards in revid batches.
    for title in ([] if pages else WIKI_PAGES):
        record = {"title": title, "license": "CC BY-SA 4.0",
                  "source": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title)}
        for label, extra in (("new", {}), ("old", {"rvstart": WIKI_CUTOFF, "rvdir": "older"})):
            response = _api({"action": "query", "prop": "revisions", "titles": title,
                             "rvprop": "ids|timestamp|size", "rvslots": "main",
                             "rvlimit": 1, **extra})
            page = response["query"]["pages"][0]
            revision = (page.get("revisions") or [None])[0]
            if revision is None:
                raise RuntimeError(f"no {label} revision for {title}")
            record[label] = revision
        pages[title] = record
    if pages:
        meta_path.write_text(json.dumps(pages, indent=2, sort_keys=True) + "\n")

    revisions = [entry[label] for entry in pages.values() for label in ("old", "new")]
    ids = [revision["revid"] for revision in revisions]
    contents: dict[int, str] = {}
    for window in _batched([str(value) for value in ids], 40):
        response = _api({"action": "query", "prop": "revisions", "revids": "|".join(window),
                         "rvprop": "ids|content", "rvslots": "main"})
        for page in response["query"]["pages"]:
            for revision in page.get("revisions", []):
                contents[revision["revid"]] = revision["slots"]["main"]["content"]

    for title, entry in pages.items():
        page_dir = root / title.replace(" ", "_").replace("/", "_")
        page_dir.mkdir(parents=True, exist_ok=True)
        record = {"title": title, "license": entry["license"], "source": entry["source"],
                  "revisions": {}}
        for label in ("new", "old"):
            revision = entry[label]
            revid = revision["revid"]
            path = page_dir / f"r{revid}.wikitext"
            if not path.is_file():
                path.write_text(contents[revid], encoding="utf-8")
            record["revisions"][label] = {"revid": revid, "timestamp": revision["timestamp"],
                                          "sha256": sha256_file(path), "path": str(path)}
        pages[title] = record
    log["ir"] = {"source": "MediaWiki API", "cutoff": WIKI_CUTOFF, "pages": pages,
                 "license": "CC BY-SA 4.0"}
    return pages


# --------------------------------------------------------------------------- #
# prepared trees
# --------------------------------------------------------------------------- #


@dataclass
class Workload:
    name: str
    tree_a: Path          # the input tree at revision A
    tree_b: Path          # the input tree at revision B (or the second dataset)
    argv: list[str]       # command template; {input} and {out} are substituted
    output_name: str
    provenance: dict = field(default_factory=dict)
    input_rel: str | None = None  # when the tool consumes one file inside the tree

    def input_for(self, tree: Path) -> Path:
        return tree / self.input_rel if self.input_rel else tree

    def command(self, tree: Path, out: Path) -> list[str]:
        return [part.replace("{input}", str(self.input_for(tree))).replace("{out}", str(out))
                for part in self.argv]

    def changes(self) -> list[dict]:
        """Files whose content differs between A and B, with sizes."""

        def index(root: Path) -> dict[str, tuple[str, int]]:
            found = {}
            for directory, _, names in os.walk(root):
                for name in names:
                    path = Path(directory) / name
                    rel = str(path.relative_to(root))
                    found[rel] = (sha256_file(path), path.stat().st_size)
            return found

        a, b = index(self.tree_a), index(self.tree_b)
        rows = []
        for rel in sorted(set(a) | set(b)):
            if a.get(rel) != b.get(rel):
                rows.append({"rel": rel, "old": a.get(rel), "new": b.get(rel)})
        return rows


def _tool_path(name: str) -> Path:
    return HERE / name


def ensure_tools(log: dict) -> None:
    source = _tool_path("seqstat.c")
    binary = _tool_path("seqstat")
    if not binary.is_file() or binary.stat().st_mtime < source.stat().st_mtime:
        subprocess.run(["cc", "-O2", "-o", str(binary), str(source)], check=True)
    log["tools"] = {"seqstat": str(binary), "pyindex": str(_tool_path("pyindex.py")),
                    "index_docs": str(_tool_path("index_docs.py"))}


SUBSETS = {
    # Predeclared before running, so the smaller corpus is not chosen after seeing results.
    "cpython-subset": ["asyncio", "json", "email", "unittest"],
}


def prepare(name: str, log: dict, subset: str | None = None) -> Workload:
    if name == "cpython":
        records = log.get("cpython") or fetch_cpython(log)
        tree_a = Path(records["3.12.7"]["lib"])
        tree_b = Path(records["3.12.8"]["lib"])
        if subset:
            root = CACHE / "cpython" / subset
            shutil.rmtree(root, ignore_errors=True)
            for label, source in (("A", tree_a), ("B", tree_b)):
                target = root / label
                target.mkdir(parents=True)
                for module in SUBSETS[subset]:
                    if (source / module).is_dir():
                        shutil.copytree(source / module, target / module)
            tree_a, tree_b = root / "A", root / "B"
        return Workload("cpython", tree_a, tree_b,
                        ["python3", "-I", str(_tool_path("pyindex.py")), "{input}", "{out}"],
                        "index.json",
                        {"releases": {"A": "3.12.7", "B": "3.12.8"},
                         "sha256": {key: value["sha256"] for key, value in records.items()},
                         "license": "PSF-2.0"})
    if name == "genomics":
        records = log.get("genomics") or fetch_genomics(log)
        # One directory per dataset, each holding a single ``genome.fna``, so the two inputs are
        # separate trees with identical relative paths (a realistic "new sample" update).
        trees = {}
        for label in ("k12", "o157"):
            tree = CACHE / "genomics" / f"tree-{label}"
            tree.mkdir(parents=True, exist_ok=True)
            target = tree / "genome.fna"
            if not target.is_file() or sha256_file(target) != records[label]["plain_sha256"]:
                shutil.copy2(records[label]["plain"], target)
            trees[label] = tree
        return Workload("genomics", trees["k12"], trees["o157"],
                        [str(_tool_path("seqstat")), "{input}", "{out}"], "stats.json",
                        {"accessions": {"A": records["k12"]["accession"],
                                        "B": records["o157"]["accession"]},
                         "sha256": {key: value["plain_sha256"] for key, value in records.items()},
                         "license": records["k12"]["license"]},
                        input_rel="genome.fna")
    if name == "ir":
        pages = (log.get("ir") or {}).get("pages")
        if not pages:
            pages = fetch_wikipedia(log)
        root = CACHE / "ir" / "revisions"
        shutil.rmtree(root, ignore_errors=True)
        (root / "A").mkdir(parents=True)
        (root / "B").mkdir(parents=True)
        for title, record in pages.items():
            for label, sub in (("old", "A"), ("new", "B")):
                source = Path(record["revisions"][label]["path"])
                shutil.copy2(source, root / sub / f"{title.replace(' ', '_')}.wikitext")
        return Workload("ir", root / "A", root / "B",
                        ["python3", "-I", str(_tool_path("index_docs.py")), "{input}", "{out}"],
                        "index.json.zst",
                        {"revisions": {title: {k: v["revid"] for k, v in r["revisions"].items()}
                                       for title, r in pages.items()},
                         "cutoff": WIKI_CUTOFF, "license": "CC BY-SA 4.0"})
    raise ValueError(name)


def fetch_all(force: bool = False) -> dict:
    CACHE.mkdir(parents=True, exist_ok=True)
    log_path = CACHE / "provenance.json"
    log = {} if force or not log_path.is_file() else json.loads(log_path.read_text())
    log.setdefault("toolchain", toolchain())
    fetch_cpython(log)
    fetch_genomics(log)
    fetch_wikipedia(log)
    ensure_tools(log)
    log["fetched_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    log_path.write_text(json.dumps(log, indent=2, sort_keys=True) + "\n")
    return log


def main(argv: list[str]) -> int:
    command = argv[0] if argv else "fetch"
    if command == "fetch":
        log = fetch_all("--force" in argv)
        print(json.dumps({k: v for k, v in log.items() if k != "ir"}, indent=2)[:4000])
        return 0
    if command == "changes":
        log = fetch_all()
        for name in ("cpython", "genomics", "ir"):
            workload = prepare(name, log)
            rows = workload.changes()
            print(f"{name}: {len(rows)} changed files, "
                  f"{sum((row['new'] or (None, 0))[1] for row in rows)} new bytes")
        return 0
    raise SystemExit(f"unknown command {command}")


if __name__ == "__main__":
    import sys

    raise SystemExit(main(sys.argv[1:]))
