"""TraceJIT Phase 15 — autonomous verified algorithm discovery.

Standard library only (Python 3.12). Deterministic, no network, no filesystem
access from candidate programs, no process creation.

The research engine is deliberately isolated from TraceJIT's production
correctness boundary: nothing under ``research/evolution`` is linked into or
executed by the Rust crates.
"""

__version__ = "0.15.0"
SCHEMA_VERSION = 1
