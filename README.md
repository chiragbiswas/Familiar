# Familiar

Familiar learns which links connect website states. Playwright opens a fresh browser
for every task. SQLite keeps the graph between visits. GPT-6.2 Sol chooses actions
on unfamiliar pages and can select a route learned across earlier tasks.

## Try it locally

From this folder, run the first two commands twice each, in order, to see learning,
replay, a changed page, and replay of the repaired route.

```sh
.venv/bin/python -m familiar demo
.venv/bin/python -m familiar demo --changed
.venv/bin/python -m familiar graph
```

The demo uses a scripted planner and serves a local storefront through Playwright.
A fresh database gives planner call counts of 3, 0, 2, 0 for those four visits.
Add `--headed` to see Chrome. Use `--db another.sqlite3` to keep an experiment
separate, or `--no-memory` to disable both recall and persistence.

## Use Sol

Create a project key at https://platform.openai.com/api-keys and check API billing.
Run the following in Terminal. Familiar reads OPENAI_API_KEY if set, or prompts for
the key with hidden input for this process. The key stays out of the graph.

```sh
.venv/bin/python -m familiar demo --live --db sol.sqlite3
.venv/bin/python -m familiar run https://example.com "What is the purpose of this domain?"
```

The first command uses a separate database so the offline demo cannot satisfy
the task before the first model call. Live tasks send the goal, page excerpts,
control labels, recent steps and route summaries to OpenAI and incur API charges.
Use trusted public pages suitable for anonymous browsing. The prototype supports
single-tab navigation, clicks, search and back. It limits document navigation to
the initial origin and blocks non-GET/HEAD HTTP requests. Sites requiring sign-in,
POST requests or additional tabs may fail.

## What counts as success

Use `--expect "visible phrase"` for a deterministic text check in the first 6,000
characters of page text. Otherwise Sol supplies a fresh answer backed by a quote
that Familiar checks against the page. The check establishes that the quote is
present. Answer quality still needs evaluation. The default budget is 12 steps.

A state combines the origin, path, heading and up to 80 visible control descriptions.
Query strings, DOM indexes and page body text are excluded from the fingerprint.
Pages with identical structure can share a state. The database stores paths, headings,
control labels, transitions and hashes of completed tasks. These labels can contain
site data. Use a separate database for different users.

Only unambiguous, plain same-origin links are eligible for automatic replay.
A repeated task can use a shortest path to its previous destination. For new goals,
Sol sees up to eight candidate routes. Every hop is checked against the observed
destination. A mismatch retires the stale edge and returns control to the planner.

JSON on stdout reports planner calls, actions, verified replay steps, mismatches,
tokens and elapsed agent time. Browser startup is excluded. The trace goes to stderr.

## Setup on another machine

Use Python 3.9 or later. Familiar uses installed Chrome when Playwright Chromium is
absent. Install Chromium with the command below if needed.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install chromium
.venv/bin/python -m unittest discover -s tests -v
```
