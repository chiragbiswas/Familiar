import hashlib
import json
import sqlite3
from collections import deque
from dataclasses import dataclass


SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS states (
    id INTEGER PRIMARY KEY,
    site TEXT NOT NULL,
    signature TEXT NOT NULL,
    path TEXT NOT NULL,
    heading TEXT NOT NULL,
    controls TEXT NOT NULL,
    UNIQUE(site, signature)
);
CREATE TABLE IF NOT EXISTS edges (
    id INTEGER PRIMARY KEY,
    source INTEGER NOT NULL REFERENCES states(id),
    action TEXT NOT NULL,
    control TEXT NOT NULL,
    destination INTEGER NOT NULL REFERENCES states(id),
    reusable INTEGER NOT NULL,
    observations INTEGER NOT NULL DEFAULT 1,
    failures INTEGER NOT NULL DEFAULT 0,
    last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(source, action, control, destination)
);
CREATE TABLE IF NOT EXISTS goals (
    site TEXT NOT NULL,
    task_hash TEXT NOT NULL,
    destination INTEGER NOT NULL REFERENCES states(id),
    PRIMARY KEY(site, task_hash)
);
"""


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Edge:
    id: int
    control: tuple
    destination: int
    heading: str
    path: str


class Graph:
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=10)
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def remember(self, site, screen):
        # Menu order and DOM indexes can change independently of page identity.
        controls = sorted(c.key for c in screen.controls)
        signature = digest([screen.path, screen.heading, controls])
        with self.db:
            self.db.execute(
                """INSERT OR IGNORE INTO states(site, signature, path, heading, controls)
                   VALUES (?, ?, ?, ?, ?)""",
                (site, signature, screen.path, screen.heading, json.dumps(controls)),
            )
            return self.db.execute(
                "SELECT id FROM states WHERE site=? AND signature=?", (site, signature)
            ).fetchone()[0]

    def record(self, source, kind, control, destination):
        key = json.dumps(control.key if control else None)
        reusable = bool(control and control.href and kind == "click" and source != destination)
        with self.db:
            # A link can start leading somewhere else. Retain the history and
            # replace its routing preference atomically with the new observation.
            self.db.execute(
                """UPDATE edges SET reusable=0, failures=failures+1
                   WHERE source=? AND action=? AND control=? AND destination<>? AND reusable=1""",
                (source, kind, key, destination),
            )
            self.db.execute(
                """INSERT INTO edges(source, action, control, destination, reusable)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(source, action, control, destination) DO UPDATE SET
                   observations=observations+1, reusable=excluded.reusable,
                   last_seen=CURRENT_TIMESTAMP""",
                (source, kind, key, destination, reusable),
            )

    def invalidate(self, edge):
        with self.db:
            self.db.execute(
                "UPDATE edges SET reusable=0, failures=failures+1 WHERE id=?", (edge.id,)
            )

    def complete(self, site, task_hash, destination):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO goals VALUES (?, ?, ?)", (site, task_hash, destination)
            )

    def goal(self, site, task_hash):
        row = self.db.execute(
            "SELECT destination FROM goals WHERE site=? AND task_hash=?", (site, task_hash)
        ).fetchone()
        return row[0] if row else None

    def routes(self, source, max_depth):
        """Find shortest verified paths, including paths spanning earlier tasks."""
        routes = {}
        queue = deque([source])
        while queue:
            node = queue.popleft()
            prefix = routes.get(node, [])
            if len(prefix) >= max_depth:
                continue
            for row in self.db.execute(
                """SELECT e.id, e.control, s.id, s.heading, s.path
                   FROM edges e JOIN states s ON s.id=e.destination
                   WHERE e.source=? AND e.reusable=1
                   ORDER BY e.failures, e.observations DESC, e.id""",
                (node,),
            ):
                edge_id, key, dest, heading, path = row
                if dest == source or dest in routes:
                    continue
                routes[dest] = prefix + [Edge(edge_id, tuple(json.loads(key)), dest, heading, path)]
                queue.append(dest)
        return routes

    def describe(self):
        for site, start, action, control, end, count, failures, reusable in self.db.execute(
            """SELECT a.site, a.heading, e.action, e.control, b.heading,
                      e.observations, e.failures, e.reusable
               FROM edges e JOIN states a ON a.id=e.source JOIN states b ON b.id=e.destination
               ORDER BY a.site, e.id"""
        ):
            key = json.loads(control)
            label = key[1] if key else ""
            status = "replay" if reusable else "observe only"
            yield (f"{site}  {start} --{action} {label}--> {end}  "
                   f"[{status}, seen {count}, failed {failures}]")
