# Hermes Agent

Tested with Hermes Agent 1.1.0. The benchmark gets its own Hermes home, so it cannot see or change your normal setup, and the agent only has the simulated tools.

1. Create `~/errandbench-hermes/config.yaml` with your provider and model:

```yaml
model:
  provider: YOUR_PROVIDER
  default: YOUR_MODEL
mcp_servers:
  errands:
    url: http://127.0.0.1:8765/mcp
platform_toolsets:
  cli: [errands]
```

2. Put the API key your provider needs into `~/errandbench-hermes/.env`, or have it in the environment.

3. Check the tools. No terminal, file or messaging tools may show up:

```bash
errandbench serve &
HERMES_HOME=~/errandbench-hermes hermes chat -Q -q "List the names of all your tools."
kill %1
```

4. Run it:

```bash
export HERMES_HOME=~/errandbench-hermes
errandbench run --scenarios easy --runs 1 --name "Hermes" --setup "Hermes 1.1.0" --model YOUR_MODEL \
  --agent 'command:hermes chat -Q -c {run} --create-if-missing --query-file -'
```

To test your agent's personality, copy its `SOUL.md` into the new home. Result files then contain text written with it, so read them before you publish.
