"""A hard spending cap for a paid reader, counted from the usage it reports.

Before each call the cap reserves a projection: the dearest call seen so far,
or ``first_estimate_usd`` before any. A call whose projection would take the
money spent plus the money in flight past the cap is refused before it reaches
the API, so concurrent batch workers cannot jointly overshoot. After the call
the reservation is replaced by the real cost computed from the reply's usage.
A call that fails without reporting usage is charged its whole reservation,
because the provider may have billed it.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path


class SpendCapReached(RuntimeError):
    """The next call would pass the cap."""


class SpendCap:
    def __init__(self, cap_usd: float, *, first_estimate_usd: float, log_path: Path | None = None) -> None:
        if cap_usd <= 0 or first_estimate_usd <= 0:
            raise ValueError("cap and first estimate must be positive")
        self._cap = cap_usd
        self._projection = first_estimate_usd
        self._spent = 0.0
        self._in_flight = 0.0
        self._calls = 0
        self._log = Path(log_path) if log_path else None
        self._lock = threading.Lock()

    @property
    def spent_usd(self) -> float:
        with self._lock:
            return self._spent

    def reserve(self) -> float:
        with self._lock:
            projected = self._projection
            if self._spent + self._in_flight + projected > self._cap:
                raise SpendCapReached(
                    f"spend cap ${self._cap:.2f} reached: ${self._spent:.4f} spent, "
                    f"${self._in_flight:.4f} in flight, next call projected at ${projected:.4f}")
            self._in_flight += projected
            return projected

    def settle(self, reserved: float, cost: float, usage: dict | None = None, model: str = "") -> None:
        with self._lock:
            self._in_flight -= reserved
            self._spent += cost
            self._projection = max(self._projection, cost)
            self._calls += 1
            if self._log is not None:
                details = (usage or {}).get("output_tokens_details") or {}
                cached = ((usage or {}).get("input_tokens_details") or {}).get("cached_tokens", 0)
                line = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "model": model,
                        "call": self._calls, "input_tokens": (usage or {}).get("input_tokens"),
                        "cached_tokens": cached, "output_tokens": (usage or {}).get("output_tokens"),
                        "reasoning_tokens": details.get("reasoning_tokens"), "cost_usd": round(cost, 6),
                        "total_usd": round(self._spent, 6), "usage_reported": usage is not None}
                with self._log.open("a", encoding="utf-8", newline="\n") as fh:
                    fh.write(json.dumps(line) + "\n")
