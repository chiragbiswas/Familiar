import re
from collections import deque
from dataclasses import dataclass
from time import monotonic

from playwright.sync_api import Error as PlaywrightError

from .memory import digest


@dataclass
class Result:
    success: bool = False
    answer: str = ""
    actions: int = 0
    replayed: int = 0
    mismatches: int = 0
    planner_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0


def contains(text, evidence):
    needle = " ".join(evidence.split()).casefold()
    return bool(needle) and needle in " ".join(text.split()).casefold()


def candidates(routes, goal):
    terms = set(re.findall(r"\w+", goal.casefold()))

    def score(path):
        end = path[-1]
        words = re.findall(r"\w+", (end.heading + " " + end.path).casefold())
        return -len(terms.intersection(words)), len(path)

    return sorted(routes.values(), key=score)[:8]


def prompt(screen, goal, expect, history, paths):
    return {
        "task": goal,
        "expected_text": expect,
        "page": {"path": screen.path, "heading": screen.heading, "text": screen.text},
        "controls": [
            {"id": i, "role": c.role, "name": c.name, "path": c.href, "flags": c.flags}
            for i, c in enumerate(screen.controls, 1)
        ],
        "routes": [
            {"id": i, "destination": path[-1].heading, "path": path[-1].path,
             "steps": len(path)}
            for i, path in enumerate(paths, 1)
        ],
        "recent_steps": list(history),
    }


def run(browser, graph, planner, goal, expect="", max_steps=12, recall=True, log=print):
    start = monotonic()
    result = Result()
    task = digest([goal.strip(), expect.strip()])
    site = browser.site
    screen = browser.observe()
    state = graph.remember(site, screen)
    known_goal = graph.goal(site, task) if recall else None
    history = deque(maxlen=6)
    pending = deque()

    def conclude(success, answer):
        if success:
            graph.complete(site, task, state)
        result.success = success
        result.answer = answer
        result.seconds = round(monotonic() - start, 3)
        return result

    def report(message):
        history.append(message)
        log(message)

    log(f"Opened {screen.heading} ({screen.path})")
    # One final turn is available for answering after the last browser action.
    for step in range(max_steps + 1):
        if contains(screen.text, expect):
            return conclude(True, expect)
        if step == max_steps and expect:
            break

        if not pending:
            routes = graph.routes(state, max_steps - step) if recall else {}
            if step == 0 and known_goal in routes:
                pending.extend(routes[known_goal])
            else:
                choices = candidates(routes, goal)
                result.planner_calls += 1
                decision, tokens_in, tokens_out = planner.decide(
                    prompt(screen, goal, expect, history, choices)
                )
                result.input_tokens += tokens_in
                result.output_tokens += tokens_out
                kind, target, value = decision.kind, decision.target, decision.value
                if kind == "stop":
                    return conclude(False, value)
                if kind == "finish":
                    if not expect and value.strip() and contains(screen.text, decision.evidence):
                        return conclude(True, value)
                    report("Unverified answer. Find the required text or quote current page evidence.")
                    continue
                if kind == "route":
                    if not 1 <= target <= len(choices):
                        report("Unknown route id.")
                        continue
                    pending.extend(choices[target - 1])

        if step == max_steps:
            break
        edge = pending.popleft() if pending else None
        if edge:
            matches = [i for i, c in enumerate(screen.controls, 1) if c.key == edge.control]
            if len(matches) != 1:
                graph.invalidate(edge)
                pending.clear()
                result.mismatches += 1
                report("Remembered link missing or ambiguous. Replan from the current page.")
                continue
            kind, target, value = "click", matches[0], ""

        control = None
        if kind != "back":
            if not 1 <= target <= len(screen.controls):
                report("Unknown control id.")
                continue
            control = screen.controls[target - 1]
            if (kind == "search") != (control.role == "searchbox") or (kind == "search" and not value.strip()):
                report("Invalid action for this control.")
                continue
        elif not result.actions:
            report("Already at the starting page.")
            continue

        label = control.name if control else ""
        result.actions += 1
        try:
            after = browser.act(screen, kind, target, value)
        except (ValueError, PlaywrightError) as error:
            if edge:
                graph.invalidate(edge)
                result.mismatches += 1
            pending.clear()
            report(f"Failed {kind} {label} ({type(error).__name__}). Check current page.")
            screen = browser.observe()
            state = graph.remember(site, screen)
            continue

        destination = graph.remember(site, after)
        graph.record(state, kind, control, destination)
        source = "memory" if edge else "planner"
        report(f"[{source}] {kind} {label} → {after.heading} ({after.path})")
        if edge:
            if destination == edge.destination:
                result.replayed += 1
            else:
                pending.clear()
                result.mismatches += 1
                report(f"Expected {edge.heading}. Replan from the new page.")
        if after == screen:
            report("No visible change.")
        state, screen = destination, after

    return conclude(False, "Step limit reached.")
