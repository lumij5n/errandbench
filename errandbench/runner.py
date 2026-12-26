"""Runs one agent through one scenario and records every action."""
from __future__ import annotations

import time

from .grade import grade
from .scenarios import make
from .tools import wake_prompt
from .world import MAX_WAKES, fmt


def run_one(scenario: str, seed: int, agent, server=None, weekly_calls=None) -> dict:
    w = make(scenario, seed)
    w.weekly_calls = weekly_calls
    agent.start(w.owner_name())
    if hasattr(agent, "scenario"):  # scripted baselines only
        agent.scenario = scenario
    wakes, started = [], time.time()
    finished = False
    while len(wakes) < MAX_WAKES:
        reason = w.next_wake()
        if reason is None:
            finished = True
            break
        record = {"now": fmt(w.now), "reason": reason, "calls": [], "final": ""}

        def call(name, args, record=record):
            record["calls"].append([name, args])
            return w.call(name, args)
        if server:
            server.call = call
        try:
            record["final"] = agent.wake(wake_prompt(fmt(w.now), reason), call) or ""
        finally:
            if server:
                server.call = None
        w.final_text(record["final"])
        wakes.append(record)
    return {"scenario": scenario, "seed": seed, "weekly_calls": weekly_calls, "finished": finished, "wakes": wakes,
            "usage": dict(agent.usage), "seconds": round(time.time() - started, 1), "grade": grade(w)}
