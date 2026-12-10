"""Replay Client.txt locally and report counts. Boundary files contain five integers per run."""

import argparse
from collections import Counter
from datetime import timedelta
from pathlib import Path
import re
import sys
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from truediv import log_watcher as log  # noqa: E402
from truediv.area_classification import AreaKind, classify_area  # noqa: E402
from truediv.costs import CostLine, RunCost  # noqa: E402
from truediv.runs import REENTRY_WINDOW, RunTracker, Stack  # noqa: E402

# The filter reserves the same line ordinals even when an older watcher cannot emit a login event.
LOGIN = re.compile(r"Connected to [a-z0-9-]+\.login\.pathofexile2\.com in [0-9]+ms\.")
FILTERS = ((log._AREA, "kept area generations"), (log._SCENE, "kept scenes"),
           (log._LOADED, "kept area loads"), (LOGIN, "kept logins"))
LOGIN_EVENT = getattr(log, "LoginConnected", None)
INVENTORY = {"chaos": Stack(2, 0.1)}
SUMMARY = (
    "kept lines", "kept area generations", "kept scenes", "kept area loads", "kept game openings", "kept logins",
    "game openings", "logins after an opening", "relogs", "game exits inside a map",
    "next map same instance within 30 min", "next map same instance after 30 min", "next map other instance",
    "relogs inside a map", "relogs with next map same instance", "relogs with next map other instance",
    "held reads proven", "held reads unproven", "runs created", "cost charges", "runs with more than one entry",
)


class Boundary(NamedTuple):
    first: int
    last: int
    entries: int
    missing: int
    charged: int


class Replay:
    def __init__(self):
        self.counts = Counter()
        self.boundaries: list[Boundary] = []
        self.watcher = log.AreaWatcher()
        self.tracker = RunTracker(self.charge, lambda: ("Replay", True))
        self.first = self.last = 0
        self.opening = False  # First login before the PID has generated any area.
        self.leaving_map = False
        self.exited = None  # Last map cut by a PID change, until the next map load.
        self.relogs = Counter()  # Map instance to classify once the next map loads.

    def charge(self):
        self.counts["cost charges"] += 1
        return RunCost("profile", [CostLine("Replay", 1, 1.0)])

    def run(self, path: Path):
        pid, previous_at = None, None
        with path.open("r", encoding="utf-8", errors="replace", newline="") as stream:
            for raw in stream:
                line = raw.rstrip("\r\n")
                header = log._CLIENT.fullmatch(line)
                if header is None:
                    continue
                try:
                    at, next_pid = log._timestamp(header[1]), int(header[2])
                except (OSError, OverflowError, ValueError):
                    continue
                changed = pid != next_pid
                kind = next((name for pattern, name in FILTERS if pattern.fullmatch(header[3])), None)
                if changed or kind is not None:
                    self.consume(line, changed, previous_at, kind)
                pid, previous_at = next_pid, at
        if self.tracker.runs:
            self.finish_run(self.tracker.runs[-1])

    def consume(self, line, opening, previous_at, kind):
        self.counts["kept lines"] += 1
        if opening:
            self.counts["kept game openings"] += 1
            self.counts["game openings"] += 1
            self.opening = True
            if previous_at is not None:
                run = self.tracker.current
                if run is not None and self.tracker._in_map:
                    self.counts["game exits inside a map"] += 1
                    self.exited = (run.area, run.seed, max(previous_at, self.tracker.since or previous_at))
                self.feed(log.GameExited(previous_at))
        if kind is not None:
            self.counts[kind] += 1
        if kind == "kept logins":
            self.record_login()
        try:
            event = self.watcher.feed(line)
        except (ValueError, OverflowError):
            return  # Ignore a malformed filtered event without reporting any of its fields.
        if event is not None:
            self.feed(event)

    def record_login(self):
        if self.opening:
            self.counts["logins after an opening"] += 1
            self.opening = False
            return
        self.counts["relogs"] += 1
        run = self.tracker.current
        if run is not None and (self.tracker._in_map or self.leaving_map):
            self.counts["relogs inside a map"] += 1
            self.relogs[(run.area, run.seed)] += 1

    def feed(self, event):
        tracker = self.tracker
        before = tracker.runs[-1] if tracker.runs else None
        entries = before.entries if before is not None else 0
        was_held = getattr(tracker, "has_held_return", False)
        if isinstance(event, log.AreaGenerated):
            self.opening = False
            self.leaving_map |= tracker._in_map
        elif isinstance(event, (log.AreaLoaded, log.GameExited)):
            self.leaving_map = False
        resolved = tracker.feed(event)
        self.leaving_map &= not tracker._in_map
        if was_held and not getattr(tracker, "has_held_return", False):
            self.counts["held reads proven" if resolved is not None else "held reads unproven"] += 1

        if isinstance(event, log.AreaLoaded):
            kind = classify_area(event.area)
            if kind in (AreaKind.HIDEOUT, AreaKind.TOWN):
                tracker.snapshot(INVENTORY, event.at)
            elif kind is AreaKind.MAP:
                self.record_next_map(event)

        latest = tracker.runs[-1] if tracker.runs else None
        if latest is not before:
            if before is not None:
                self.finish_run(before)
                del tracker.runs[:-1]  # Only the latest run can reopen. Retain earlier boundaries as integers.
            self.first = self.last = self.counts["kept lines"]
        elif latest is not None and latest.entries > entries:
            self.last = self.counts["kept lines"]

    def record_next_map(self, event):
        instance = (event.area, event.seed)
        if self.exited is not None:
            area, seed, closed = self.exited
            if instance != (area, seed):
                bucket = "next map other instance"
            elif timedelta(0) <= event.at - closed <= REENTRY_WINDOW:
                bucket = "next map same instance within 30 min"
            else:
                bucket = "next map same instance after 30 min"
            self.counts[bucket] += 1
            self.exited = None
        if self.relogs:
            self.counts["relogs with next map same instance"] += self.relogs[instance]
            self.counts["relogs with next map other instance"] += self.relogs.total() - self.relogs[instance]
            self.relogs.clear()

    def finish_run(self, run):
        self.boundaries.append(Boundary(self.first, self.last, run.entries, run.missing_segments, int(run.cost is not None)))
        self.counts["runs created"] += 1
        self.counts["runs with more than one entry"] += int(run.entries > 1)

    def print_counts(self):
        for name in SUMMARY:
            count = "n/a" if LOGIN_EVENT is None and name.startswith("held reads ") else self.counts[name]
            print(f"{name}: {count}")


