# Evidence ledger

- `evidence.sqlite` — the index (append-only bundles, decisions, checksums).
- `store/` — content-addressed bundle objects, one file per digest.

Both are git-ignored: they are rebuildable and would bloat the repository. What is
committed instead is the compact evidence they produce:

- `evidence/campaign/*.json` — every campaign's raw observations
- `reports/*.md` — the generated research artifacts
- `state/latest.json` / `state/latest.md` — the supervisor interface
- `knowledge/*` — recovered history with provenance

Regenerate a ledger from scratch:

```bash
python3 research/evolution/bin/tracejit-evolve init
python3 research/evolution/campaigns.py --campaign E   # bootstraps discover + verify
python3 research/evolution/bin/tracejit-evolve audit
```

`audit` verifies every object digest, reports missing bundles and corrupt objects,
and refuses to pass when the protected manifest does not match the code.
