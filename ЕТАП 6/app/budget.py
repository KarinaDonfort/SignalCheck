from datetime import datetime, time, timedelta, timezone
import threading

from app.providers.base import ProviderError


class DailyBudget:
    def __init__(self, daily_usd: float, max_calls: int) -> None:
        self.daily_usd = daily_usd
        self.max_calls = max_calls
        self._day = datetime.now(timezone.utc).date()
        self._calls = 0
        self._cost = 0.0
        self._reserved_cost = 0.0
        self._lock = threading.Lock()

    def start_call(self, reserved_cost_usd: float = 0.0) -> None:
        with self._lock:
            self._rollover()
            retry_after_s = self._seconds_until_rollover()
            if self._calls >= self.max_calls:
                raise ProviderError(
                    "budget",
                    "Досягнуто денний ліміт викликів моделі",
                    retryable=False,
                    status_code=429,
                    retry_after_s=retry_after_s,
                )
            if self._cost + self._reserved_cost + reserved_cost_usd > self.daily_usd:
                raise ProviderError(
                    "budget",
                    "Досягнуто денний ліміт витрат",
                    retryable=False,
                    status_code=429,
                    retry_after_s=retry_after_s,
                )
            self._calls += 1
            self._reserved_cost += max(0.0, reserved_cost_usd)

    def record(self, cost_usd: float, reserved_cost_usd: float = 0.0) -> None:
        with self._lock:
            self._rollover()
            self._reserved_cost = max(
                0.0,
                self._reserved_cost - max(0.0, reserved_cost_usd),
            )
            self._cost += max(0.0, cost_usd)

    def record_failed_call(self, reserved_cost_usd: float) -> None:
        with self._lock:
            self._rollover()
            reservation = max(0.0, reserved_cost_usd)
            self._reserved_cost = max(0.0, self._reserved_cost - reservation)
            self._cost += reservation

    def _rollover(self) -> None:
        today = datetime.now(timezone.utc).date()
        if today != self._day:
            self._day = today
            self._calls = 0
            self._cost = 0.0
            self._reserved_cost = 0.0

    @staticmethod
    def _seconds_until_rollover() -> int:
        now = datetime.now(timezone.utc)
        next_day = datetime.combine(
            now.date() + timedelta(days=1),
            time.min,
            tzinfo=timezone.utc,
        )
        return max(1, int((next_day - now).total_seconds() + 0.999))
