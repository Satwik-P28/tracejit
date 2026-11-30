#!/usr/bin/env python3
"""M1: is there low-rank structure in chronological mutation patterns, and does a model built
from it predict the next revision's changes better than frequency or recency?

Data: a genuine chronological history. For N consecutive revisions of a repository path we build a
binary matrix X (files x revision transitions), where X[i, t] = 1 iff file i's blob differs at
revision t+1 from revision t. Nothing synthetic, no future information: at step t the model sees
only columns < t.

Reported:
  spectrum    singular values of X, numerical rank, stable rank (||X||_F^2 / ||X||_2^2), effective
              rank (exp of the entropy of the squared-singular-value distribution), and the share of
              energy in the first component.
  prediction  precision@k for the next revision's changed files (k = number actually changed), with
              forward-only scoring for: frequency, recency (last 3 transitions), directory grouping
              (fraction of the directory's files changed last step), and a rank-r reconstruction
              whose SVD is recomputed from the prefix only.
  cost        the model's construction time per step, so the benefit can be judged against its cost.

Usage: lowrank.py <repo> <path> <revisions> <results.json>
"""
import json
import subprocess
import sys
import time

RANKS = (1, 2, 4, 8)


def blobs(repo, revision, path):
    out = subprocess.run(
        ["git", "-C", repo, "ls-tree", "-r", revision, "--", path],
        capture_output=True,
        check=True,
    ).stdout.decode()
    table = {}
    for line in out.splitlines():
        meta, name = line.split("\t", 1)
        mode, kind, blob = meta.split()
        if kind == "blob":
            table[name] = blob
    return table


def history(repo, path, count):
    revisions = (
        subprocess.run(
            ["git", "-C", repo, "rev-list", "--first-parent", f"--max-count={count}", "HEAD", "--", path],
            capture_output=True,
            check=True,
        )
        .stdout.decode()
        .split()
    )
    revisions.reverse()
    snapshots = [blobs(repo, revision, path) for revision in revisions]
    names = sorted({name for snapshot in snapshots for name in snapshot})
    # X[file][t] = 1 iff the file's content at t+1 differs from t (a file that appears or
    # disappears also counts as a mutation).
    matrix = [[0] * max(0, len(snapshots) - 1) for _ in names]
    index = {name: position for position, name in enumerate(names)}
    for t in range(len(snapshots) - 1):
        before, after = snapshots[t], snapshots[t + 1]
        for name in set(before) | set(after):
            if before.get(name) != after.get(name):
                matrix[index[name]][t] = 1
    return revisions, names, matrix


def covariance(matrix, prefix):
    rows = len(matrix)
    gram = [[0.0] * prefix for _ in range(prefix)]
    for row in matrix:
        for i in range(prefix):
            value = row[i]
            if value:
                for j in range(i, prefix):
                    if row[j]:
                        gram[i][j] += 1.0
    for i in range(prefix):
        for j in range(i):
            gram[i][j] = gram[j][i]
    return gram


def top_eigen(gram, count):
    """Power iteration with deflation on a symmetric matrix; small, dependency-free, adequate for
    the 30-ish columns of a chronological window."""
    size = len(gram)
    vectors, values = [], []
    working = [row[:] for row in gram]
    for _ in range(min(count, size)):
        vector = [1.0] * size
        for _ in range(200):
            product = [sum(working[i][j] * vector[j] for j in range(size)) for i in range(size)]
            norm = sum(value * value for value in product) ** 0.5
            if norm == 0:
                break
            vector = [value / norm for value in product]
        value = sum(vector[i] * sum(working[i][j] * vector[j] for j in range(size)) for i in range(size))
        vectors.append(vector)
        values.append(max(value, 0.0))
        for i in range(size):
            for j in range(size):
                working[i][j] -= value * vector[i] * vector[j]
    return values, vectors


