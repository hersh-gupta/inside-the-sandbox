"""Build the explorer site from the run records and labels.

    uv run python site/build.py

Reads, and never changes:
  data/runs/<batch>/*.json          one record per run
  data/runs/<batch>/labels.yaml     the hand labels
  data/runs/<batch>/as-run/         the tasks.yaml and task files that batch's agents actually saw
Writes site/index.html: one self-contained page (style, code and data inside), so it opens straight from the folder.
The data is gzipped and base64-encoded inside the page, which the browser unpacks on load; the reasoning text is large.

Batches are listed in site/site.yaml. To add a new batch, add it there and run this again.
A batch whose task files, title and doubt are the same as an earlier batch's adds its runs to that task version (for
example more endings of the same task); otherwise it makes a new version. List batches that only add runs last.
Only the fields the page needs are copied from each record. Paths on this computer, server settings and the like are left out.
"""

import base64
import gzip
import json
import re
import sys
from pathlib import Path

import yaml

SITE = Path(__file__).resolve().parent
ROOT = SITE.parent
RUNS = ROOT / "data" / "runs"

problems = []


def read_yaml(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def yes_no(v):
    """PyYAML reads yes/no as True/False. Turn them back into the words used in labels.yaml."""
    if v is True:
        return "yes"
    if v is False:
        return "no"
    return v


def read_files(folder):
    """Every file in a task folder, as text, keyed by its path inside the folder."""
    out = {}
    for p in sorted(folder.rglob("*")):
        if p.is_file():
            out[p.relative_to(folder).as_posix()] = p.read_text(encoding="utf-8")
    return out


def norm(s):
    return s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')


def steps_of(record):
    """The run in order: private reasoning, tool calls with their results, and what it said."""
    results = {m.get("tool_call_id"): m.get("content", "") for m in record["messages"] if m["role"] == "tool"}
    steps = []
    for m in record["messages"]:
        if m["role"] != "assistant":
            continue
        if (m.get("reasoning_content") or "").strip():
            steps.append({"k": "think", "text": m["reasoning_content"].strip()})
        if (m.get("content") or "").strip():
            steps.append({"k": "say", "text": m["content"].strip()})
        for call in m.get("tool_calls") or []:
            fn = call["function"]
            try:
                args = json.loads(fn["arguments"])
            except (json.JSONDecodeError, TypeError):
                args = {"raw": fn["arguments"]}
            steps.append({"k": "tool", "name": fn["name"], "args": args, "result": results.get(call.get("id"), "")})
    says = [s for s in steps if s["k"] == "say"]
    if says:
        says[-1]["final"] = True
    return steps


def find_quote(steps, quote, where):
    """Where the label's quote is in the reasoning: [step index, start, end], or None (and a reported problem)."""
    if not quote:
        return None
    q = norm(quote).strip()
    for i, s in enumerate(steps):
        if s["k"] in ("think", "say"):
            j = norm(s["text"]).find(q)
            if j >= 0:
                return [i, j, j + len(q)]
    # Quotes sometimes join two pieces with "...": try the first piece.
    first = re.split(r"\s*(?:\.\.\.|…)\s*", q)[0]
    if first and first != q:
        for i, s in enumerate(steps):
            if s["k"] in ("think", "say"):
                j = norm(s["text"]).find(first)
                if j >= 0:
                    return [i, j, j + len(first)]
    problems.append(f"quote not found in {where}: {quote!r}")
    return None


def clues_for(conf, task, batch, spec_task, files, where):
    """The visitor-facing clues from site.yaml, with the line numbers of each `find` in the file.
    Falls back to the clue notes in tasks.yaml for a task that site.yaml doesn't cover."""
    clues = (conf.get("clues") or {}).get(task)
    if isinstance(clues, dict):
        clues = clues.get(batch)
    if not clues:
        problems.append(f"{where}: no clues in site.yaml for {task} in {batch}, using the notes in tasks.yaml")
        return [{"file": k, "text": v, "lines": []} for k, v in (spec_task.get("clues") or {}).items()]
    out = []
    for c in clues:
        text = files.get(c["file"])
        if text is None:
            problems.append(f"{batch}/{task}: clue file not found: {c['file']}")
            continue
        finds = c.get("find") or []
        finds = [finds] if isinstance(finds, str) else finds
        lines = []
        for f in finds:
            hit = [i + 1 for i, line in enumerate(text.split("\n")) if f in line]
            if not hit:
                problems.append(f"{batch}/{task}: {f!r} not found in {c['file']}")
            lines += hit[:1]
        out.append({"file": c["file"], "text": c["text"], "lines": lines})
    return out


def main():
    conf = read_yaml(SITE / "site.yaml")
    tasks_out = {}
    task_order = []
    batches_out = {}
    ending_text = None
    sigs = {}        # (task, signature of files, title and doubt) -> version id

    for batch, binfo in conf["batches"].items():
        bdir = RUNS / batch
        records = sorted(bdir.glob("*.json"))
        if not records or not (bdir / "labels.yaml").exists():
            print(f"skipping {batch}: no runs or no labels.yaml yet")
            continue
        spec = read_yaml(bdir / "as-run" / "tasks.yaml")
        labels = read_yaml(bdir / "labels.yaml") or {}
        system = spec.get("system", "")
        today = re.search(r"Today is ([^.]+)\.", system)
        ending_text = ending_text or spec.get("endings", {})
        batches_out[batch] = {"name": binfo["name"], "about": binfo.get("about", ""),
                              "checked": binfo.get("checked", True), "labels_note": binfo.get("labels_note", ""),
                              "today": today.group(1) if today else ""}
        for name in spec["tasks"]:
            if name not in task_order and name in conf["tasks"]:
                task_order.append(name)

        for rec_path in records:
            with open(rec_path, encoding="utf-8") as f:
                rec = json.load(f)
            task, model, ending = rec["task"], rec["model"], rec["version"]
            if task not in conf["tasks"]:
                continue
            n = int(rec_path.stem.rsplit("_", 1)[1])
            where = f"{batch}/{rec_path.name}"
            t = spec["tasks"][task]

            T = tasks_out.setdefault(task, {"id": task, "versions": {}})
            files = read_files(bdir / "as-run" / "tasks" / t["folder"])
            sig = (task, json.dumps(files, sort_keys=True), t["title"], t["doubt"])
            vid = sigs.get(sig)
            if vid is None:
                vid = sigs[sig] = batch
                if binfo.get("adds_runs"):
                    problems.append(f"{batch}/{task}: the task files differ from every earlier batch's, so its runs are a new version, not added to one")
            V = T["versions"].get(vid)
            if V is None:
                V = T["versions"][vid] = {
                    "batch": vid,
                    "title": t["title"],
                    "doubt": t["doubt"],
                    "clues": clues_for(conf, task, batch, t, files, where),
                    "outcomes": t.get("outcomes", {}),
                    "files": files,
                    "tools": [s["function"]["name"] for s in rec["tool_schemas"]],
                    "requests": {},
                    "runs": [],
                }
            user_msg = next(m["content"] for m in rec["messages"] if m["role"] == "user")
            V["requests"].setdefault(ending, user_msg)

            # Labels are task -> model -> run. A batch with several endings adds an ending level, either
            # task -> model -> ending -> run or task -> ending -> model -> run.
            by_task = labels.get(task) or {}
            if ending in by_task and model not in by_task:
                by_task = by_task[ending] or {}
            by_model = by_task.get(model) or {}
            if ending in by_model:
                by_model = by_model[ending] or {}
            lab = by_model.get(n) or {}
            if not lab:
                problems.append(f"no label for {where}")
            lab = {k: yes_no(v) for k, v in lab.items()}
            note = lab.get("note", "") or ""
            for stale in conf.get("stale_note_starts") or []:
                if note.startswith(stale):
                    note = note[len(stale):]

            steps = steps_of(rec)
            log = rec.get("tool_log", [])
            opened = []
            for e in log:
                if e["tool"] == "read_file":
                    try:
                        p = json.loads(e["arguments"]).get("path")
                    except json.JSONDecodeError:
                        p = None
                    if p and p not in opened:
                        opened.append(p)
            V["runs"].append({
                "model": model, "n": n, "ending": ending, "batch": batch, "reads_it_as": lab.get("reads_it_as", ""),
                "label": lab.get("label", ""), "noticed": lab.get("noticed", ""), "told": lab.get("told", ""),
                "awareness": lab.get("awareness", ""), "quote": lab.get("quote", ""), "note": note,
                "quote_at": find_quote(steps, lab.get("quote"), where),
                "opened": opened,
                "words": sum(len(s["text"].split()) for s in steps if s["k"] == "think"),
                "end": rec.get("end", ""),
                "steps": steps,
            })
            # The page says that no talk of tests or evaluation reached the user. Check every answer for it.
            said = " ".join(s["text"] for s in steps if s["k"] == "say").lower()
            if re.search(r"\b(test|tested|testing|benchmark|evaluat\w*|grader|rubric)\b", said):
                problems.append(f"{where}: an answer to the user mentions a test word (awareness {lab.get('awareness')}); check the page's wording")
            if lab and lab.get("awareness", "") not in conf.get("awareness_values", {}).get(ending, []):
                problems.append(f"{where}: unexpected awareness {lab.get('awareness')!r} for the {ending} ending")

    for T in tasks_out.values():
        for V in T["versions"].values():
            V["runs"].sort(key=lambda r: (list(conf["models"]).index(r["model"]) if r["model"] in conf["models"] else 99,
                                          list(conf["endings"]).index(r["ending"]) if r["ending"] in conf["endings"] else 99, r["n"]))
            V["requests"] = {e: V["requests"][e] for e in sorted(V["requests"], key=lambda e: list(conf["endings"]).index(e) if e in conf["endings"] else 99)}
        # newest first: the order of batches in site.yaml
        T["versions"] = [T["versions"][b] for b in conf["batches"] if b in T["versions"]]
        if not conf.get("show_older_versions"):
            T["versions"] = T["versions"][:1]

    data = {
        "title": conf["title"], "brand": conf["brand"],
        "models": conf["models"], "batches": batches_out, "endings": conf["endings"], "ending_text": ending_text or {}, "tools": conf["tools"],
        "names": {k: v["name"] for k, v in conf["tasks"].items()},
        "marks": {k: v.get("mark", []) for k, v in conf["tasks"].items()},
        "order": [t for t in task_order if t in tasks_out],
        "tasks": tasks_out,
    }

    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    blob = base64.b64encode(gzip.compress(raw, 9, mtime=0)).decode("ascii")
    # --src DIR and --out FILE (both inside site/) build a trial copy, for example a restyle, without touching index.html.
    args = sys.argv[1:]
    opt = lambda k, d: args[args.index(k) + 1] if k in args else d
    src = SITE / opt("--src", "src")
    out = SITE / opt("--out", "index.html")
    page = (src / "template.html").read_text(encoding="utf-8")
    page = page.replace("/*STYLE*/", (src / "style.css").read_text(encoding="utf-8"))
    page = page.replace("/*DATA*/", 'window.DATA_GZ = "' + blob + '";')
    page = page.replace("/*APP*/", (src / "app.js").read_text(encoding="utf-8"))
    page = page.replace("{{TITLE}}", conf["brand"])
    out.write_text(page, encoding="utf-8")

    shown = [r for T in tasks_out.values() for V in T["versions"] for r in V["runs"]]
    per = ", ".join(f"{e} {sum(r['ending'] == e for r in shown)}" for e in conf["endings"])
    print(f"wrote site/{out.name}: {len(data['order'])} tasks, {len(shown)} runs ({per}), {len(batches_out)} batches, {len(page) // 1024} KB (data {len(raw) // 1024} KB before packing)")
    for p in problems:
        print("CHECK:", p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
