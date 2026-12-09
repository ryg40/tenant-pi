"""Shared stale-while-refresh cache for slow Servr child commands (Chatr list, Configuratr inventory).

Answers from the last result and refreshes it in the background when the last check is at least `ttl` seconds old:
- No lock is held while `run()` executes.
- At most one background refresh runs at a time.
- Before the first result exists, callers wait on a condition for that single run so the first answer is real and fresh.
- Once any result exists, every caller returns immediately with a `Snapshot` whose `age` and `wall_time` are always
  those of the stored result (never the request time and never reset on a failed refresh).
- A failed refresh keeps the last successful value and its original timestamp, and records the failure in `error`.
Python 3 standard library only.
"""
import threading
import time
from typing import NamedTuple


class Snapshot(NamedTuple):
    """One immutable reading from `LastResult.read()`."""

    has_value: bool
    value: object
    age: float
    wall_time: float
    error: object
    refreshing: bool


def format_age(seconds):
    """A short human-readable age from non-negative seconds, e.g. '0s ago', '42s ago', '2m 5s ago'."""
    total = max(0, int(seconds))
    if total < 60:
        return f'{total}s ago'
    minutes, rem_s = divmod(total, 60)
    if minutes < 60:
        return f'{minutes}m {rem_s}s ago' if rem_s else f'{minutes}m ago'
    hours, rem_m = divmod(minutes, 60)
    if hours < 24:
        return f'{hours}h {rem_m}m ago' if rem_m else f'{hours}h ago'
    days, rem_h = divmod(hours, 24)
    return f'{days}d {rem_h}h ago' if rem_h else f'{days}d ago'


def utc_text(wall_seconds):
    """UTC timestamp matching Configuratr's format: 'YYYY-MM-DD HH:MM:SS UTC'."""
    return time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(wall_seconds))


def utc_iso(wall_seconds):
    """ISO-8601 UTC timestamp with second precision: 'YYYY-MM-DDTHH:MM:SSZ'."""
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(wall_seconds))


class LastResult:
    """Keep the last successful result of a slow command and refresh it in the background.

    `run()` takes no arguments and returns `(ok, value, error)`:
    - `(True, value, None)` replaces the stored value, updates its timestamps and clears `error`.
    - `(False, None, error)` keeps any previous successful value and its timestamps, and records `error`.
    """

    def __init__(self, run, ttl, *, wait_timeout=None, fallback_error=None, log=None, name='refresh',
                 monotonic=time.monotonic, wall=time.time):
        self._run = run
        self._ttl = ttl
        self._wait_timeout = wait_timeout
        self._fallback_error = fallback_error
        self._log = log
        self._name = name
        self._monotonic = monotonic
        self._wall = wall
        self._cond = threading.Condition()
        self._has_result = False
        self._has_value = False
        self._value = None
        self._fetched_at = None
        self._fetched_wall = None
        self._checked_at = None
        self._error = None
        self._running = False
        self._stopped = False
        self._thread = None

    def _start_refresh_locked(self):
        self._running = True
        thread = threading.Thread(target=self._worker, daemon=True)
        self._thread = thread
        thread.start()

    def _worker(self):
        ok, value, error = False, None, self._fallback_error
        try:
            ok, value, error = self._run()
        except Exception as exc:  # never expose raw exception text to a page
            if self._log is not None:
                self._log(f'{self._name}: {type(exc).__name__}')
            ok, value, error = False, None, self._fallback_error
        finally:
            now = self._monotonic()
            wall_now = self._wall()
            with self._cond:
                if not self._stopped:
                    self._has_result = True
                    self._checked_at = now
                    if ok:
                        self._has_value = True
                        self._value = value
                        self._fetched_at = now
                        self._fetched_wall = wall_now
                        self._error = None
                    else:
                        if not self._has_value:
                            self._fetched_at = now
                            self._fetched_wall = wall_now
                        self._error = error if error is not None else self._fallback_error
                self._running = False
                if self._thread is threading.current_thread():
                    self._thread = None
                self._cond.notify_all()

    def read(self):
        """Return a `Snapshot`. Waits only when no result exists yet; otherwise returns immediately and triggers at
        most one background refresh when the last check is at least `ttl` seconds old."""
        with self._cond:
            if not self._has_result:
                if self._stopped:
                    return Snapshot(False, None, 0.0, self._wall(), self._fallback_error, False)
                if not self._running:
                    self._start_refresh_locked()
                self._cond.wait_for(
                    lambda: self._has_result or self._stopped or not self._running,
                    timeout=self._wait_timeout,
                )
                if not self._has_result:
                    return Snapshot(False, None, 0.0, self._wall(), self._fallback_error, self._running)
            now = self._monotonic()
            if not self._stopped and not self._running and now - self._checked_at >= self._ttl:
                self._start_refresh_locked()
            age = max(0.0, now - self._fetched_at)
            return Snapshot(self._has_value, self._value, age, self._fetched_wall, self._error, self._running)

    def wait_idle(self, timeout=None):
        """Wait until no background refresh is running. Returns True when idle, False on timeout."""
        with self._cond:
            return self._cond.wait_for(lambda: not self._running, timeout=timeout)

    def stop(self, wait=None):
        """Prevent further refreshes, wake any waiter, and optionally join the running refresh thread."""
        with self._cond:
            self._stopped = True
            thread = self._thread
            self._cond.notify_all()
        if wait and thread is not None and thread is not threading.current_thread():
            thread.join(wait)
