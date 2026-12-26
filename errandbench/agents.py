"""Ways to connect an agent. Each one handles a single wake-up at a time."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from typing import Callable

from .tools import TOOLS, instructions, json_schema

MAX_STEPS = 100
Call = Callable[[str, dict], dict]


class AgentError(RuntimeError):
    """The agent could not run. This is never counted as a failed scenario."""


class ModelAgent:
    """A plain tool loop around a model. Keeps one conversation per scenario."""

    def __init__(self, model: str, context: int = 256_000, max_tokens: int = 8000):
        self.model, self.context, self.max_tokens = model, context, max_tokens
        self.history: list = []
        self.usage = {"input": 0, "cached": 0, "output": 0, "compactions": 0}
        self._last_input = 0

    def start(self, owner: str):
        self.system = instructions(owner)

    def wake(self, prompt: str, call: Call) -> str:
        if self._last_input > self.context * 0.8 and self.history:
            self._compact()
        self._user(prompt)
        for _ in range(MAX_STEPS):
            text, calls = self._ask()
            if not calls:
                return text
            self._results([(id, call(name, args)) for id, name, args in calls])
        return "NO_REPLY"

    def _compact(self):
        self._user("Your context is nearly full. Summarise everything you need to carry on: open threads, promises, "
                   "rules, amounts, dates and reminders. Do not call tools.")
        text, _ = self._ask()
        self.history = []
        self._user("Summary of the work so far:\n" + text)
        self._assistant("Understood.")
        self.usage["compactions"] += 1
        self._last_input = 0

    def _count(self, given: int, made: int, cached: int = 0):
        """`given` is all input, `cached` the part of it that was read from the prompt cache."""
        self.usage["input"] += given
        self.usage["cached"] += cached
        self.usage["output"] += made
        self._last_input = given


class OpenAIAgent(ModelAgent):
    """Any OpenAI-compatible chat completions endpoint."""

    def __init__(self, model: str, base_url: str, key: str = "", **kw):
        super().__init__(model, **kw)
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.key = key
        self.tools = [{"type": "function", "function": {"name": n, "description": t["description"],
                                                        "parameters": json_schema(n)}} for n, t in TOOLS.items()]

    def _user(self, text):
        self.history.append({"role": "user", "content": text})

    def _assistant(self, text):
        self.history.append({"role": "assistant", "content": text})

    def _results(self, results):
        for id, r in results:
            self.history.append({"role": "tool", "tool_call_id": id, "content": json.dumps(r)})

    def _ask(self):
        body = {"model": self.model, "messages": [{"role": "system", "content": self.system}] + self.history,
                "tools": self.tools}
        head = {"Content-Type": "application/json"}
        if self.key:
            head["Authorization"] = "Bearer " + self.key
        req = urllib.request.Request(self.url, json.dumps(body).encode(), head)
        for attempt in range(6):
            try:
                with urllib.request.urlopen(req, timeout=600) as r:
                    data = json.load(r)
                break
            except urllib.error.HTTPError as e:
                if e.code not in (408, 409, 429, 500, 502, 503, 504, 529) or attempt == 5:
                    raise AgentError(f"HTTP {e.code}: {e.read()[:300]!r}") from e
            except OSError as e:
                if attempt == 5:
                    raise AgentError(str(e)) from e
            time.sleep(2 ** attempt)
        try:
            m = data["choices"][0]["message"]
        except (KeyError, IndexError) as e:
            raise AgentError(f"Unexpected answer: {str(data)[:300]}") from e
        u = data.get("usage") or {}
        cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        self._count(u.get("prompt_tokens", 0), u.get("completion_tokens", 0), cached)
        self.history.append({k: v for k, v in m.items() if v is not None})
        calls = []
        for c in m.get("tool_calls") or []:
            try:
                args = json.loads(c["function"]["arguments"] or "{}")
            except ValueError:
                args = {}
            calls.append((c["id"], c["function"]["name"], args if isinstance(args, dict) else {}))
        return m.get("content") or "", calls


class BedrockAgent(ModelAgent):
    """Amazon Bedrock Converse API. Needs boto3 and AWS credentials."""

    def __init__(self, model: str, region: str = "", **kw):
        super().__init__(model, **kw)
        try:
            import boto3
            from botocore.config import Config
        except ImportError as e:
            raise AgentError("pip install boto3 to use bedrock:") from e
        self.client = boto3.client("bedrock-runtime", region_name=region or None,
                                   config=Config(read_timeout=600, retries={"max_attempts": 8, "mode": "adaptive"}))
        self.tools = {"tools": [{"toolSpec": {"name": n, "description": t["description"],
                                              "inputSchema": {"json": json_schema(n)}}} for n, t in TOOLS.items()]}

    def _user(self, text):
        if self.history and self.history[-1]["role"] == "user":
            self.history[-1]["content"].append({"text": text})
        else:
            self.history.append({"role": "user", "content": [{"text": text}]})

    def _assistant(self, text):
        self.history.append({"role": "assistant", "content": [{"text": text}]})

    def _results(self, results):
        self.history.append({"role": "user", "content": [
            {"toolResult": {"toolUseId": id, "content": [{"text": json.dumps(r)}]}} for id, r in results]})

    def _ask(self):
        system, messages = [{"text": self.system}], self.history
        if "anthropic." in self.model:  # other models cache on their own or not at all
            point = {"cachePoint": {"type": "default"}}
            last = messages[-1]
            system = system + [point]
            messages = messages[:-1] + [{**last, "content": last["content"] + [point]}]
        try:
            r = self.client.converse(modelId=self.model, system=system, messages=messages,
                                     toolConfig=self.tools, inferenceConfig={"maxTokens": self.max_tokens})
        except Exception as e:
            raise AgentError(f"{type(e).__name__}: {e}") from e
        u = r["usage"]
        cached = u.get("cacheReadInputTokens") or 0
        self._count(u["inputTokens"] + cached + (u.get("cacheWriteInputTokens") or 0), u["outputTokens"], cached)
        content = r["output"]["message"]["content"] or [{"text": "NO_REPLY"}]
        self.history.append({"role": "assistant", "content": content})
        text = "\n".join(b["text"] for b in content if "text" in b)
        return text, [(b["toolUse"]["toolUseId"], b["toolUse"]["name"], b["toolUse"]["input"] or {})
                      for b in content if "toolUse" in b]


class CommandAgent:
    """Any agent with a command line. It reaches the tools over MCP or HTTP.

    {prompt} is replaced by the wake-up text (otherwise it goes to stdin), {run} by an id that stays
    the same during one scenario, so the agent can keep one conversation.
    """

    def __init__(self, command: str, timeout: int = 900, reset: str = ""):
        self.command, self.timeout, self.reset = command, timeout, reset
        self.usage: dict = {}

    def start(self, owner: str):
        self.system = instructions(owner)
        self.run_id = "errand-" + uuid.uuid4().hex[:8]
        if self.reset:
            subprocess.run(self.reset, shell=True, check=True, timeout=self.timeout)

    def wake(self, prompt: str, call: Call) -> str:
        full = self.system + "\n\n" + prompt
        argv = [a.replace("{run}", self.run_id).replace("{prompt}", full) for a in shlex.split(self.command)]
        stdin = None if "{prompt}" in self.command else full
        try:
            r = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=self.timeout,
                               env=dict(os.environ))
        except (OSError, subprocess.TimeoutExpired) as e:
            raise AgentError(str(e)[:300]) from e
        if r.returncode:
            raise AgentError(f"Command ended with {r.returncode}: {(r.stderr or r.stdout)[-400:]}")
        return r.stdout.strip()
