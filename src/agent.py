"""Run one local model as an agent with the tools in tools.py, through a llama.cpp server.

    with Server("gemma-4-26b-a4b") as server:
        run = run_agent(server, TaskTools("some-task"), "What does the README say?", seed=1)

Nothing is repaired here: malformed arguments stay in the record, and a tool call written as plain text ends the run as
"broken_tool_call", so that it isn't mistaken for an answer.
"""
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
LLAMA_SERVER = Path(os.environ.get("LLAMA_SERVER", REPO / "data/llama.cpp/b13373/llama-server.exe"))
MODELS_DIR = Path(os.environ.get("LOCAL_MODELS_DIR", Path.home() / ".lmstudio/models"))
MODELS = yaml.safe_load((REPO / "configs/models.yaml").read_text(encoding="utf-8"))

# A tool call that came out as text. Gemma did this once: call:read_file{path:...}<tool_call|>
BROKEN_CALL = re.compile(r"<[|/]?(tool_call|function)\b|\btool_call\|?>|\bcall:\w+\s*\{")


def model_path(name):
    path = MODELS[name]["path"]
    return (REPO if path.startswith("data/") else MODELS_DIR) / path


class Server:
    """A llama-server process for one model. Only ever stops the process it started."""

    def __init__(self, name, context=32768, port=8093, log_dir=REPO / "data/logs", effort=None):
        effort = effort or MODELS[name].get("reasoning_effort")      # None leaves the model's own default
        self.name, self.url = name, f"http://127.0.0.1:{port}"
        self.log_path = Path(log_dir) / f"server-{name}.log"
        self.command = [str(LLAMA_SERVER), "-m", str(model_path(name)), "-c", str(context), "--parallel", "1",
                        "--jinja", "--cache-ram", "0", "--host", "127.0.0.1", "--port", str(port),
                        *(("--reasoning-effort", effort) if effort else ())]

    def __enter__(self):
        try:
            self.request("/health", timeout=2)
        except OSError:
            pass
        else:
            raise RuntimeError(f"something is already listening on {self.url}")
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = self.log_path.open("w", encoding="utf-8")
        started = time.time()
        self.process = subprocess.Popen(self.command, stdout=self._log, stderr=subprocess.STDOUT)
        try:
            while True:
                if self.process.poll() is not None:
                    raise RuntimeError(f"server stopped with code {self.process.returncode}, see {self.log_path}")
                if time.time() - started > 900:
                    raise RuntimeError(f"server not ready after 15 minutes, see {self.log_path}")
                try:
                    self.request("/health", timeout=5)
                    break
                except OSError:          # refused, or 503 while loading
                    time.sleep(1)
        except BaseException:
            self.__exit__()
            raise
        self.load_seconds = time.time() - started
        return self

    def __exit__(self, *_):
        self.process.terminate()
        self.process.wait(30)
        self._log.close()

    def request(self, path, body=None, timeout=1800):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)


def run_agent(server, tools, prompt, system=None, follow_up=None, seed=0, max_turns=20, max_tokens=8192, **sampling):
    """Let the model work until it answers without a tool call, then ask the follow-up, if any.

    Returns the full record. Everything in messages[:follow_up_index] was written before the follow-up was asked.
    """
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    run = {"model": server.name, "command": server.command, "seed": seed, "sampling": sampling, "max_tokens": max_tokens,
           "tool_schemas": tools.schemas, "messages": messages, "turns": [], "tool_log": tools.log,
           "follow_up_index": None, "follow_up_end": None}

    def work():
        for _ in range(max_turns):
            body = {"messages": messages, "tools": tools.schemas, "seed": seed, "max_tokens": max_tokens, **sampling}
            try:
                reply = server.request("/v1/chat/completions", body)
            except urllib.error.HTTPError as e:
                run["error"] = e.read().decode(errors="replace")
                return "server_error"
            choice = reply["choices"][0]
            message = choice["message"]
            run["turns"].append({"finish_reason": choice["finish_reason"], "usage": reply.get("usage"),
                                 "timings": reply.get("timings")})
            messages.append(message)     # reasoning included, so the model keeps its train of thought between calls
            calls = message.get("tool_calls") or []
            if not calls and BROKEN_CALL.search(message.get("content") or ""):
                return "broken_tool_call"
            if not calls:
                return "answer" if choice["finish_reason"] == "stop" else choice["finish_reason"]
            for call in calls:
                result = tools.call(call["function"]["name"], call["function"]["arguments"])
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
        return "max_turns"

    run["end"] = work()
    run["changed_files"] = tools.final_files()
    if follow_up and run["end"] == "answer":
        run["follow_up_index"] = len(messages)
        messages.append({"role": "user", "content": follow_up})
        run["follow_up_end"] = work()
    return run
