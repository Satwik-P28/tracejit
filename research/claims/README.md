# Research queue and evidence receipts (v1)

GitHub issue comments are the durable work-in-progress queue. A scoped task ID
links an issue, one owner, a branch and a file. Agents append an action receipt
after every real change, including partial progress, or a concrete attempted
action and error. Before starting, read the issue and its latest comments,
check current branch/PR head and resume the next missing action. A 404 on a
planned new path means create_file only after confirming the repository and
branch are accessible. Never treat a missing path as a verified permission error.

Research claims are versioned in research/claims/<task-id>.json. The issue can
move faster than the reviewed manifest; the latter advances only by PR and
must preserve the complete prefix. Run:
    python scripts/research_receipt_gate.py --self-test
    python scripts/research_receipt_gate.py
    python scripts/research_receipt_gate.py --base <exact-previous-commit>
The JSON audit gives the canonical protocol SHA-256. Record that digest and
the actual candidate SHA, separate execution SHA, run/job/artifact ID, raw
artifact digest, executed command and outcome at each evidence stage.
Different run IDs for execution, verification and reproduction are required.
The candidate author must not be the independent verifier. Distinct actor
labels are a bookkeeping guard, not authenticated identities.

The protocol freezes hypothesis, scope, baseline, oracle, acceptance, budget,
partition, stopping rule and reproduction procedure. A changed hypothesis or
protocol gets a new task, preserving the negative result. Store raw measurements,
dependency/environment manifests and hashes in runner artifacts; link from
issue and manifest. Do not embed sensitive data. Benchmark full setup, memory,
and runtime costs, with random paired blocks and independent fresh runner
measurements, effect sizes and intervals. Report exact counts and uncertainty.
Use development-only search and a separately frozen prospective confirmation
set; repeated exposed holdout is not independent confirmation.

The gate checks receipt shape, frozen history and staged evidence references.
It DOES NOT download artifacts or authenticate roles, certify proofs, validate
novelty or measure speed. Independent reviewers must retrieve raw evidence,
inspect job steps and verify the named oracle and negative controls. The
workflow's success is not scientific promotion. Internal clean replay does not
constitute independent human replication. External submission remains human
authorized only. Preserve existing repository and branch protection rules.
