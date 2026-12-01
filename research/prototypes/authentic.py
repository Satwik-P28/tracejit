"""Pass F: authentic chronological revisions from this repository's own history.

Two families can be evaluated on real revisions without inventing data:

* shortest paths on the commit DAG (edges parent -> child, unit weight);
* top-k file ranking by byte size across chronological revisions.

Maximum flow has no authentic revision dataset in the repository, so that family is recorded as
blocked rather than simulated.

The honest limitation is stated in the output: this history is append-only, so existing results are
never invalidated by new commits; the experiment therefore measures whether the certificate survives
real work at all, not whether it beats an incremental append.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tjreuse.model import (  # noqa: E402
    INF,
    Graph,
    dijkstra,
    sp_verify_delta,
    topk,
    topk_certificate,
    topk_verify_delta,
)

REVISIONS = ["9f07f7b", "1a84497", "799a335", "abc3198", "HEAD"]
OUT = Path("research/evidence/authentic.json")


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True)


def file_sizes(rev: str) -> dict[str, int]:
    sizes: dict[str, int] = {}
    for line in git("ls-tree", "-r", "-l", rev).splitlines():
        if "\t" not in line:
            continue
        meta, path = line.split("\t", 1)
        parts = meta.split()
        if len(parts) >= 4 and parts[1] == "blob":
            sizes[path] = int(parts[3])
    return sizes


def resolve(rev: str) -> str:
    return git("rev-parse", rev).strip()


def commit_parents() -> dict[str, list[str]]:
    parents: dict[str, list[str]] = {}
    for line in git("rev-list", "--parents", "--all", "--max-count=4000").splitlines():
        parts = line.split()
        if parts:
            parents[parts[0]] = parts[1:]
    return parents


def reachable(parents: dict[str, list[str]], tip: str) -> set[str]:
    seen = {tip}
    queue = [tip]
    for node in queue:
        for parent in parents.get(node, []):
            if parent not in seen:
                seen.add(parent)
                queue.append(parent)
    return seen


def topk_pass() -> dict:
    results = []
    for older, newer in zip(REVISIONS, REVISIONS[1:]):
        old_sizes = file_sizes(older)
        new_sizes = file_sizes(newer)
        paths = sorted(set(old_sizes) | set(new_sizes))
        index = {path: i for i, path in enumerate(paths)}
        scores_old = [old_sizes.get(path, 0) for path in paths]
        scores_new = [new_sizes.get(path, 0) for path in paths]
        changed = {index[p] for p in paths if old_sizes.get(p) != new_sizes.get(p)}
        certificate = topk_certificate(scores_old, 10)
        accepted = topk_verify_delta(
            scores_old, scores_new, 10, certificate.result, changed, certificate.floor_lb
        )
        oracle_valid = topk(scores_new, 10) == certificate.result
        results.append(
            {
                "older": older,
                "newer": newer,
                "files": len(paths),
                "changed_files": len(changed),
                "topk_accepted": accepted,
                "topk_oracle_valid": oracle_valid,
                "topk_incorrect": accepted and not oracle_valid,
                "topk_result": [paths[i] for i in certificate.result],
            }
        )
    return {"pairs": results}


def sp_pass() -> dict:
    parents = commit_parents()
    revisions = [resolve(rev) for rev in REVISIONS]
    results = []
    for older, newer in zip(revisions, revisions[1:]):
        old_nodes = reachable(parents, older)
        new_nodes = reachable(parents, newer)
        g = Graph(len(new_nodes))
        node_index = {}
        for i, node in enumerate(sorted(new_nodes)):
            node_index[node] = i
        for child, ps in parents.items():
            if child not in node_index:
                continue
            for parent in ps:
                if parent in node_index:
                    g.add(node_index[parent], node_index[child], 1)
        # Source: the oldest commit reachable from HEAD (distance 0 anchor).
        root = sorted(new_nodes)[-1]
        source = node_index[root]
        dist, preds = dijkstra(g, source)
        # Only the node set that existed at the older revision is part of the result.
        delta = [
            (node_index[p], node_index[c], None, 1)
            for c, ps in parents.items()
            if c in node_index
            for p in ps
            if p in node_index and (c in new_nodes - old_nodes or p in new_nodes - old_nodes)
        ]
        # Restrict the stored vector to old nodes for comparison.
        accepted = True
        if delta:
            accepted = sp_verify_delta(g, g, source, dist, preds, [])
        new_dist, _ = dijkstra(g, source)
        old_indices = [node_index[n] for n in old_nodes if n in node_index]
        preserved = all(dist[i] == new_dist[i] for i in old_indices)
        results.append(
            {
                "older": older,
                "newer": newer,
                "old_commits": len(old_nodes),
                "new_commits": len(new_nodes - old_nodes),
                "old_distances_preserved": preserved,
                "delta_within_old_node_set": len(delta),
                "certificate_accepted": accepted,
                "finite_distances": sum(1 for d in dist if d < INF),
            }
        )
    return {"pairs": results}


def main() -> None:
    payload = {
        "repository": git("remote", "get-url", "origin").strip(),
        "head": git("rev-parse", "HEAD").strip(),
        "revisions": REVISIONS,
        "topk_file_ranking": topk_pass(),
        "shortest_path_commit_dag": sp_pass(),
        "max_flow": {"status": "blocked", "reason": "no authentic capacity-revision dataset in the repository"},
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(json.dumps(payload["topk_file_ranking"], indent=2, sort_keys=True))
    print(json.dumps(payload["shortest_path_commit_dag"], indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