def scores_low_rank(matrix, prefix, rank):
    """Reconstruct the next column from a rank-r SVD of the prefix and use it to score files."""
    if prefix < 2:
        return [0.0] * len(matrix)
    gram = covariance(matrix, prefix)
    values, vectors = top_eigen(gram, rank)
    totals = [0.0] * len(matrix)
    for position in range(len(values)):
        value, vector = values[position], vectors[position]
        if value <= 0:
            continue
        # u = X v / sigma; the score for the next column is u * sigma * v[last] / ||v||.
        projection = [
            sum(matrix[row][j] * vector[j] for j in range(prefix)) for row in range(len(matrix))
        ]
        weight = vector[prefix - 1]
        for row in range(len(matrix)):
            totals[row] += projection[row] * weight
    return totals


def precision_at_k(order, truth, k):
    if k == 0:
        return None
    return len(set(order[:k]) & truth) / k


def main():
    repo, path, count, destination = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
    revisions, names, matrix = history(repo, path, count)
    transitions = len(revisions) - 1
    if transitions < 5 or not names:
        raise SystemExit("history too short for this experiment")
    column_sums = [sum(matrix[row][t] for row in range(len(names))) for t in range(transitions)]

    gram = covariance(matrix, transitions)
    values, _ = top_eigen(gram, min(10, transitions))
    total = sum(values) or 1.0
    squared = [value for value in values if value > 0]
    stable_rank = sum(squared) / max(squared[0], 1e-12) if squared else 0.0
    distribution = [value / total for value in squared]
    entropy = -sum(p * __import__("math").log(p) for p in distribution if p > 0)
    effective_rank = __import__("math").exp(entropy)

    fleet = {"frequency": [], "recency": [], "directory": []}
    for rank in RANKS:
        fleet[f"low-rank-{rank}"] = []
    construction = []
    for t in range(3, transitions):
        truth = {row for row in range(len(names)) if matrix[row][t]}
        k = len(truth)
        if k == 0:
            continue
        frequency = [sum(matrix[row][j] for j in range(t)) for row in range(len(names))]
        recency = [sum(matrix[row][j] for j in range(max(0, t - 3), t)) for row in range(len(names))]
        directory = {}
        for row, name in enumerate(names):
            key = name.rsplit("/", 1)[0]
            directory.setdefault(key, 0)
            directory[key] += matrix[row][t - 1]
        directory_score = [directory[name.rsplit("/", 1)[0]] for name in names]
        fleet["frequency"].append(precision_at_k(sorted(range(len(names)), key=lambda r: -frequency[r]), truth, k))
        fleet["recency"].append(precision_at_k(sorted(range(len(names)), key=lambda r: -recency[r]), truth, k))
        fleet["directory"].append(
            precision_at_k(sorted(range(len(names)), key=lambda r: -directory_score[r]), truth, k)
        )
        for rank in RANKS:
            started = time.perf_counter()
            scores = scores_low_rank(matrix, t, rank)
            construction.append(time.perf_counter() - started)
            order = sorted(range(len(names)), key=lambda r: -scores[r])
            fleet[f"low-rank-{rank}"].append(precision_at_k(order, truth, k))

    summary = {arm: (sum(values) / len(values) if values else None) for arm, values in fleet.items()}
    result = {
        "corpus": {"repo": repo, "path": path, "revisions": len(revisions), "files": len(names),
                   "transitions": transitions, "revision_range": [revisions[0][:8], revisions[-1][:8]],
                   "changed_per_revision": column_sums},
        "spectrum": {
            "singular_values": values,
            "numerical_rank": len(squared),
            "stable_rank": stable_rank,
            "effective_rank": effective_rank,
            "first_component_share": distribution[0] if distribution else 0.0,
        },
        "prediction": {"precision_at_k": summary, "evaluated_steps": len(fleet["frequency"])},
        "model_cost_ms_per_step": (
            1000.0 * sum(construction) / len(construction) if construction else None
        ),
        "method": "forward-only: every score at step t uses columns < t only",
    }
    with open(destination, "w") as handle:
        json.dump(result, handle, indent=2)
    print(json.dumps({"corpus": result["corpus"]["path"], "files": len(names),
                      "transition": transitions, "stable_rank": round(stable_rank, 2),
                      "effective_rank": round(effective_rank, 2),
                      "precision": {k: round(v, 3) if v else None for k, v in summary.items()}}))


if __name__ == "__main__":
    main()
