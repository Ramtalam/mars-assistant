"""Routines: prompts Mars runs by itself at set times while it's open (e.g. a morning briefing).

Routines are read-only: they can look things up and draft, but tools that send, submit, click
around websites or control apps are switched off while a routine runs.
"""
from __future__ import annotations

import datetime as dt
import queue
import re
import threading

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def normalise(routines: list[dict]) -> list[dict]:
    out = []
    for r in routines or []:
        if not isinstance(r, dict) or not r.get("prompt") or not r.get("enabled", True):
            continue
        m = re.match(r"^(\d{1,2}):(\d{2})$", str(r.get("time", "")))
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            continue
        days = [d[:3].lower() for d in (r.get("days") or DAYS)]
        out.append({"name": r.get("name") or "Routine", "hour": int(m.group(1)), "minute": int(m.group(2)),
                    "days": [d for d in days if d in DAYS], "prompt": r["prompt"],
                    "speak": bool(r.get("speak", True))})
    return out


def due(routine: dict, now: dt.datetime, last_run: dict) -> bool:
    if DAYS[now.weekday()] not in routine["days"]:
        return False
    at = now.replace(hour=routine["hour"], minute=routine["minute"], second=0, microsecond=0)
    # due for up to 30 minutes after its time (e.g. Mac just woke up), once a day
    return at <= now < at + dt.timedelta(minutes=30) and last_run.get(routine["name"]) != now.date()


class Scheduler(threading.Thread):
    def __init__(self, routines: list[dict], events: queue.Queue, clock=dt.datetime.now):
        super().__init__(daemon=True)
        self.routines = normalise(routines)
        self.events, self.clock = events, clock
        self.last_run: dict = {}
        self._stop = threading.Event()

    def find(self, name: str) -> dict | None:
        name = name.lower().strip()
        return next((r for r in self.routines if r["name"].lower() == name or name in r["name"].lower()), None)

    def tick(self) -> None:
        now = self.clock()
        for r in self.routines:
            if due(r, now, self.last_run):
                self.last_run[r["name"]] = now.date()
                self.events.put(("routine", r["name"]))

    def run(self) -> None:
        while not self._stop.wait(20):
            self.tick()

    def stop(self) -> None:
        self._stop.set()