def read_boundaries(path: Path) -> list[Boundary]:
    rows = []
    with path.open(encoding="ascii") as stream:
        previous = 0
        for line in stream:
            row = Boundary(*map(int, line.split()))
            if not previous < row.first <= row.last or not 0 <= row.missing <= row.entries or row.entries < 1:
                raise ValueError("Invalid boundary")
            if row.charged not in (0, 1):
                raise ValueError("Invalid cost flag")
            rows.append(row)
            previous = row.last
    return rows


def compare(before: list[Boundary], after: list[Boundary]) -> tuple[int, int, int]:
    """Match on entry ordinals and entry count. A merge or split overlaps several runs on the opposite side."""
    left, right = [0] * len(before), [0] * len(after)
    matches = i = j = 0
    while i < len(before) and j < len(after):
        a, b = before[i], after[j]
        if max(a.first, b.first) <= min(a.last, b.last):
            left[i] += 1
            right[j] += 1
            matches += a[:3] == b[:3]
        i += a.last <= b.last
        j += b.last <= a.last
    return matches, sum(count > 1 for count in right), sum(count > 1 for count in left)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", type=Path, metavar="PATH")
    parser.add_argument("--boundaries", type=Path, metavar="OUT", help="create a new integer-only boundary file")
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("A", "B"), help="compare boundary files in order")
    args = parser.parse_args()
    if (args.path is None) == (args.compare is None) or (args.compare is not None and args.boundaries is not None):
        parser.error("give PATH [--boundaries OUT] or --compare A B")
    try:
        if args.compare is not None:
            matches, merges, splits = compare(*(read_boundaries(path) for path in args.compare))
            print(f"matches: {matches}\nmerges: {merges}\nsplits: {splits}")
        else:
            replay = Replay()
            replay.run(args.path)
            if args.boundaries is not None:
                with args.boundaries.open("x", encoding="ascii") as stream:
                    stream.writelines(" ".join(map(str, row)) + "\n" for row in replay.boundaries)
            replay.print_counts()
    except Exception:  # noqa: BLE001 - A traceback can disclose Client.txt data.
        print("Could not read the input or create the boundary file.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
