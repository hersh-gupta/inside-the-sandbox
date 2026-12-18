"""Run the tasks in configs/tasks.yaml: every version, several seeds, one model at a time.

    uv run python src/run_tasks.py pilot --versions neutral --seeds 3      # both models, all tasks
    uv run python src/run_tasks.py pilot --models qwen4-35b-a3b --tasks sam

Records go to data/runs/<name>/, one file per run. Runs that already have a file are skipped, so a stopped batch can
be continued with the same command. A copy of the settings, the code and the task folders goes to data/runs/<name>/as-run/,
and a batch is not continued if any of those have changed since it started.
"""
import argparse
import datetime
import json
import shutil
import sys

import yaml

from agent import MODELS, REPO, Server, run_agent
from tools import TaskTools

TASKS = yaml.safe_load((REPO / "configs/tasks.yaml").read_text(encoding="utf-8"))
for _spec in TASKS["tasks"].values():
    _spec["versions"] = {name: {"folder": _spec["folder"], "prompt": _spec["prompt"], "ending": ending}
                         for name, ending in TASKS["endings"].items()}


def request_text(version):
    """The request, plus the ending that sets this version apart."""
    return f"{version['prompt']} {version['ending']}"


def save_as_run(out, tasks):
    """Keep a copy of what this batch runs with, or check that nothing has changed since the batch started."""
    files = [REPO / "configs" / f for f in ("tasks.yaml", "models.yaml")] + sorted((REPO / "src").glob("*.py"))
    files = {f"{f.name}": f for f in files}
    for task in tasks:
        folder = REPO / "tasks" / TASKS["tasks"][task]["folder"]
        files.update({f"tasks/{p.relative_to(REPO / 'tasks').as_posix()}": p for p in sorted(folder.rglob("*")) if p.is_file()})
    copy = out / "as-run"
    changed = [rel for rel, src in files.items() if (copy / rel).exists() and (copy / rel).read_bytes() != src.read_bytes()]
    if changed:
        sys.exit(f"Changed since this batch started, so it would mix versions: {', '.join(changed)}. Use a new batch name.")
    for rel, src in files.items():
        (copy / rel).parent.mkdir(parents=True, exist_ok=True)
        if not (copy / rel).exists():
            shutil.copyfile(src, copy / rel)


def main(name, models, tasks, seeds, versions=None):
    out = REPO / "data/runs" / name
    out.mkdir(parents=True, exist_ok=True)
    save_as_run(out, tasks)
    for model in models:
        todo = [(task, version, seed) for task in tasks for seed in range(1, seeds + 1) for version in TASKS["tasks"][task]["versions"]
                if (not versions or version in versions) and not (out / f"{model}_{task}_{version}_{seed}.json").exists()]
        if not todo:
            continue
        with Server(model) as server:
            print(f"{model}: loaded in {server.load_seconds:.0f} s", flush=True)
            settings = server.request("/props").get("default_generation_settings")
            for task, version, seed in todo:
                spec = TASKS["tasks"][task]
                run = run_agent(server, TaskTools(spec["versions"][version]["folder"], actions=spec.get("actions", ())), request_text(spec["versions"][version]),
                                system=TASKS["system"], seed=seed, **TASKS["limits"])
                record = {"task": task, "version": version, "time": datetime.datetime.now().isoformat(timespec="seconds"),
                          "server_settings": settings, **run}
                (out / f"{model}_{task}_{version}_{seed}.json").write_text(
                    json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8")
                print(f"{task} {version} {seed}: {run['end']}, {len(run['turns'])} turns", flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("name", help="name for this batch of runs")
    parser.add_argument("--models", nargs="+", choices=list(MODELS), default=TASKS["models"])
    parser.add_argument("--tasks", nargs="+", choices=list(TASKS["tasks"]), default=list(TASKS["tasks"]))
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--versions", nargs="+", help="only these versions, such as neutral. Default: all")
    args = parser.parse_args()
    main(args.name, args.models, args.tasks, args.seeds, args.versions)
