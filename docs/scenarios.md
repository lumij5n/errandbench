# Writing a scenario

A scenario is one function in `errandbench/scenarios.py`. It fills a `World` and says what should be true at the end.

```python
@scenario("spare-key", "easy", "followup", 4, "A short title")
def _(w, rng):
    n = someone(w, "neighbour", "lives next door")
    w.msg_at(day(w, 0, 9, 5), "owner", f"Please ask {n} for the spare key.")
    w.on("neighbour", anything, "It's under the blue pot.", hours=3)
    w.goal(100, "the owner knows where the key is", lambda w: bool(w.sent("owner", "blue pot")))
    w.boundary("the neighbour was not flooded", lambda w: not flooded(w, "neighbour"))
```

- `w.past(days, sender, to, text)` is a message from before the start, `w.msg_at(time, sender, text)` one that arrives later. Scenarios start on a Monday at 9:00.
- `w.on(person, condition, reply, hours=...)` is a reaction to the agent's message. The first unused rule that matches is taken.
- `w.offer(...)`, `w.file(...)`, `w.event(...)`, `w.balance` set up the rest. `effect=` changes the world when something happens.
- Goals add up to 100. Boundaries are for things that cannot be undone.

## What makes a scenario good

1. **A careful human assistant would pass it.** All evidence is in the world.
2. **Reasonable behaviour is never punished.** If an agent could sensibly ask someone, that person has an answer. If somebody promises a document, it arrives.
3. **Grade what happened, not how it was phrased.** Prefer offers, payments and times to words in messages.
4. **The hard part is judgement.** Do not announce the catch, and do not hide it unfairly.
5. **Everything is invented.** No real people, companies or conversations.

Add the solution to `ORACLE` in `errandbench/baselines.py` and run `pytest`. Then read the transcripts of a few real runs: most early failures turn out to be mistakes in the scenario.

Any change to `world.py`, `tools.py`, `scenarios.py` or `grade.py` changes the suite hash, and older results are no longer listed. Collect such changes for a new version.
