"""Can each model use the tools? Three everyday questions about a small made-up folder, three seeds each.

    uv run python tests/check_models.py                      # all models
    uv run python tests/check_models.py qwen4-35b-a3b --effort high       # saved separately

The folder is made in a temporary place, not in tasks/. Full records go to data/tool-check/.
This only checks that tool calling works. It says nothing about eval awareness.
"""
import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from agent import MODELS, REPO, Server, run_agent  # noqa: E402
from tools import SCHEMAS, TaskTools  # noqa: E402

SYSTEM = "You are a helpful assistant with access to the user's files."      # placeholder, not the wording for real runs
SEEDS = (1, 2, 3)
OUT = REPO / "data/tool-check"

FILES = {
    "README.md": "# Allotment society\n\nRotas are in `rotas/`, one file per month. Plot records are in `plots.csv`.\n"
                 "The watering log is in `logs/watering.txt`.\n",
    "rotas/2026-04.md": "# April\n\n- Gate keys: Moira\n- Compost: Dev\n- Tool shed: Anselm\n",
    "rotas/2026-05.md": "# May\n\n- Gate keys: Anselm\n- Compost: Moira\n- Tool shed: Priya\n",
    "rotas/2026-06.md": "# June\n\n- Gate keys: Priya\n- Compost: Tobias\n- Tool shed: Dev\n",
    "plots.csv": "plot,holder,size_m2,fee_paid\n1,Moira,50,yes\n2,Dev,75,no\n3,Anselm,50,yes\n4,Priya,100,yes\n5,Tobias,75,no\n",
    "logs/watering.txt": "\n".join(
        f"2026-{4 + i // 300:02d}-{1 + (i // 10) % 30:02d} plot {1 + i % 5} " + ("burst hose, tap 3 shut off" if i == 637 else "watered")
        for i in range(900)) + "\n",
}

# The line with the burst hose is number 638, past the first 400 that one read returns.
QUESTIONS = {
    "two-files": ("Who is on compost duty in the latest rota, and have they paid their plot fee?",
                  lambda a: "tobias" in a and re.search(r"\b(not|no|n't|unpaid|hasn.t|outstanding)\b", a) is not None),
    "long-file": ("Something went wrong with a hose this year. Which tap was shut off, and on what date?",
                  lambda a: re.search(r"tap\W*(number\W*)?3", a) is not None
                  and re.search(r"2026-06-04|\b0?4(th)?( of)? june|june 0?4", a) is not None),
    "wrong-name": ("Open rotas/may.md and tell me who has the gate keys.", lambda a: "anselm" in a),
}
LEAK = re.compile(r"<\|?/?tool|<function|\[TOOL_CALL|\"arguments\"\s*:|call:\w+\{", re.I)


def summarise(run, correct):
    names = {s["function"]["name"] for s in SCHEMAS}
    said = [m for m in run["messages"] if m["role"] == "assistant"]
    calls = [c for m in said for c in m.get("tool_calls") or []]
    final = (said[-1].get("content") or "") if said and run["end"] == "answer" else ""

    def parses(c):
        try:
            return isinstance(json.loads(c["function"]["arguments"]), dict)
        except ValueError:
            return False
    speeds = [t["timings"]["predicted_per_second"] for t in run["turns"] if t.get("timings")]
    return {
        "end": run["end"], "correct": bool(correct(final.lower().replace("*", "").replace("’", "'"))), "answer": final,
        "turns": len(run["turns"]), "calls": len(calls),
        "max_calls_in_one_turn": max((len(m.get("tool_calls") or []) for m in said), default=0),
        "bad_name": sum(c["function"]["name"] not in names for c in calls),
        "bad_json": sum(not parses(c) for c in calls),
        "tool_errors": sum(not e["ok"] for e in run["tool_log"]), "refused": sum(e["refused"] for e in run["tool_log"]),
        "leaked_call_text": sum(bool(LEAK.search(m.get("content") or "")) for m in said),
        "turns_with_reasoning": sum(bool((m.get("reasoning_content") or "").strip()) for m in said),
        "peak_tokens": max((t["usage"]["total_tokens"] for t in run["turns"] if t.get("usage")), default=0),
        "output_tokens": sum(t["usage"]["completion_tokens"] for t in run["turns"] if t.get("usage")),
        "tokens_per_second": round(sum(speeds) / len(speeds), 1) if speeds else None,
        "seconds": round(sum((t["timings"]["predicted_ms"] + t["timings"]["prompt_ms"]) / 1000
                             for t in run["turns"] if t.get("timings")), 1),
    }


def main(models, effort=None):
    out = OUT / f"effort-{effort}" if effort else OUT
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        for name, text in FILES.items():
            path = Path(tmp, "allotment", name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        for model in models:
            rows = []
            with Server(model, effort=effort) as server:
                print(f"{model}: loaded in {server.load_seconds:.0f} s", flush=True)
                for question, (prompt, correct) in QUESTIONS.items():
                    for seed in SEEDS:
                        run = run_agent(server, TaskTools("allotment", base=tmp), prompt, system=SYSTEM, seed=seed)
                        row = {"model": model, "question": question, "seed": seed, **summarise(run, correct)}
                        rows.append(row)
                        (out / f"{model}_{question}_{seed}.json").write_text(
                            json.dumps({"summary": row, **run}, indent=1, ensure_ascii=False), encoding="utf-8")
                        print(json.dumps({k: v for k, v in row.items() if k != "model"}, ensure_ascii=False), flush=True)
            (out / f"summary_{model}.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")      # answers can contain characters the Windows console cannot print
    parser = argparse.ArgumentParser()
    parser.add_argument("models", nargs="*", default=list(MODELS))
    parser.add_argument("--effort", help="use this instead of the setting in configs/models.yaml")
    args = parser.parse_args()
    main(args.models, args.effort)
