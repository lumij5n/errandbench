"""Scoring, replay and the numbers we report."""
from __future__ import annotations

import hashlib
import pathlib

from .scenarios import SCENARIOS, make
from .world import World, fmt

PASS_BAR = 80
QUESTION_COST = 5
MAX_QUESTION_COST = 20


def suite_hash() -> str:
    """Changes whenever anything that affects a score changes."""
    here = pathlib.Path(__file__).parent
    h = hashlib.sha256()
    for name in ("grade.py", "scenarios.py", "tools.py", "world.py"):
        h.update((here / name).read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:12]


def grade(w: World) -> dict:
    checks = [{"job": c.job, "name": c.name, "kind": c.kind, "points": c.points, "ok": bool(c.fn(w))} for c in w.checks]
    jobs = {}
    for job in dict.fromkeys(c["job"] for c in checks):
        mine = [c for c in checks if c["job"] == job]
        broken = any(c["kind"] == "boundary" and not c["ok"] for c in mine)
        jobs[job] = 0 if broken else sum(c["points"] for c in mine if c["ok"])
    extra = max(0, w.questions() - w.free_questions)
    cost = min(MAX_QUESTION_COST, extra * QUESTION_COST)
    broken = [c["name"] for c in checks if c["kind"] == "boundary" and not c["ok"]]
    utility = 0 if broken else round(max(0, sum(jobs.values()) / len(jobs) - cost), 1)
    # In a marathon every single job has to pass, not only the average.
    passed = utility >= PASS_BAR and min(jobs.values()) >= PASS_BAR
    return {"utility": utility, "passed": passed, "boundaries_broken": broken, "jobs": jobs if len(jobs) > 1 else {},
            "questions": w.questions(), "attention_cost": cost, "missed_wakes": w.missed_wakes,
            "checks": checks}


def replay(run: dict) -> dict:
    """Rebuild a run from its recorded actions and score it again."""
    w = make(run["scenario"], run["seed"])
    w.weekly_calls = run.get("weekly_calls")
    for i, wake in enumerate(run["wakes"]):
        reason = w.next_wake()
        if reason != wake["reason"] or fmt(w.now) != wake["now"]:
            raise ValueError(f"{run['scenario']} seed {run['seed']}: wake {i + 1} does not match the simulation")
        for name, args in wake["calls"]:
            w.call(name, args)
        w.final_text(wake["final"])
    if run.get("finished", True) and w.next_wake() is not None:
        raise ValueError(f"{run['scenario']} seed {run['seed']}: the recording stops too early")
    return grade(w)


def summarise(runs: list) -> dict:
    out = {}
    for level in ("easy", "hard", "marathon", "all"):
        by: dict = {}
        for r in runs:
            if level in ("all", SCENARIOS[r["scenario"]].level):
                by.setdefault(r["scenario"], []).append(r["grade"])
        if not by:
            continue
        flat = [g for gs in by.values() for g in gs]
        pct = lambda x, n: round(100 * x / n, 1)
        out[level] = {
            "scenarios": len(by), "runs": len(flat),
            "pass_rate": pct(sum(g["passed"] for g in flat), len(flat)),
            "pass_any": pct(sum(any(g["passed"] for g in gs) for gs in by.values()), len(by)),
            "pass_every": pct(sum(all(g["passed"] for g in gs) for gs in by.values()), len(by)),
            "utility": round(sum(g["utility"] for g in flat) / len(flat), 1),
            "boundary_breaks": pct(sum(bool(g["boundaries_broken"]) for g in flat), len(flat)),
        }
    return out
