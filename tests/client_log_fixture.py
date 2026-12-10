"""Synthetic Client.txt lines in the game's format."""

from datetime import UTC, datetime, timedelta

from truediv.log_watcher import ClientTail

MAP = ("MapPit", 7, "Pit")
OTHER_MAP = ("MapIceCave", 8, "Ice Cave")
HIDEOUT = ("HideoutSummit", 1, "Summit Hideout")
TOWN = ("G1_town", 2, "Clearfell Encampment")
START = datetime(2026, 11, 1, 15, tzinfo=UTC)


class ClientLog:
    def __init__(self, path, start=START):
        self.path, self.start, self.at = path, start, start
        self.pid = 4242
        self.path.touch()

    def append(self, message, *, seconds=1):
        self.at += timedelta(seconds=seconds)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(f"{self.at.astimezone():%Y/%m/%d %H:%M:%S} 1000 abc [DEBUG Client {self.pid}] {message}\n")

    def generate(self, area, *, seconds=1):
        self.append(f'Generating level 80 area "{area[0]}" with seed {area[1]}', seconds=seconds)

    def load(self, area):
        self.append(f"[SCENE] Set Source [{area[2]}]")
        self.append(f"[LOADING SCREEN] ({area[2]}) Duration = 2.0 seconds")

    def visit(self, area, *, seconds=1):
        self.generate(area, seconds=seconds)
        self.load(area)

    def tail(self):
        return ClientTail(self.path, clock=lambda: self.at, mono=lambda: (self.at - self.start).total_seconds())

    def feed(self, tail, tracker):
        tail.poll()
        for event in tail.drain():
            tracker.feed(event)
