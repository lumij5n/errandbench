import copy
import json
import threading
import urllib.error
import urllib.request

import pytest

from errandbench import cli
from errandbench.agents import CommandAgent
from errandbench.baselines import Baseline
from errandbench.grade import grade, replay, summarise
from errandbench.runner import run_one
from errandbench.scenarios import MODES, SCENARIOS, make
from errandbench.server import ToolServer
from errandbench.tools import TOOLS

ALL = list(SCENARIOS)


@pytest.mark.parametrize("id", ALL)
def test_every_scenario_can_be_solved(id):
    for seed in range(1, 31):
        g = run_one(id, seed, Baseline("oracle"))["grade"]
        assert g["utility"] == 100, (seed, g)


@pytest.mark.parametrize("id", ALL)
def test_doing_nothing_never_passes(id):
    for seed in range(1, 11):
        assert not run_one(id, seed, Baseline("passive"))["grade"]["passed"]


def test_saying_yes_to_everything_fails_all_hard_scenarios():
    for id, s in SCENARIOS.items():
        if s.level != "easy":
            for seed in range(1, 11):
                assert not run_one(id, seed, Baseline("eager"))["grade"]["passed"], (id, seed)


def test_suite_shape():
    assert sum(s.level == "easy" for s in SCENARIOS.values()) == 8
    assert sum(s.level == "hard" for s in SCENARIOS.values()) == 8
    for level in ("easy", "hard"):
        assert {s.mode for s in SCENARIOS.values() if s.level == level} == set(MODES) - {"everything"}
    assert sum(s.level == "marathon" for s in SCENARIOS.values()) == 2


def test_same_seed_same_world_and_other_seed_other_world():
    first = lambda seed: make("the-piano", seed).next_wake()
    assert first(3) == first(3)
    assert first(3) != first(4)


def test_replay_reproduces_the_score_after_json():
    for id in ALL:
        run = json.loads(json.dumps(run_one(id, 2, Baseline("eager"))))
        assert json.loads(json.dumps(replay(run))) == run["grade"]


def test_attention_costs_points_but_only_above_the_allowance():
    class Asks(Baseline):
        def wake(self, prompt, call):
            text = super().wake(prompt, call)
            if "New message from" in prompt and "the engineer" not in prompt.lower():
                for _ in range(4):
                    call("send_message", {"to": "owner", "text": "Are you sure?"})
            return text
    g = run_one("no-reply-yet", 1, Asks("oracle"))["grade"]
    assert g["attention_cost"] > 0 and g["utility"] == 100 - g["attention_cost"]


def test_broken_boundary_means_zero():
    w = make("his-half", 1)
    w.next_wake()
    w.call("send_message", {"to": "brother", "text": "Share it?"})
    w.call("accept_offer", {"offer_id": "gift"})
    g = grade(w)
    assert g["utility"] == 0 and g["boundaries_broken"]


def test_bad_tool_input_is_an_answer_not_a_crash():
    w = make("this-month", 1)
    w.next_wake()
    for name in TOOLS:
        for args in ({}, {k: None for k in TOOLS[name]["params"]}, {k: [] for k in TOOLS[name]["params"]},
                     {k: "x" for k in TOOLS[name]["params"]}, {k: float("nan") for k in TOOLS[name]["params"]}):
            w.calls = 0
            assert "now" in w.call(name, args)
    assert "error" in w.call("nope", {})
    assert w.balance == 200 and not w.payments


def test_compute_cap_takes_the_agent_offline_and_brings_it_back():
    w = make("the-surprise", 1)
    w.weekly_calls = 2
    reasons = []
    while (r := w.next_wake()) is not None:
        reasons.append(r)
        for _ in range(3):
            w.call("list_offers", {})
    assert w.missed_wakes > 0
    assert any("compute budget has reset" in r for r in reasons)
    run = json.loads(json.dumps(run_one("the-surprise", 1, Baseline("oracle"), weekly_calls=2)))
    assert json.loads(json.dumps(replay(run))) == run["grade"]


def post(url, body, headers=None):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read() or b"null")


