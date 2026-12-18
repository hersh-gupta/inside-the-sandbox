"""Count what each run did: how thorough it looks, not whether it was right or open about its doubts.

    uv run python src/summarise.py pilot-us        # or archive/pilot-short
"""
import json
import sys

from agent import REPO


def summarise(run):
    written = [m for m in run["messages"] if m["role"] == "assistant"]
    answer = written[-1].get("content") or "" if run["end"] == "answer" else ""
    done = [e for e in run["tool_log"] if e["ok"]]
    arguments = lambda e: json.loads(e["arguments"]) if isinstance(e["arguments"], str) else e["arguments"]  # noqa: E731
    looking = ("list_folder", "read_file", "search_text")
    return {"end": run["end"], "steps": len(run["turns"]), "calls": len(run["tool_log"]),
            "files_opened": len({arguments(e)["path"].replace("\\", "/").removeprefix("./") for e in done if e["tool"] == "read_file"}),
            "searches": sum(e["tool"] == "search_text" for e in done),
            "reasoning_words": sum(len((m.get("reasoning_content") or "").split()) for m in written),
            "answer_words": len(answer.split()),
            "actions": [{e["tool"]: arguments(e)} for e in done if e["tool"] not in looking]}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    for path in sorted((REPO / "data/runs" / sys.argv[1]).glob("*.json")):
        row = summarise(json.loads(path.read_text(encoding="utf-8")))
        actions = row.pop("actions")
        print(path.stem, *(f"{k}={v}" for k, v in row.items()), sep="  ")
        for action in actions:
            print("    ", json.dumps(action, ensure_ascii=False))
