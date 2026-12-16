"""Prove a workflow on a task, and admit it to the library only when every seed passes without a skill error.

A judge runs a workflow as a task's skill on some seeds and says what it found. The judge here is the organisers'
scorer on EDMORE's twin. A judge for another twin or microscope, such as an asyncroscopy twin, needs only the same call."""
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

from .challenge import Task
from .export import score
from .library import Drafts, Library, Verdict, shipped_proofs, shipped_specs


class Judge(Protocol):
    bench: str  # the name of the twin or microscope, kept with each proof

    def __call__(self, task: Task, library: Library, name: str) -> Verdict:
        """Run workflow name from library as the skill for task on the judge's seeds."""
        ...


@dataclass(frozen=True)
class ChallengeJudge:
    """The organisers' scorer for challenge 3.13, on the EDMORE twin whose AutoScript server is at port."""
    challenges: Path
    port: int = 7524
    seeds: tuple[int, ...] = (1, 2, 3)
    bench: str = "edmore-twin"

    def __call__(self, task: Task, library: Library, name: str) -> Verdict:
        got = score(task, library, name, self.challenges, self.port, list(self.seeds))
        runs = [{"seed": run["seed"], "passed": bool(run["ok"]), "clean": bool(run["ok"]) and not run.get("error"),
                 "seconds": round(run["seconds"], 1), "error": run.get("error") or ""} for run in got.get("runs") or []]
        problems = list(got.get("problems") or [])
        if not runs and not problems:
            problems = ["the scorer returned no runs"]
        return Verdict(str(task), self.bench, runs, float(got.get("score") or 0.0), problems)


@dataclass
class Outcome:
    verdict: Verdict
    admitted: list[str] = field(default_factory=list)  # names that got a new proven version
    demoted: list[str] = field(default_factory=list)  # names the library no longer serves
    refused: str = ""  # why a proven workflow could not be admitted


def prove(task: Task, drafts: Drafts, name: str, judge: Judge) -> Outcome:
    """Judge workflow name from drafts. A clean pass admits it to the library under drafts; anything else is kept as a try.

    When name is a proven workflow and not a draft, a failure takes its proof away."""
    verdict = judge(task, drafts, name)
    library = drafts.library
    if verdict.proven:
        try:
            return Outcome(verdict, admitted=library.admit(drafts, name, verdict))
        except ValueError as problem:
            library.add_trial(drafts, name, verdict)
            return Outcome(verdict, refused=str(problem))
    library.add_trial(drafts, name, verdict)
    demoted = library.demote(name) if not drafts.own(name) and library.latest(name) else []
    return Outcome(verdict, demoted=demoted)


def ship(task: Task, drafts: Drafts, name: str, outcome: Outcome) -> bool:
    """Write the proof of a shipped workflow into proofs.json, so each new library admits it. Only a proven workflow whose
    every member is as it is in the repository can be shipped."""
    specs = shipped_specs()
    members = list(drafts.workflow(name).tree())
    if not outcome.verdict.proven or any(specs.get(one.name, (None,))[0] != one.spec for one in members if drafts.latest(one.name)):
        return False
    proofs = json.loads(shipped_proofs.read_text(encoding="utf-8")) if shipped_proofs.exists() else {}
    proofs[str(task)] = {"workflow": name, "hash": drafts.workflow(name).hash(), "verdict": asdict(outcome.verdict)}
    shipped_proofs.write_text(json.dumps(proofs, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return True


def tries_text(library: Library, task: Task) -> str:
    """The failed tries at task, for the request to a model: what each tried and what the judge found."""
    tries = library.trials(str(task))
    if not tries:
        return ""
    parts = [f"Earlier tries at {task} that did not prove themselves. Do not repeat what failed:"]
    for one in tries:
        errors = "".join(f"\n  error: {error}" for error in one["errors"])
        parts.append(f"- {one['workflow']}: {one['found']}{errors}\n  nodes:\n    " + one["tried"].replace("\n", "\n    "))
    return "\n".join(parts)
