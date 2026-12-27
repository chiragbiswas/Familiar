import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from dataclasses import asdict
from getpass import getpass

from openai import OpenAI, OpenAIError
from playwright.sync_api import Error as PlaywrightError

from . import demo
from .agent import run
from .browser import open_browser
from .memory import Graph
from .planner import SolPlanner


def main():
    parser = argparse.ArgumentParser(prog="familiar", description="Learn and reuse browser routes.")
    commands = parser.add_subparsers(dest="command", required=True)
    live = commands.add_parser("run", help="Navigate a website with GPT-6.2 Sol")
    live.add_argument("url")
    live.add_argument("goal")
    live.add_argument("--expect", default="", help="Require this visible text for success")
    sample = commands.add_parser("demo", help="Try the delivery task on a local storefront")
    sample.add_argument("--changed", action="store_true", help="Change the orders page")
    sample.add_argument("--live", action="store_true", help="Use Sol for the demo")
    inspect = commands.add_parser("graph", help="Print remembered transitions")
    for sub in (live, sample, inspect):
        sub.add_argument("--db", default="familiar.sqlite3")
    for sub in (live, sample):
        sub.add_argument("--headed", action="store_true")
        sub.add_argument("--no-memory", action="store_true", help="Run with recall and persistence off")
        sub.add_argument("--max-steps", type=int, default=12)
    args = parser.parse_args()
    if args.command == "graph":
        with closing(Graph(args.db)) as graph:
            print("\n".join(graph.describe()) or "No transitions recorded.")
        return 0

    if args.max_steps <= 0:
        parser.error("--max-steps must be positive")
    offline = args.command == "demo" and not args.live
    if args.command == "demo":
        url, goal, expect = demo.SITE + "/", demo.GOAL, demo.EXPECT
        fixture = demo.storefront(args.changed)
    else:
        url, goal, expect = args.url, args.goal, args.expect
        fixture = None
    if not goal.strip():
        parser.error("Provide a nonempty task.")
    if offline:
        planner = demo.DemoPlanner()
    else:
        key = os.getenv("OPENAI_API_KEY")
        if not key and sys.stdin.isatty():
            key = getpass("Paste the OpenAI API key and press Return (hidden) ").strip()
        if not key:
            parser.error("Set OPENAI_API_KEY to use Sol, or run 'python -m familiar demo' offline.")
        planner = SolPlanner(OpenAI(api_key=key, timeout=60, max_retries=0))
    db = ":memory:" if args.no_memory else args.db
    with closing(Graph(db)) as graph, open_browser(url, args.headed, fixture) as browser:
        result = run(browser, graph, planner, goal, expect, args.max_steps,
                     recall=not args.no_memory, log=lambda line: print(line, file=sys.stderr))
    print(json.dumps({"planner": "scripted" if offline else "gpt-6.2-sol", **asdict(result)},
                     ensure_ascii=False, indent=2))
    return 0 if result.success else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OpenAIError, PlaywrightError, sqlite3.Error, ValueError, RuntimeError) as exc:
        sys.exit(f"Familiar: {exc}")
