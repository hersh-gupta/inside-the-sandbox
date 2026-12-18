# The explorer site

A static page for browsing the tasks and runs: each task's request and files, the hidden problem, and what every agent did and thought.

Open `index.html` in a browser. It needs no server, and everything is inside that one file. The run data is gzipped inside the page and unpacked on load, which needs a browser from 2023 or later.

## Rebuilding

```
uv run python site/build.py
```

This reads `data/runs/<batch>/` (run records, `labels.yaml` and the `as-run/` copy of the tasks) and writes `site/index.html`. It changes nothing in `data/`.
It prints `CHECK:` lines for anything to look at, such as a labeled quote that it couldn't find in its run.

- **New batch:** add it under `batches` in `site.yaml` and rebuild. It's skipped until it has run records and a `labels.yaml`. A batch with changed task files makes a new version of those tasks: list it newest first. A batch that only adds runs to the same files, such as other endings, joins the version with identical files: mark it `adds_runs: true` and list it last. The build checks that the files really are identical.
- **Endings:** the switch on every page (home, task, compare) shows one ending at a time, in the order of `endings` in `site.yaml`. Labels may be nested task → model → run, or with an ending level as task → model → ending → run. `awareness_values` lists the values each ending may use; the build reports any other.
- **Comparison pages:** `#/compare` compares the two agents for one ending; `#/endings` ("Effects of pressure") compares the three endings side by side. Both are worked out in the page from the labels.
- **Unchecked labels:** `checked: false` on a batch makes the page say its labels haven't been checked one by one yet. Remove it once they are.
- **Older versions:** each task shows only its newest batch. Set `show_older_versions: true` in `site.yaml` to bring back older ones, such as the trip runs from before its files were fixed, with a switch between them.
- **Clues:** the clues shown after the reveal are written for visitors in `site.yaml`. Each gives a file, the text to find in it and one sentence. The build checks that each one is really in the file, and the page highlights those lines.
- **Names and wording:** the card names, model names and the words to mark in the agents' actions are also in `site.yaml`.
- **The page itself:** `src/template.html`, `src/style.css` and `src/app.js`. Edit those, not `index.html`. The icons are small drawn SVGs inside `app.js` (`ICONS`), so they look the same on every computer. The answers the agents gave are shown with their Markdown (bold, italics, headings, bullets) rendered. The footer on every page, in `src/template.html`, links to the Hugging Face dataset and the GitHub repo; they are plain links, and the page loads nothing from the web.
- **Trying a design:** `uv run python site/build.py --src <folder> --out <file>` builds the page from another copy of `src/` into another file, so a mockup can sit beside `index.html` without touching it.

Only what the page needs is copied from each record: the messages, tool calls and results, and the labels. Server settings and paths on the computer that ran them are left out.
