"""Schedule market collection and single-request league probes on one worker."""

from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
import logging
from time import monotonic
from typing import Callable
from urllib.error import HTTPError

from . import quote_age
from .price_feed import rate_limited

PROBE_SECONDS = 300
_LOG = logging.getLogger(__name__)


def _retry_after(error: HTTPError, now: datetime) -> float:
    value = next((value for key, value in (error.headers or {}).items()
                  if key.lower() == "retry-after"), "").strip()
    try:
        if value.isascii() and value.isdecimal():
            return int(value)
        return (parsedate_to_datetime(value) - now).total_seconds()
    except (ValueError, TypeError, OverflowError):
        return 0


class Collector:
    def __init__(self, interval: int, *, clock: Callable[[], float] = monotonic,
                 now: Callable[[], datetime] = quote_age.now) -> None:
        self.interval = interval
        self.clock = clock
        self.now = now
        self._probe_failed = False
        self._largest_body: tuple[str, int] | None = None
        self._status = {
            "last_cycle_started": None, "last_cycle_finished": None,
            "last_cycle_ok": None, "consecutive_failures": 0, "league_errors": {}, "max_response_bytes": None,
        }

    def status(self) -> dict:
        return self._status.copy()

    def observe_body_size(self, category: str, size: int) -> None:
        if self._largest_body is None or size > self._largest_body[1]:
            self._largest_body = category, size

    def run(self, collect: Callable, wait: Callable[[float], bool], probe: Callable | None = None) -> None:
        """Run until wait reports shutdown. Delays use a monotonic clock and start when a cycle finishes."""
        listed = None
        backoff = PROBE_SECONDS
        while True:
            error = self._cycle(collect, listed)
            if error is None:
                delay, backoff = self.interval, PROBE_SECONDS
            else:
                delay = backoff
                backoff = min(self.interval, backoff * 2)
                if rate_limited(error):
                    delay = min(self.interval, max(delay, _retry_after(error, self.now())))
            deadline = self.clock() + delay
            _LOG.info("Próxima coleta programada | horário=%s | em=%ss",
                      (self.now() + timedelta(seconds=delay)).isoformat(timespec="seconds"), delay)
            stopped, listed = self._between_cycles(
                wait, deadline, None if rate_limited(error) else probe, can_collect=error is None,
            )
            if stopped:
                return

    def _cycle(self, collect: Callable, listed: list[dict] | None) -> Exception | None:
        self._largest_body = None
        self._status = {**self._status, "last_cycle_started": self.now().isoformat()}
        started = self.clock()
        cycle_error = None
        league_errors = {}
        try:
            result = collect(listed)
            league_errors = result.league_errors
            if result.retry_error is not None:
                raise result.retry_error
        except Exception as error:
            cycle_error = error
            self._probe_failed = True  # The cycle already logs the first traceback in this outage.
            _LOG.exception("Coleta falhou | duração=%.1fs", self.clock() - started)
        ok = cycle_error is None
        max_response_bytes = None
        if self._largest_body is not None:
            category, max_response_bytes = self._largest_body
            _LOG.info("Maior resposta do poe.ninja | bytes=%s | categoria=%s", max_response_bytes, category)
        self._status = {
            **self._status, "last_cycle_finished": self.now().isoformat(), "last_cycle_ok": ok,
            "consecutive_failures": 0 if ok else self._status["consecutive_failures"] + 1,
            "league_errors": league_errors,
            "max_response_bytes": max_response_bytes,
        }
        return cycle_error

    def _between_cycles(self, wait: Callable[[float], bool], deadline: float,
                        probe: Callable | None, *, can_collect: bool) -> tuple[bool, list[dict] | None]:
        # Per replica, a rolling hour allows 12 cycles and 12 one-shot probes. With 8 auto leagues,
        # 39 categories and 3 attempts per collection request, that's at most 11,280 poe.ninja
        # request attempts (12 * (3 + 8 * 39 * 3) + 12). A triggering probe reuses its league list.
        # The auxiliary sources add at most 62 attempts: 12 RePoE uniques, 36 trade static and
        # 14 Currency Exchange/market names. For N pinned leagues the total is 1,404*N + 62.
        # Probes don't follow redirects. Applying urllib's cap (10 URLs, 4 visits each) to all
        # other attempts gives a conservative wire-level limit of 464,542 requests in auto mode.
        probe_at = self.clock() + PROBE_SECONDS
        while probe is not None and probe_at < deadline:
            if wait(max(0, probe_at - self.clock())):
                return True, None
            if self.clock() >= deadline:
                break
            delay = PROBE_SECONDS
            try:
                listed = probe()
                self._probe_failed = False
                if listed and can_collect:
                    return False, listed
            except Exception as error:
                if self._probe_failed:
                    _LOG.warning("Sondagem de ligas falhou (%s)", type(error).__name__)
                else:
                    _LOG.exception("Sondagem de ligas falhou")
                    self._probe_failed = True
                if rate_limited(error):
                    delay = min(self.interval, max(PROBE_SECONDS, _retry_after(error, self.now())))
                    deadline = max(deadline, self.clock() + delay)
            probe_at = self.clock() + delay
        return wait(max(0, deadline - self.clock())), None
