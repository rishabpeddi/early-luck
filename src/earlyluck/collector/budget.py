"""Credit budget: reads the provider's own used/remaining headers after each call.

Alerts once per threshold crossing; above the hard stop, further odds calls are refused.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Budget:
    alert_shares: list[float]
    hard_stop_share: float
    alert: Callable[[str, str], None] = lambda key, msg: None
    used: int | None = None
    remaining: int | None = None
    _alerted: set[float] = field(default_factory=set)

    @property
    def used_share(self) -> float | None:
        if self.used is None or self.remaining is None or (self.used + self.remaining) == 0:
            return None
        return self.used / (self.used + self.remaining)

    def check(self) -> None:
        """Call before an odds request."""
        s = self.used_share
        if s is not None and s >= self.hard_stop_share:
            raise BudgetExceeded(f"credit use {s:.1%} >= hard stop {self.hard_stop_share:.0%}")

    def update(self, headers: dict[str, str]) -> None:
        """Call after an odds request with the response headers."""
        try:
            self.used = int(float(headers["x-requests-used"]))
            self.remaining = int(float(headers["x-requests-remaining"]))
        except (KeyError, ValueError):
            return
        s = self.used_share
        if s is None:
            return
        for t in sorted(self.alert_shares):
            if s >= t and t not in self._alerted:
                self._alerted.add(t)
                self.alert(f"budget_{t}", f"Odds API credits {s:.0%} used ({self.used} used, {self.remaining} left)")
        if s < min(self.alert_shares, default=1.0):
            self._alerted.clear()  # allowance reset (new billing period)
