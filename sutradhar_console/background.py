# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What the console does by itself, and that it is said when one of those things fails.

The console has a few pieces of work nobody asks for: once a minute it looks at work that is not moving, it reads
what is new for search, and twice a minute it looks at the clock for routines. Each is a `Task`. A task that raises
is logged with its name, counted, and tried again at its next turn; the tasks beside it in the same loop still run.
When one has failed so many times in a row (`background_tell_after`), the owner is told once, and once more when it
works again. The Settings page shows each task: when it last ran, or since when it fails.

`Workers` owns the threads. They start when the console starts and end when it ends: a stop event wakes every loop,
each thread is waited for a bounded time, and only then is the database pool closed. Nothing here starts a thread
when it is merely constructed.
"""
from __future__ import annotations

import threading
import time

from . import logs


class Task:
    """One piece of background work. `run()` does it once; what it returns, if a string, is a note for the page
    ("2 files could not be read"). `label` names it on the page; `means` says what is not happening while it fails,
    as the end of a sentence that begins "Until it works again, "."""

    def __init__(self, name: str, label: str, means: str, run, every: int = 1):
        self.name, self.label, self.means, self.run, self.every = name, label, means, run, max(1, every)
        self.last_ok: float | None = None       # when it last ran without raising
        self.took = 0.0                         # how long that run took, in seconds
        self.failing = 0                        # failures in a row
        self.failed_since: float | None = None  # when the first of them was
        self.error = ""                         # the last one: its kind and place (logs.where), never its words
        self.told = False                       # the owner has been told it is failing, and not yet that it is back
        self.note = ""


def span(seconds: float) -> str:
    """A length of time in plain words: "under a minute", "3 minutes", "2 hours", "4 days"."""
    s = max(0, int(seconds))
    for size, one in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if s >= size:
            n = s // size
            return f"{n} {one}{'' if n == 1 else 's'}"
    return "under a minute"


class Workers:
    """The console's background threads, started and stopped as one.

    `tell(task, back)` says to the owner that a task is failing (`back` false) or works again (`back` true); it may
    raise, and is then tried again at the task's next turn. `tell_after()` gives how many failures in a row come
    before he is told (0: never)."""

    def __init__(self, tell=None, tell_after=lambda: 5, clock=time.time):
        self.tell, self.tell_after, self.clock = tell, tell_after, clock
        self.stopping = threading.Event()
        self.tasks: list[Task] = []
        self.loops: list[tuple[str, float, list[Task], bool]] = []
        self.owned: list = []
        self.threads: list[threading.Thread] = []
        self.started: float | None = None

    # ---- what is to run
    def loop(self, name: str, seconds: float, tasks: list[Task], at_once: bool = False) -> None:
        """One thread: every `seconds`, each of `tasks` in order (a task with `every` n only at each nth turn).
        `at_once`: the first turn comes as the thread starts, not after the first wait."""
        self.loops.append((name, seconds, tasks, at_once))
        self.tasks.extend(tasks)

    def own(self, worker) -> None:
        """A worker with a thread of its own and `start()` and `stop()`: started and stopped with the rest."""
        self.owned.append(worker)

    # ---- start and stop
    def start(self) -> None:
        self.started = self.clock()
        for w in self.owned:
            w.start()
        for name, seconds, tasks, at_once in self.loops:
            t = threading.Thread(target=self._turns, args=(seconds, tasks, at_once), name=f"sutradhar-{name}", daemon=True)
            t.start()
            self.threads.append(t)

    def stop(self, timeout: float = 10.0) -> list[str]:
        """Ends every thread and waits for them, `timeout` seconds in all. Returns the names of those still running
        (work in the middle of a long step): they are daemon threads and do not keep the process alive."""
        self.stopping.set()
        until = time.monotonic() + timeout
        left = []
        for w in self.owned:
            if not w.stop(max(0.0, until - time.monotonic())):
                left.append(type(w).__name__)
        for t in self.threads:
            t.join(max(0.0, until - time.monotonic()))
            if t.is_alive():
                left.append(t.name)
        if left:
            logs.warn(f"background: still in the middle of its work when the console stopped: {', '.join(left)}")
        return left

    def alive(self) -> list[str]:
        return [t.name for t in self.threads if t.is_alive()] + [type(w).__name__ for w in self.owned if w.alive()]

    def _turns(self, seconds: float, tasks: list[Task], at_once: bool) -> None:
        n = 0
        if not at_once and self.stopping.wait(seconds):
            return
        while not self.stopping.is_set():
            self.turn(tasks, n)
            n += 1
            if self.stopping.wait(seconds):
                return

    def turn(self, tasks: list[Task], n: int) -> None:
        """The nth turn of a loop: each task whose turn it is, in order, whatever became of the one before it."""
        for task in tasks:
            if self.stopping.is_set():
                return
            if n % task.every == 0:
                self.go(task)

    # ---- one run of one task
    def go(self, task: Task) -> bool:
        """Runs the task once. Never raises: a failure is logged with the task's name, counted, and said to the owner
        once it has happened `tell_after()` times in a row; the first run that works after that is said once too."""
        start = self.clock()
        try:
            note = task.run()
        except Exception as e:                  # noqa: BLE001  whatever it is, the next task and the next turn still come
            if self.stopping.is_set():          # cut off by the console ending (its pool is closed under it): not a failure of the task
                logs.line(f"background: {task.name} was cut off as the console stopped")
                return False
            task.failing += 1
            task.failed_since = task.failed_since or start
            task.error = logs.where(e)
            logs.warn(f"background: {task.name} failed, {task.failing} in a row ({task.error})")
            after = self._after()
            if after and task.failing >= after and not task.told:
                task.told = self._say(task, back=False)
            return False
        now = self.clock()
        task.took, task.last_ok, task.note = now - start, now, note if isinstance(note, str) else ""
        if task.failing:
            logs.line(f"background: {task.name} works again, after {task.failing} failure{'' if task.failing == 1 else 's'} in a row")
            task.failing, task.failed_since, task.error = 0, None, ""
        if task.told and self._say(task, back=True):
            task.told = False
        return True

    def _after(self) -> int:
        try:
            return max(0, int(self.tell_after()))
        except Exception:                       # noqa: BLE001  a setting that cannot be read: the number it comes with
            return 5

    def _say(self, task: Task, back: bool) -> bool:
        """Whether the owner was told. When telling fails too (the database may be what is down), it is logged and
        tried again at the task's next turn."""
        if not self.tell:
            return False
        try:
            self.tell(task, back)
            return True
        except Exception as e:                  # noqa: BLE001
            logs.warn(f"background: the owner could not be told that {task.name} {'works again' if back else 'is failing'} ({logs.where(e)})")
            return False

    # ---- for the Settings page
    def view(self) -> list[dict]:
        """Each task in plain words: its label, whether it is failing, and one or two sentences."""
        now, out = self.clock(), []
        for t in self.tasks:
            if t.failing:
                worked = (f"It last worked {span(now - t.last_ok)} ago." if t.last_ok is not None
                          else "It has not worked since the console started.")
                words = (f"Failing: {t.failing} time{'' if t.failing == 1 else 's'} in a row, for {span(now - (t.failed_since or now))}. "
                         f"{worked} Until it works again, {t.means}. The console's log has each failure ({t.error}).")
            elif t.last_ok is None:
                words = "Not run yet since the console started."
            else:
                took = "under a second" if t.took < 1 else f"{int(t.took)} second{'' if int(t.took) == 1 else 's'}"
                words = f"Last ran {span(now - t.last_ok)} ago and took {took}." + (f" {t.note}" if t.note else "")
            out.append({"name": t.name, "label": t.label, "failing": bool(t.failing), "words": words})
        return out
