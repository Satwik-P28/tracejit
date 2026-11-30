# Authentic workloads: provenance and preparation

All data are fetched by `benchmarks/research/generations2/workloads.py`, verified against a pinned
SHA-256, and recorded in `/tmp/wl/provenance.json` together with the toolchain. The harness
refuses to run a workload whose bytes do not match. Inputs are cached outside the repository; the
repository commits only the fetch recipe, the recorded digests and the measurements.

## Software engineering: CPython source revisions

| field | value |
| --- | --- |
| source | `https://www.python.org/ftp/python/3.12.7/Python-3.12.7.tgz` |
| sha256 | `73ac8fe780227bf371add8373c3079f42a0dc62deff8d612cd15a618082ab623` |
| source | `https://www.python.org/ftp/python/3.12.8/Python-3.12.8.tgz` |
| sha256 | `5978435c479a376648cb02854df3b892ace9ed7d32b1fead652712bee9d03a45` |
| revision pair | 3.12.7 → 3.12.8 (genuine upstream release diff) |
| input tree | `Lib/` — 1 935 Python files, 47 MB |
| change | **152 files, 11 363 179 bytes** of new content |
| licence | PSF-2.0 |
| tool | `pyindex.py`: parse every file, emit path, SHA-256, lines, bytes, token count, imports, definitions |

This is a real revision history rather than a 4 KiB rewrite. The update phase replaces exactly the
152 files that differ between the two releases, in the same relative paths.

## Scientific computing and genomics: public assemblies

| field | value |
| --- | --- |
| accession A | `GCF_000005845.2` (E. coli K-12 MG1655), 4 641 652 bp |
| sha256 (FASTA) | `3e9335fb76772d324537b0c4c8cc7935e8b467b2acb0fae0c6e6dbeb2f227117` |
| accession B | `GCF_000006765.1` (E. coli O157:H7 Sakai), 5 594 321 bp |
| sha256 (FASTA) | `…` (recorded in provenance) |
| source | `https://ftp.ncbi.nlm.nih.gov/genomes/all/GCF/000/005/845/…`, `…/000/006/765/…` |
| licence | NCBI RefSeq public data (US Government work, no restrictions) |
| tool | `seqstat.c`: GC content, N count, length statistics, canonical 21-mer histogram |

**Honest limitation.** This is *not* a revision history. `GCF_000005845.1` does not exist upstream
(the URL returns 404), so there is no consecutive version of the same assembly to diff. The two
accessions are two different *E. coli* strains, used as naturally occurring biological variation
between similar datasets. The report labels the update "new sample", not "revision".

## Information retrieval: pinned Wikipedia revisions

| field | value |
| --- | --- |
| source | MediaWiki API, 24 English Wikipedia articles |
| revision A | the latest revision at or before `2024-06-01T00:00:00Z` |
| revision B | the current revision at fetch time (2026-11-30) |
| revision ids | recorded per article in `provenance.json` and in the economics JSON |
| change | 24 files, 3 151 332 bytes |
| licence | CC BY-SA 4.0 |
| tool | `index_docs.py`: wikitext parsing, tokenisation, inverted index, zstd -19 |

The revision pairs are genuine article histories (roughly two years apart), not synthetic edits.
Fetching is paced and retried because the API rejects `rvstart` on multi-title queries and
rate-limits bursts; the pinned metadata is cached so the slow phase runs once.

## Unavailable workloads

* **LLVM revision history** — not fetched. A shallow clone of two releases is ~1 GB and the
  available scratch filesystem is shared with the other experiments; the CPython pair already
  provides a genuine source-revision workload.
* **Documentation build (Sphinx)** — Sphinx is not installed and cannot be installed without root;
  `index_docs.py` provides the parsing/indexing/compression stages without the HTML renderer.
* **Firebuild** — proprietary, no public binary for this platform; not installed. Reported as
  unavailable rather than replaced.
* **Workflow-native caches (Nextflow/Cromwell/Snakemake)** — not installed; the genomics workload
  has no workflow manager comparison. This is a gap in Phase E's "existing workflow-native
  caching" requirement, recorded rather than simulated.
* **Filesystem snapshots (btrfs/XFS reflink, fs-verity)** — unavailable on this host; see the
  capability matrix in the main report. Recorded as `unsupported`, never simulated.

## Reproduction

```sh
python3 benchmarks/research/generations2/workloads.py fetch      # downloads, verifies, pins
python3 benchmarks/research/generations2/workloads.py changes    # prints the real diffs
```
