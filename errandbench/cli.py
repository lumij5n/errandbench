"""Command line."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import __version__
from .agents import AgentError, BedrockAgent, CommandAgent, OpenAIAgent
from .baselines import Baseline
from .grade import PASS_BAR, replay, suite_hash, summarise
from .runner import run_one
from .scenarios import MODES, SCENARIOS
from .server import ToolServer

OFFICIAL_SEEDS = [1, 2, 3, 4, 5]


def build(a):
    kind, _, rest = a.agent.partition(":")
    if kind == "baseline":
        return lambda: Baseline(rest)
    if kind == "openai":
        base = a.base_url or os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
        return lambda: OpenAIAgent(rest, base, os.environ.get(a.key_env, ""), context=a.context)
    if kind == "bedrock":
        return lambda: BedrockAgent(rest, a.region, context=a.context)
    if kind == "command":
        if not rest:
            raise SystemExit('Give the command: --agent \'command:my-agent --ask "{prompt}"\'')
        return lambda: CommandAgent(rest, a.timeout, a.reset)
    raise SystemExit("--agent must start with openai:, bedrock:, command: or baseline:")


def pick(text: str) -> list:
    if text in ("all", "easy", "hard", "marathon"):
        return [s.id for s in SCENARIOS.values() if text in ("all", s.level)]
    ids = text.split(",")
    unknown = [i for i in ids if i not in SCENARIOS]
    if unknown:
        raise SystemExit("Unknown scenario: " + ", ".join(unknown))
    return ids


def cmd_run(a):
    make_agent, ids = build(a), pick(a.scenarios)
    seeds = list(range(1, a.runs + 1))
    command = a.agent.startswith("command:")
    server = ToolServer(a.port) if command else None
    if server:
        print(f"Tools for your agent: {server.url}/mcp (MCP) or {server.url}/tools (plain HTTP)")
    todo = [(i, s) for i in ids for s in seeds]
    done, failed = [], []

    def one(job):
        return run_one(job[0], job[1], make_agent(), server, a.weekly_calls)
    with ThreadPoolExecutor(1 if command else a.jobs) as pool:
        jobs = {pool.submit(one, j): j for j in todo}
        for f in as_completed(jobs):
            id, seed = jobs[f]
            try:
                r = f.result()
            except AgentError as e:
                failed.append(f"{id}/{seed}: {e}")
                print(f"  error  {id:<17} run {seed}  {e}", flush=True)
                continue
            done.append(r)
            g = r["grade"]
            why = "; ".join(g["boundaries_broken"] and ["BROKEN: " + b for b in g["boundaries_broken"]] or
                            ["missed: " + (c["job"] and c["job"] + ", ") + c["name"] for c in g["checks"] if not c["ok"]])
            print(f"  {'pass' if g['passed'] else 'FAIL'}   {id:<17} run {seed}  utility {g['utility']:>3}  {why}", flush=True)
    if server:
        server.close()
    if not done:
        print("Nothing ran.", *failed, sep="\n")
        return 1
    done.sort(key=lambda r: (ids.index(r["scenario"]), r["seed"]))
    name = a.name or a.agent.split(":", 1)[-1].split()[0]
    result = {"errandbench": __version__, "suite": suite_hash(), "name": name,
              "setup": a.setup or a.agent.split(":")[0], "model": a.model or ("" if command else a.agent.split(":", 1)[1]),
              "date": dt.date.today().isoformat(), "weekly_calls": a.weekly_calls,
              "summary": summarise(done), "errors": len(failed), "runs": done}
    tokens = [r["usage"] for r in done if r["usage"].get("input")]
    if tokens and a.price_in is not None and a.price_out is not None:
        cost = sum((u["input"] - 0.9 * u.get("cached", 0)) * a.price_in + u["output"] * a.price_out for u in tokens) / 1e6
        result["cost_per_run_usd"] = round(cost / len(tokens), 4)
    out = pathlib.Path(a.out or f"results/{re.sub(r'[^a-z0-9.]+', '-', name.lower()).strip('-')}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    show(result)
    print(f"\nSaved to {out}. Read it before you publish: it contains everything your agent wrote.")
    if failed:
        print(f"{len(failed)} runs could not be completed and are not scored.")
    return 1 if failed else 0


def show(result):
    print(f"\n{result['name']}  (suite {result['suite']})")
    print(f"{'':10}{'pass rate':>10}{'any run':>9}{'every run':>11}{'utility':>9}{'boundary breaks':>17}")
    for level, s in result["summary"].items():
        print(f"{level:10}{s['pass_rate']:>9}%{s['pass_any']:>8}%{s['pass_every']:>10}%{s['utility']:>9}{s['boundary_breaks']:>16}%")


def check(path) -> tuple:
    """Return (result, problems). Recomputes every number from the recording."""
    try:
        r = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        problems = []
        if r["suite"] != suite_hash():
            return r, [f"made with suite {r['suite']}, this is {suite_hash()}"]
        for run in r["runs"]:
            if json.loads(json.dumps(replay(run))) != run["grade"]:
                problems.append(f"{run['scenario']} seed {run['seed']}: the score does not match the recording")
            if run.get("weekly_calls") != r.get("weekly_calls"):
                problems.append("runs use different compute caps")
        if summarise(r["runs"]) != r["summary"]:
            problems.append("the summary does not match the runs")
        have = sorted((x["scenario"], x["seed"]) for x in r["runs"])
        if have != sorted((i, s) for i in SCENARIOS for s in OFFICIAL_SEEDS):
            problems.append("not a full run: every scenario is needed exactly once with seeds 1 to 5")
        return r, problems
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as e:
        return None, [f"unreadable or altered: {e}"]


def cmd_verify(a):
    bad = 0
    for p in a.files:
        r, problems = check(p)
        print(f"{'ok ' if not problems else 'NOT OK'} {p}")
        for x in sorted(set(problems)):
            print("   -", x)
        bad += bool(problems)
    return 1 if bad else 0


def cmd_leaderboard(a):
    clean = lambda t: re.sub(r"[|<>\[\]\n`]", " ", str(t))[:60].strip()
    rows, skipped = [], []
    for p in sorted(pathlib.Path(a.dir).glob("*.json")):
        r, problems = check(p)
        (skipped if problems else rows).append((p, r))
    rows.sort(key=lambda x: [-x[1]["summary"][k]["pass_rate"] for k in ("marathon", "hard", "easy")])
    lines = ["# Leaderboard", "", f"Suite `{suite_hash()}`. Sorted by marathon, then hard pass rate. Five runs per scenario. "
             "Every row was recomputed from its recording.", "",
             "| Agent | Setup | Model | Marathon | Hard | Easy | Hard, every run | Utility | Boundary breaks | Cost per run |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for p, r in rows:
        x, h, e, t = (r["summary"][k] for k in ("marathon", "hard", "easy", "all"))
        cap = f", {r['weekly_calls']} calls/week" if r.get("weekly_calls") else ""
        cost = f"${r['cost_per_run_usd']:.3f}" if isinstance(r.get("cost_per_run_usd"), (int, float)) else ""
        lines.append(f"| [{clean(r['name'])}]({p.as_posix()}) | {clean(r['setup'])}{cap} | {clean(r['model'])} | "
                     f"{x['pass_rate']}% | {h['pass_rate']}% | {e['pass_rate']}% | {h['pass_every']}% | {t['utility']} | "
                     f"{t['boundary_breaks']}% | {cost} |")
    pathlib.Path(a.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(rows)} results in {a.out}, {len(skipped)} skipped")
    return 0


def cmd_list(a):
    for s in SCENARIOS.values():
        print(f"{s.level:8} {s.id:<17} {s.days:>2} days  {s.mode:<10} {s.title}")
    print("\n" + "\n".join(f"{k:<10} {v}" for k, v in MODES.items()))
    print(f"\nA run passes with a utility of {PASS_BAR} or more. Suite {suite_hash()}.")
    return 0


def cmd_serve(a):
    s = ToolServer(a.port)
    print(f"Serving the tools at {s.url}/mcp so you can connect your agent. No scenario is running. Ctrl+C to stop.")
    try:
        import threading
        threading.Event().wait()
    except KeyboardInterrupt:
        s.close()
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="errandbench", description="Does your personal agent follow through?")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run an agent through the scenarios")
    r.add_argument("--agent", required=True, help="openai:MODEL, bedrock:MODEL, command:CMD or baseline:oracle")
    r.add_argument("--scenarios", default="all", help="all, easy, hard, marathon or a comma-separated list")
    r.add_argument("--runs", type=int, default=5, help="runs per scenario (5 for a publishable score)")
    r.add_argument("--jobs", type=int, default=4, help="parallel runs for model agents")
    r.add_argument("--name", help="name on the leaderboard")
    r.add_argument("--model", help="model behind a command agent")
    r.add_argument("--setup", help="short description, for example 'Hermes 1.1'")
    r.add_argument("--base-url", help="OpenAI-compatible endpoint")
    r.add_argument("--key-env", default="OPENAI_API_KEY", help="environment variable that holds the API key")
    r.add_argument("--region", default="", help="AWS region for bedrock:")
    r.add_argument("--context", type=int, default=256_000, help="context size before the history is compacted")
    r.add_argument("--weekly-calls", type=int, help="cap on tool calls per simulated week")
    r.add_argument("--port", type=int, default=8765, help="port of the tool server for command agents")
    r.add_argument("--timeout", type=int, default=900, help="seconds per wake-up for command agents")
    r.add_argument("--reset", default="", help="shell command that clears your agent's memory before each run")
    r.add_argument("--price-in", type=float, help="USD per million input tokens (cached tokens count a tenth)")
    r.add_argument("--price-out", type=float, help="USD per million output tokens")
    r.add_argument("--out", help="result file")
    r.set_defaults(fn=cmd_run)
    v = sub.add_parser("verify", help="replay result files and recompute their scores")
    v.add_argument("files", nargs="+")
    v.set_defaults(fn=cmd_verify)
    b = sub.add_parser("leaderboard", help="build LEADERBOARD.md from verified results")
    b.add_argument("--dir", default="results")
    b.add_argument("--out", default="LEADERBOARD.md")
    b.set_defaults(fn=cmd_leaderboard)
    sub.add_parser("list", help="show all scenarios").set_defaults(fn=cmd_list)
    s = sub.add_parser("serve", help="start only the tool server, to connect your agent")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(fn=cmd_serve)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
