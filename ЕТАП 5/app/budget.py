from datetime import datetime, timezone

from app.providers.base import ProviderError


class DailyBudget:
    def __init__(self, daily_usd: float, max_calls: int) -> None:
        self.daily_usd = daily_usd
        self.max_calls = max_calls
        self._day = datetime.now(timezone.utc).date()
        self._calls = 0
        self._cost = 0.0

    def start_call(self) -> None:
        self._rollover()
        if self._calls >= self.max_calls:
            raise ProviderError(
                "budget",
                "Досягнуто денний ліміт викликів моделі",
                retryable=False,
                status_code=429,
            )
        if self._cost >= self.daily_usd:
            raise ProviderError(
                "budget",
                "Досягнуто денний ліміт витрат",
                retryable=False,
                status_code=429,
            )
        self._calls += 1

    def record(self, cost_usd: float) -> None:
        self._rollover()
        self._cost += max(0.0, cost_usd)

    def _rollover(self) -> None:
        today = datetime.now(timezone.utc).date()
        if today != self._day:
            self._day = today
            self._calls = 0
            self._cost = 0.0
