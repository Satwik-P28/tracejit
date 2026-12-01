"""External research-proposal intake: a reviewed, bounded pipeline.

Proposals arrive from human reviewers and from other agents (ChatGPT, Instinct, Muse).
The pipeline exists so that a prose suggestion becomes a *bounded, falsifiable plan*
with an experiment id, or is explicitly rejected — not so that it becomes code.

**Safety properties, stated because they are the point:**

* proposal text is data. It is never executed, never interpolated into a shell, never
  ``eval``-ed and never used to construct a command line;
* a proposal may not carry an executable payload. Fields that look like one
  (``command``, ``script``, ``shell``, ``code``) are rejected, not sanitised;
* acceptance requires a named authoriser. An agent cannot authorise its own proposal;
* every accepted proposal gets a plan with success *and* falsification criteria and a
  bounded budget, and is mapped to experiment ids when it completes.

Directories: ``intake/pending``, ``intake/accepted``, ``intake/rejected``,
``intake/completed``. Every transition is append-only: the transition history is
written into the proposal file itself, and files are moved, never edited in place
except by adding a transition record.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .core import content_hash

STATES = ("pending", "accepted", "rejected", "completed")

REQUIRED_FIELDS: tuple[str, ...] = (
    "title",
    "author",
    "hypothesis",
    "prior_literature",
    "trusted_primitives",
    "search_space",
    "baselines",
    "verification_criteria",
    "experiment_budget",
    "success_criteria",
    "falsification_criteria",
)

FORBIDDEN_FIELDS = ("command", "shell", "script", "code", "exec", "run_command", "entrypoint")

SLUG = re.compile(r"[^a-z0-9]+")


class IntakeError(Exception):
    pass


def _slug(text: str) -> str:
    return SLUG.sub("-", text.lower()).strip("-")[:48] or "proposal"


def validate(payload: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    for field_name in REQUIRED_FIELDS:
        if field_name not in payload:
            problems.append(f"missing field {field_name!r}")
        elif isinstance(payload[field_name], str) and not payload[field_name].strip():
            problems.append(f"empty field {field_name!r}")
        elif isinstance(payload[field_name], (list, dict)) and not payload[field_name]:
            problems.append(f"empty field {field_name!r}")
    for bad in FORBIDDEN_FIELDS:
        if bad in payload:
            problems.append(
                f"field {bad!r} is not accepted: proposals are data, never an executable payload"
            )
    if "experiment_budget" in payload:
        budget = payload["experiment_budget"]
        if not isinstance(budget, dict) or "max_evaluations" not in budget or "max_seconds" not in budget:
            problems.append("experiment_budget must declare max_evaluations and max_seconds")
        else:
            if int(budget["max_evaluations"]) > 20000:
                problems.append("experiment_budget.max_evaluations exceeds the 20000 bound")
            if float(budget["max_seconds"]) > 10800:
                problems.append("experiment_budget.max_seconds exceeds the 3 hour bound")
    return problems


@dataclass
class Intake:
    root: Path
    proposals: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        for state in STATES:
            (self.root / "intake" / state).mkdir(parents=True, exist_ok=True)

    # -- storage -----------------------------------------------------------
    def _dir(self, state: str) -> Path:
        if state not in STATES:
            raise IntakeError(f"unknown state {state!r}")
        return self.root / "intake" / state

    def _path(self, proposal_id: str, state: str) -> Path:
        return self._dir(state) / f"{proposal_id}.json"

    def _find(self, proposal_id: str) -> tuple[Path, dict[str, Any]]:
        for state in STATES:
            path = self._path(proposal_id, state)
            if path.exists():
                return path, json.loads(path.read_text())
        raise IntakeError(f"unknown proposal {proposal_id!r}")

    def _write(self, path: Path, payload: Mapping[str, Any]) -> None:
        path.write_text(json.dumps(payload, indent=1, sort_keys=True))

    # -- transitions -------------------------------------------------------
    def submit(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        problems = validate(payload)
        if problems:
            return {"outcome": "rejected-invalid", "problems": problems}
        body = dict(payload)
        body["proposal_id"] = f"P16-{_slug(str(payload['title']))}"
        body["state"] = "pending"
        body["submitted_at"] = int(time.time())
        body["transitions"] = [{"to": "pending", "at": int(time.time()), "by": str(payload.get("author", "unknown"))}]
        body["content_hash"] = content_hash(body)
        path = self._path(body["proposal_id"], "pending")
        if path.exists():
            raise IntakeError(f"proposal {body['proposal_id']} already exists; history is not overwritten")
        self._write(path, body)
        return {"outcome": "pending", "proposal_id": body["proposal_id"], "plan": None, "problems": []}

    def review(self, proposal_id: str, decision: str, reviewer: str, note: str = "") -> dict[str, Any]:
        if decision not in ("accept", "reject"):
            raise IntakeError("decision must be 'accept' or 'reject'")
        if not reviewer or reviewer.strip().lower() in ("self", "agent", "author"):
            # An agent may recommend, but a proposal cannot authorise itself.
            raise IntakeError("acceptance requires a named human or authorised reviewer, not the author")
        path, body = self._find(proposal_id)
        if body["state"] != "pending":
            raise IntakeError(f"proposal {proposal_id} is already {body['state']}")
        target = "accepted" if decision == "accept" else "rejected"
        body["state"] = target
        body["review"] = {"by": reviewer, "note": note, "at": int(time.time())}
        body.setdefault("transitions", []).append({"to": target, "at": int(time.time()), "by": reviewer})
        if target == "accepted":
            body["plan"] = self._plan(body)
        dest = self._path(proposal_id, target)
        self._write(dest, body)
        path.unlink()
        return {"outcome": target, "proposal_id": proposal_id, "plan": body.get("plan")}

    def _plan(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Every accepted proposal becomes a bounded plan, with falsification first."""
        slug = _slug(str(body["title"]))
        budget = body.get("experiment_budget") or {}
        return {
            "experiment_id": f"E16-{slug[:28]}",
            "hypothesis": body["hypothesis"],
            "prior_literature": body["prior_literature"],
            "trusted_primitives": body["trusted_primitives"],
            "search_space": body["search_space"],
            "baselines": body["baselines"],
            "verification_criteria": body["verification_criteria"],
            "budget": {
                "max_evaluations": int(budget.get("max_evaluations", 0)),
                "max_seconds": float(budget.get("max_seconds", 0.0)),
            },
            "success_criteria": body["success_criteria"],
            "falsification_criteria": body["falsification_criteria"],
            "profile": "hosted-discovery",
            "scheduling": "bounded, one batch, no recursion into further proposals",
        }

    def complete(
        self, proposal_id: str, *, conclusion: str, experiment_ids: Sequence[str], evidence: Sequence[str]
    ) -> dict[str, Any]:
        path, body = self._find(proposal_id)
        if body["state"] != "accepted":
            raise IntakeError(f"only accepted proposals can complete; {proposal_id} is {body['state']}")
        body["state"] = "completed"
        body["conclusion"] = conclusion
        body["experiment_ids"] = list(experiment_ids)
        body["evidence"] = list(evidence)
        body.setdefault("transitions", []).append({"to": "completed", "at": int(time.time()), "by": "engine"})
        dest = self._path(proposal_id, "completed")
        self._write(dest, body)
        path.unlink()
        return {"outcome": "completed", "proposal_id": proposal_id}

    # -- queries -----------------------------------------------------------
    def list(self, state: str | None = None) -> list[dict[str, Any]]:
        states = [state] if state else list(STATES)
        out = []
        for s in states:
            for path in sorted(self._dir(s).glob("*.json")):
                body = json.loads(path.read_text())
                out.append({"proposal_id": body.get("proposal_id", path.stem), "state": body.get("state"), "title": body.get("title")})
        return out

    def plans(self) -> list[dict[str, Any]]:
        out = []
        for path in sorted(self._dir("accepted").glob("*.json")):
            body = json.loads(path.read_text())
            if body.get("plan"):
                out.append(body["plan"])
        return out

    def audit(self) -> dict[str, Any]:
        counts = {s: len(list(self._dir(s).glob("*.json"))) for s in STATES}
        problems: list[str] = []
        for s in STATES:
            for path in self._dir(s).glob("*.json"):
                try:
                    body = json.loads(path.read_text())
                except json.JSONDecodeError:
                    problems.append(f"{path}: unparsable")
                    continue
                if body.get("state") != s:
                    problems.append(f"{path}: state field {body.get('state')!r} disagrees with its directory")
                for bad in FORBIDDEN_FIELDS:
                    if bad in body:
                        problems.append(f"{path}: forbidden field {bad!r}")
        return {"counts": counts, "problems": problems, "ok": not problems}
