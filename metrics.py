#!/usr/bin/env python3
"""Summarise fleet telemetry: how each role's model did, one line per worker turn.

The lead appends a JSON line when a story is done, for every turn a worker took on it:
  {"date": "2026-11-16", "card": "STORY-1", "role": "implementer", "agent": "qwen",
   "model": "qwen-coder", "round": 1, "minutes": 12.5, "result": "accepted", "cause": ""}
result is one of:
  accepted  its output went forward unchanged (for a reviewer: the verdict stood)
  rework    it had to be redone or amended (rejected, a dispute upheld against it, failed checks)
  blocked   stopped by tooling, permissions or an outage; not counted for or against the model
minutes may be null when it was not measured. Nothing here is estimated.
"""
import argparse
import json
from pathlib import Path
import statistics
import sys

RESULTS = ("accepted", "rework", "blocked")
FIELDS = ("date", "card", "role", "agent", "model", "round", "minutes", "result")


def load(path):
    """Return (rows, problems); a bad line is reported, never guessed at."""
    rows, problems = [], []
    for number, line in enumerate(Path(path).read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            missing = [x for x in FIELDS if x not in row]
            if missing or row["result"] not in RESULTS or not isinstance(row["minutes"], (int, float, type(None))):
                raise ValueError("missing " + ", ".join(missing) if missing else "bad result or minutes")
            rows.append(row)
        except (ValueError, TypeError, AttributeError) as error:
            problems.append(f"line {number}: {error}")
    return rows, problems


def summarise(rows):
    """One entry per (role, agent, model), with rates over the turns that were not blocked."""
    groups = {}
    for row in rows:
        groups.setdefault((row["role"], row["agent"], row["model"]), []).append(row)
    out = []
    for (role, agent, model), turns in sorted(groups.items()):
        count = {x: sum(t["result"] == x for t in turns) for x in RESULTS}
        judged = count["accepted"] + count["rework"]
        minutes = [t["minutes"] for t in turns if t["minutes"] is not None and t["result"] != "blocked"]
        out.append({"role": role, "agent": agent, "model": model, "cards": len({t["card"] for t in turns}),
                    "turns": len(turns), **count,
                    "accepted_pct": round(100 * count["accepted"] / judged) if judged else None,
                    "median_minutes": round(statistics.median(minutes), 1) if minutes else None})
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--file", required=True, help="the JSON-lines telemetry file")
    parser.add_argument("--since", help="only turns dated on or after this day (YYYY-MM-DD)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    rows, problems = load(args.file)
    rows = [x for x in rows if not args.since or str(x["date"]) >= args.since]
    table = summarise(rows)
    if args.json:
        print(json.dumps({"groups": table, "problems": problems}, indent=2))
    else:
        columns = ("role", "agent", "model", "cards", "turns", "accepted", "rework", "blocked", "accepted_pct", "median_minutes")
        cells = [columns] + [tuple("-" if g[c] is None else str(g[c]) for c in columns) for g in table]
        widths = [max(len(r[i]) for r in cells) for i in range(len(columns))]
        for r in cells:
            print("  ".join(x.ljust(w) for x, w in zip(r, widths)).rstrip())
        for problem in problems:
            print("IGNORED " + problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
