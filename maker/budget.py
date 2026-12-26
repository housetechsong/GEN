"""Keeps the calls and credits of one photo under the limits of the competition."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterable
from pathlib import Path

PRICING = json.loads(Path(__file__).with_name("pricing.json").read_text(encoding="utf-8"))
CREDITS: int = PRICING["credits_per_prompt"]
CALLS: int = PRICING["calls_per_prompt"]
SAFETY = max(0.03, 90_000 / max(CREDITS, 90_000))
USABLE = CREDITS * (1 - SAFETY)
USABLE_HARD = CREDITS * (1 - 0.01)  # for the few requests that must go out
TOKENS_PER_IMAGE = 1500
CHARS_PER_TOKEN = 3.0
# Output that is really expected when a request asks for this many tokens
EXPECTED_OUTPUT = {("gpt-6.2-sol", 44000): 30000, ("gpt-6.2-sol", 32768): 24000, ("gpt-6.2-sol", 8192): 2048}


def price(model: str, kind: str) -> float:
    """Credits for one token of `kind`, input or output."""
    rate: float = PRICING["models"][model][f"{kind}_credits_per_token"]
    return rate


def cost(model: str, input_tokens: int, output_tokens: int) -> float:
    prefix = "long_" if input_tokens > PRICING["long_context_above_input_tokens"] else ""
    return input_tokens * price(model, f"{prefix}input") + output_tokens * price(model, f"{prefix}output")


def estimate(model: str, chars: int, images: int, output_tokens: int) -> float:
    return cost(model, int(chars / CHARS_PER_TOKEN) + images * TOKENS_PER_IMAGE, output_tokens)


def expected_output(model: str, cap: int) -> int:
    return EXPECTED_OUTPUT.get((model, cap), cap)


class Budget:
    def __init__(self) -> None:
        self.calls = 0
        self.credits = 0.0
        self._held_calls = 0
        self._held_credits = 0.0
        self._lock = threading.Lock()

    def allows(
        self, estimates: Iterable[float], keep_calls: int = 0, keep_credits: float = 0.0, *, hard: bool = False
    ) -> bool:
        estimates = list(estimates)
        with self._lock:
            calls = self.calls + self._held_calls + len(estimates) + keep_calls
            credits = self.credits + self._held_credits + sum(estimates) + keep_credits
        return calls <= CALLS and credits <= (USABLE_HARD if hard else USABLE)

    def reserve(self, amount: float, *, hard: bool = False) -> bool:
        with self._lock:
            calls = self.calls + self._held_calls + 1
            credits = self.credits + self._held_credits + amount
            if calls > CALLS or credits > (USABLE_HARD if hard else USABLE):
                return False
            self._held_calls += 1
            self._held_credits += amount
            return True

    def settle(self, reserved: float, charged: float) -> None:
        with self._lock:
            self._held_calls -= 1
            self._held_credits -= reserved
            self.calls += 1
            self.credits += charged
