"""Progress labels with a time-remaining estimate.

The estimate is based on file sizes, not file counts: a 4-hour show takes
much longer to hash and fingerprint than a 40-minute one. After each file,
the speed so far (bytes per second) is used to estimate the time for the
bytes still to go.
"""

import os
import shutil
import sys
import time


def fmt_duration(seconds):
    """3725 -> '1h02m', 95 -> '1m35s', 7 -> '7s'."""
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes, s = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m{s:02d}s"
    hours, m = divmod(minutes, 60)
    return f"{hours}h{m:02d}m"


class Progress:
    def __init__(self, files):
        self.count = len(files)
        self.width = len(str(max(self.count, 1)))
        self.sizes = []
        for path in files:
            try:
                self.sizes.append(os.path.getsize(path))
            except OSError:
                self.sizes.append(0)
        self.total = sum(self.sizes) or 1
        self.before = [0]  # bytes in all files before file i
        for size in self.sizes:
            self.before.append(self.before[-1] + size)
        self.start = time.time()

    def tag(self, i):
        """Label for file number i (1-based), e.g. '[ 53/194  ~12m05s left]'.
        For files handled in order: everything before file i is done."""
        return self.label(i, self.before[i - 1])

    def label(self, number, done_bytes):
        """Label for when 'done_bytes' bytes are finished. Used directly when
        files finish out of order (parallel work)."""
        elapsed = time.time() - self.start
        if done_bytes > 0 and elapsed >= 1:
            remaining = max(self.total - done_bytes, 0) * elapsed / done_bytes
            eta = f"~{fmt_duration(remaining)} left"
        else:
            eta = "estimating..."
        return f"[{number:>{self.width}}/{self.count}  {eta:>15}]"

    def elapsed(self):
        return fmt_duration(time.time() - self.start)


class Bar:
    """One line at the bottom of the screen that updates in place.

    With a total:     checking  [##########..........]  50%  12,500/25,000  ~40s left
    Without a total:  reading names  12,500 folders

    Use bar.print() instead of print() while it's running, so lines scroll
    above it. Shows nothing when the output isn't a screen (cron, a file, a
    pipe), so logs stay clean.

        with Bar("checking", len(movies)) as bar:
            for m in movies:
                bar.step()
    """

    def __init__(self, label, total=None, unit=""):
        self.label, self.total, self.unit = label, total, unit
        self.done = 0
        self.start = time.monotonic()
        self.drawn = 0.0
        self.left = None   # time left worked out by the caller (text), instead of ours
        self.now = ""      # what it's working on, shown at the end
        self.on = sys.stdout.isatty()

    def __enter__(self):
        self._draw()
        return self

    def __exit__(self, *exc):
        self._clear()
        return False

    def step(self, n=1):
        self.done += n
        if self.on and time.monotonic() - self.drawn >= 0.1:
            self._draw()

    def show(self, now, left=None):
        """Say what's being worked on right now, before a slow step."""
        self.now, self.left = now, left
        self._draw()

    def print(self, *args, **kwargs):
        self._clear()
        print(*args, **kwargs)
        self._draw()

    def text(self):
        if not self.total:
            return f"  {self.label}  {self.done:,} {self.unit}".rstrip()
        part = min(self.done / self.total, 1)
        elapsed = time.monotonic() - self.start
        left = (f"~{fmt_duration(elapsed * (1 - part) / part)} left"
                if part and elapsed >= 1 else "")
        if self.left is not None:
            left = self.left
        fill = int(part * 30)
        return (f"  {self.label}  [{'#' * fill}{'.' * (30 - fill)}] {int(part * 100):>3}%  "
                f"{self.done:,}/{self.total:,}  {left}  {self.now}").rstrip()

    def _draw(self):
        if self.on:
            width = shutil.get_terminal_size().columns - 1
            sys.stdout.write("\r\033[K" + self.text()[:width])
            sys.stdout.flush()
            self.drawn = time.monotonic()

    def _clear(self):
        if self.on:
            sys.stdout.write("\r\033[K")
            sys.stdout.flush()