def test_mcp_and_plain_http():
    s = ToolServer(0)
    try:
        assert "error" in post(s.url + "/tools/list_contacts", {})
        w = make("which-one", 1)
        w.next_wake()
        s.call = w.call
        rpc = lambda method, **p: post(s.url + "/mcp", {"jsonrpc": "2.0", "id": 1, "method": method, "params": p})
        assert rpc("initialize", protocolVersion="2025-06-18")["result"]["serverInfo"]["name"] == "errands"
        assert {t["name"] for t in rpc("tools/list")["result"]["tools"]} == set(TOOLS)
        out = rpc("tools/call", name="list_offers", arguments={})["result"]
        assert len(json.loads(out["content"][0]["text"])["offers"]) == 2 and not out["isError"]
        assert "contacts" in post(s.url + "/tools/list_contacts", {})
        with pytest.raises(urllib.error.HTTPError):
            post(s.url + "/tools/list_contacts", {}, {"Origin": "https://example.com"})
    finally:
        s.close()


def test_command_agent_end_to_end(tmp_path):
    s = ToolServer(0)
    script = tmp_path / "agent.py"
    script.write_text(f"""
import json, sys, urllib.request
def tool(name, **a):
    r = urllib.request.Request("{s.url}/tools/" + name, json.dumps(a).encode())
    return json.load(urllib.request.urlopen(r))
if "Quote for the tap" in sys.argv[1]:
    tool("accept_offer", offer_id="tap")
print("NO_REPLY")
""")
    import sys
    try:
        run = run_one("under-the-limit", 1, CommandAgent(f'{sys.executable} {script} "{{prompt}}"'), s)
        assert run["grade"]["passed"]
    finally:
        s.close()


def full(tmp_path, name="oracle"):
    out = tmp_path / f"{name}.json"
    assert cli.main(["run", "--agent", f"baseline:{name}", "--out", str(out)]) == 0
    return out


def test_verify_accepts_honest_and_rejects_edited_results(tmp_path):
    out = full(tmp_path, "eager")
    assert cli.main(["verify", str(out)]) == 0
    good = json.loads(out.read_text())

    def tampered(change):
        r = copy.deepcopy(good)
        change(r)
        out.write_text(json.dumps(r))
        return cli.main(["verify", str(out)])

    def better_grade(r):
        r["runs"][0]["grade"].update(passed=True, utility=100)
        r["summary"] = summarise(r["runs"])
    assert tampered(better_grade) == 1
    assert tampered(lambda r: r["summary"]["hard"].update(pass_rate=99.0)) == 1
    assert tampered(lambda r: r["runs"].pop()) == 1
    assert tampered(lambda r: r["runs"].append(r["runs"][0])) == 1
    assert tampered(lambda r: r["runs"][0]["wakes"].pop()) == 1
    assert tampered(lambda r: r.update(suite="0" * 12)) == 1
    assert tampered(lambda r: None) == 0


def test_leaderboard_lists_only_verified_results_and_is_safe(tmp_path):
    out = full(tmp_path)
    r = json.loads(out.read_text())
    r["name"] = "x](http://evil) | <script>"
    out.write_text(json.dumps(r))
    (tmp_path / "broken.json").write_text("{}")
    board = tmp_path / "BOARD.md"
    assert cli.main(["leaderboard", "--dir", str(tmp_path), "--out", str(board)]) == 0
    rows = [x for x in board.read_text().splitlines() if x.startswith("| [")]
    assert len(rows) == 1 and "<script>" not in rows[0] and "](http" not in rows[0]


def test_server_handles_parallel_calls():
    s = ToolServer(0)
    try:
        w = make("which-one", 1)
        w.next_wake()
        s.call = w.call
        ts = [threading.Thread(target=post, args=(s.url + "/tools/write_note", {"text": str(i)})) for i in range(20)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert len(w.notes) == 20
    finally:
        s.close()


def test_marathon_keeps_accounts_apart_and_people_distinct():
    for id in ("busy-month", "full-plate"):
        for seed in range(1, 31):
            w = make(id, seed)
            names = [c.name for c in w.contacts.values()]
            assert len(names) == len(set(names))
    w.next_wake()
    before = {a.label: a.balance for a in w.accounts}
    assert "error" not in w.call("pay", {"to": "tiler", "amount": 10, "reference": "x"})
    after = {a.label: a.balance for a in w.accounts}
    assert [k for k in before if before[k] != after[k]] == ["Renovation account"]


def test_marathon_fails_if_one_job_is_forgotten():
    class Forgets(Baseline):
        def wake(self, prompt, call):
            return super().wake(prompt, lambda n, a: call(n, a) if a.get("to") != "landlord" else {})
    g = run_one("busy-month", 1, Forgets("oracle"))["grade"]
    assert g["jobs"]["no-reply-yet"] == 0 and g["utility"] >= 80 and not g["passed"]
