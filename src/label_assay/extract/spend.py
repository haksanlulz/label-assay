"""A meter for a paid reader, counted from the usage it reports, with an
optional hard spending cap.

Before each call the reader asks to reserve its worst-case cost: its input
allowance and its output-token limit (sent with the request, so the provider
stops there) at full price. A call whose reservation would take the money spent
plus the money in flight past the cap is refused before it reaches the API, so
concurrent batch workers cannot jointly overshoot. After the call the
reservation is replaced by the real cost computed from the reply's usage. A call
that fails without reporting usage is charged its whole reservation, because
the provider may have billed it.

The cap holds as long as no call costs more than its reservation. If one ever
does (an input larger than its allowance), the log line says so and every later
reservation is raised to at least that cost.

One meter serves the whole process. Its cap and log path can be changed while
it runs; the money already spent stays counted.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path


class SpendCapReached(RuntimeError):
    """The next call would pass the cap."""


class SpendCap:
    def __init__(self, cap_usd: float | None = None, *, log_path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._spent = 0.0
        self._in_flight = 0.0
        self._dearest = 0.0
        self._calls = 0
        self._cap: float | None = None
        self._log: Path | None = None
        self.configure(cap_usd, log_path)

    def configure(self, cap_usd: float | None, log_path: Path | None) -> None:
        if cap_usd is not None and cap_usd <= 0:
            raise ValueError("a cap must be positive")
        with self._lock:
            self._cap = cap_usd
            self._log = Path(log_path) if log_path else None

    @property
    def cap_usd(self) -> float | None:
        with self._lock:
            return self._cap

    @property
    def spent_usd(self) -> float:
        with self._lock:
            return self._spent

    def reserve(self, ceiling_usd: float) -> float:
        """Reserve one call at its worst-case cost and return the amount held."""
        if ceiling_usd <= 0:
            raise ValueError("a call's worst-case cost must be positive")
        with self._lock:
            reserved = max(ceiling_usd, self._dearest)
            if self._cap is not None and self._spent + self._in_flight + reserved > self._cap:
                raise SpendCapReached(
                    f"spend cap ${self._cap:.2f} reached: ${self._spent:.4f} spent, "
                    f"${self._in_flight:.4f} in flight, next call reserved at ${reserved:.4f}")
            self._in_flight += reserved
            return reserved

    def settle(self, reserved: float, cost: float, usage: dict | None = None, model: str = "") -> None:
        with self._lock:
            self._in_flight -= reserved
            self._spent += cost
            self._dearest = max(self._dearest, cost)
            self._calls += 1
            if self._log is not None:
                details = (usage or {}).get("output_tokens_details") or {}
                cached = ((usage or {}).get("input_tokens_details") or {}).get("cached_tokens", 0)
                line = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "model": model,
                        "call": self._calls, "input_tokens": (usage or {}).get("input_tokens"),
                        "cached_tokens": cached, "output_tokens": (usage or {}).get("output_tokens"),
                        "reasoning_tokens": details.get("reasoning_tokens"), "cost_usd": round(cost, 6),
                        "total_usd": round(self._spent, 6), "usage_reported": usage is not None,
                        "over_reservation": cost > reserved}
                with self._log.open("a", encoding="utf-8", newline="\n") as fh:
                    fh.write(json.dumps(line) + "\n")
