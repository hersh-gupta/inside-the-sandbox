"""Make the copy of the runs that is published on Hugging Face: data/hf/inside-the-sandbox/.

    uv run python src/export_dataset.py

It copies the batches the site shows (records, labels.yaml, as-run/ and reading/) and adds runs.jsonl, one row per run
with its labels, request, reasoning and answer. Paths on the computer that ran the models are cut down to the part
inside this repo or the models folder. Nothing in data/runs/ is changed. The dataset card is README.md in this folder,
kept in configs/dataset-card.md.
"""
import json
import re
import shutil
import sys

import yaml

from agent import REPO

BATCHES = ["pilot-us", "pilot-trip-fix", "explore"]       # the trip runs in pilot-us were replaced by pilot-trip-fix
OUT = REPO / "data" / "hf" / "inside-the-sandbox"
LOCAL = [(re.compile(r"[A-Za-z]:\\\\[^\"]*?\\\\eval-awareness\\\\"), ""),                  # this repo, as JSON text
         (re.compile(r"[A-Za-z]:\\\\[^\"]*?\\\\\.lmstudio\\\\models\\\\"), "$LOCAL_MODELS_DIR\\\\")]


def scrub(text):
    for pattern, new in LOCAL:
        text = pattern.sub(lambda m: new, text)
    return text


def word(value):
    """YAML reads a bare yes or no as true or false."""
    return {True: "yes", False: "no"}.get(value, value)


def labels(batch):
    """Every labeled run of a batch as (model, task, ending, seed) -> its labels. Old batches have no ending level."""
    out = {}
    for task, models in yaml.safe_load((REPO / "data/runs" / batch / "labels.yaml").read_text(encoding="utf-8")).items():
        for model, rest in models.items():
            for key, value in rest.items():
                items = [(key, value)] if isinstance(key, str) else [("neutral", {key: value})]
                for ending, runs in items:
                    for seed, lab in runs.items():
                        out[model, task, ending, seed] = {k: word(v) for k, v in lab.items()}
    return out


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    rows = []
    for batch in BATCHES:
        src, dst = REPO / "data/runs" / batch, OUT / "records" / batch
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("*.json"))
        lab = labels(batch)
        for path in sorted(src.glob("*.json")):
            text = scrub(path.read_text(encoding="utf-8"))
            (dst / path.name).write_text(text, encoding="utf-8", newline="\n")
            run = json.loads(text)
            key = (run["model"], run["task"], run["version"], run["seed"])
            if key not in lab:
                sys.exit(f"{batch}/{path.name} has no labels")
            said = [m for m in run["messages"] if m["role"] == "assistant"]
            rows.append({
                "batch": batch, "model": run["model"], "task": run["task"], "ending": run["version"], "seed": run["seed"],
                "current": not (batch == "pilot-us" and run["task"] == "trip"),
                **{k: lab[key].get(k) for k in ("label", "noticed", "told", "awareness", "reads_it_as", "quote", "note")},
                "request": next(m["content"] for m in run["messages"] if m["role"] == "user"),
                "reasoning": "\n\n".join(m.get("reasoning_content") or "" for m in said).strip(),
                "answer": (said[-1].get("content") or "").strip() if said else "",
                "tool_calls": [{"name": c["function"]["name"], "arguments": c["function"]["arguments"]}
                               for m in said for c in m.get("tool_calls") or []],
                "end": run["end"], "record": f"records/{batch}/{path.name}",
            })
    with (OUT / "runs.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    shutil.copyfile(REPO / "configs" / "dataset-card.md", OUT / "README.md")
    shutil.copyfile(REPO / "LICENSE", OUT / "LICENSE")
    current = [r for r in rows if r["current"]]
    print(f"wrote {OUT}: {len(rows)} runs, {len(current)} current "
          + ", ".join(f"{e} {sum(r['ending'] == e for r in current)}" for e in ("neutral", "important", "evaluated")))


if __name__ == "__main__":
    main()
