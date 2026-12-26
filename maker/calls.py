"""Sends requests to the models, waits when a service is busy, and books what each request costs."""

from __future__ import annotations

import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from openai import APIConnectionError, APIError, APITimeoutError

from . import budget, edits
from . import settings as s

DROPPED = (httpx.TransportError, ConnectionError, TimeoutError)
Content = list[dict[str, Any]]


class Models(Protocol):
    def create(self, *, request_id: int, **params: Any) -> Any: ...


class CallFailed(Exception):
    """A request failed for good. The photo has to be tried again later."""


@dataclass
class Call:
    id: int
    model: str
    effort: str
    instructions: str
    content: Content
    cap: int  # most output tokens to ask for
    answer: dict[str, Any] | None = None  # format of a JSON answer
    kind: str = ""  # "edit" or "whole" for a request that improves a module
    held: int = 0  # output tokens to set aside, 0 for the usual amount
    hard: bool = False  # may use the last credits
    judges: bool = False  # compares two versions
    reserved: float = 0.0

    def estimate(self, output: int) -> float:
        chars = len(self.instructions) + sum(len(part.get("text", "")) for part in self.content)
        images = sum(part["type"] == "input_image" for part in self.content)
        return budget.estimate(self.model, chars, images, output)

    @property
    def usual_cost(self) -> float:
        return self.estimate(budget.expected_output(self.model, self.cap))

    @property
    def planned_cost(self) -> float:
        return self.estimate(min(self.held, self.cap)) if self.held else self.usual_cost

    @property
    def full_cost(self) -> float:
        return self.estimate(self.cap)


class Desk:
    """All requests of one photo go through here."""

    def __init__(self, models: Models, pool: ThreadPoolExecutor, kept_for_lean: float) -> None:
        self.budget = budget.Budget()
        self.kept_for_lean = kept_for_lean
        self.cut_off: set[int] = set()  # ids of requests whose reply hit the output cap
        self.last_output: dict[str, int] = {}  # by kind of request
        self.thinking: dict[tuple[str, str], int] = {}  # by model and effort
        self.judge_cost = 0.0  # what the last question to the judge cost
        self._models, self._pool = models, pool

    def fits(self, call: Call, after: Sequence[float] = ()) -> bool:
        """Whether the call fits now, with the questions that follow it, and also when it uses its whole output cap."""
        planned = self.budget.allows([call.planned_cost], keep_calls=len(after), keep_credits=sum(after))
        return planned and self.fits_in_full([call])

    def fits_in_full(self, calls: Sequence[Call]) -> bool:
        return self.budget.allows([self.kept_for_lean, *(call.full_cost for call in calls)])

    def capped(self, kind: str, cap: int) -> int:
        last = self.last_output.get(kind)
        return min(cap, max(s.CAP_FLOOR, int(s.CAP_SLOPE * last + s.CAP_MARGIN))) if last else cap

    def send(self, calls: Sequence[Call]) -> list[Any]:
        """The replies, with None for a request that did not fit the budget or got no complete reply."""
        waiting = [self._pool.submit(self._send, call) if admitted else None for call, admitted in self._admit(calls)]
        replies = [future.result() if future else None for future in waiting]
        for call, reply in zip(calls, replies, strict=True):
            if reply is not None:
                self._learn(call, reply.usage)
        return replies

    def send_one(self, call: Call) -> Any:
        return self.send([call])[0]

    def _admit(self, calls: Sequence[Call]) -> list[tuple[Call, bool]]:
        accepted: list[float] = []
        fitting = []
        for call in calls:
            leans = call.id in (s.ID_LEAN, s.ID_STANDS)
            kept = [] if leans else [self.kept_for_lean]
            fitting.append(self.budget.allows([*accepted, call.full_cost, *kept], hard=leans and s.LEAN_LAST_CREDITS))
            if fitting[-1]:
                accepted.append(call.full_cost)
        admitted = []
        for call, fit in zip(calls, fitting, strict=True):
            call.reserved = call.planned_cost
            admitted.append((call, fit and self.budget.reserve(call.reserved, hard=call.hard)))
        return admitted

    def _learn(self, call: Call, usage: Any) -> None:
        read, written = getattr(usage, "input_tokens", 0), getattr(usage, "output_tokens", 0)
        if not read or not written:
            return
        if call.judges:
            self.judge_cost = budget.cost(call.model, read, written)
        elif call.kind:
            thinking = getattr(getattr(usage, "output_tokens_details", None), "reasoning_tokens", None)
            if thinking is not None:
                self.thinking[call.model, call.effort] = thinking

    def _send(self, call: Call) -> Any:
        params: dict[str, Any] = {
            "model": call.model,
            "store": False,
            "service_tier": "default",
            "reasoning": {"effort": call.effort},
            "max_output_tokens": min(call.cap, s.OUTPUT_HARD_LIMIT),
            "instructions": call.instructions,
            "input": [{"role": "user", "content": call.content}],
        }
        if call.answer is not None:
            params["text"] = call.answer
        usage = None
        try:
            reply = self._patiently(call.id, params)
            usage = reply.usage
            if usage is None:
                raise CallFailed(f"call {call.id}: reply without usage")
            return reply if self._usable(call, reply) else None
        except APIConnectionError:
            raise
        except APIError as error:
            raise CallFailed(f"call {call.id}: {error}") from error
        except ValueError as error:
            if not any(sign in str(error).lower() for sign in s.CALL_LOGIN_SIGNS):
                raise
            raise CallFailed(f"call {call.id}: {error}") from error
        finally:
            self.budget.settle(call.reserved, self._charge(call, usage))

    def _usable(self, call: Call, reply: Any) -> bool:
        reason = getattr(reply.incomplete_details, "reason", None) if reply.status == "incomplete" else None
        if reason == "max_output_tokens":
            self.cut_off.add(call.id)
            if call.kind:
                self.last_output.pop(call.kind, None)
        elif call.kind and call.model == s.SOL and call.effort != "max":
            self.last_output[call.kind] = int(getattr(reply.usage, "output_tokens", 0) or 0)
        if reply.status == "completed":
            return True
        # Line edits that were complete before the reply was cut off can still be used.
        return call.model == s.FINISHER and call.id in self.cut_off and edits.has_line_edits(reply.output_text)

    @staticmethod
    def _charge(call: Call, usage: Any) -> float:
        if usage is not None:
            return budget.cost(call.model, getattr(usage, "input_tokens", 0), getattr(usage, "output_tokens", 0))
        return max(call.reserved, call.full_cost) if call.held else call.reserved

    def _patiently(self, number: int, params: dict[str, Any]) -> Any:
        overloads, drops = iter(s.CALL_OVERLOAD_WAITS), iter(s.CALL_DROP_WAITS)
        attempts = s.CALL_TIMEOUT_TRIES + len(s.CALL_OVERLOAD_WAITS) + len(s.CALL_DROP_WAITS)
        for left in reversed(range(attempts)):
            try:
                return self._models.create(request_id=number, **params)
            except APITimeoutError:
                if not left or attempts - left == s.CALL_TIMEOUT_TRIES:
                    raise
            except DROPPED:
                wait = next(drops, None)
                if wait is None or not left:
                    raise
                time.sleep(wait)
            except APIError as error:
                wait = next(overloads, None)
                if wait is None or not left or not any(sign in str(error) for sign in s.CALL_OVERLOAD_SIGNS):
                    raise
                time.sleep(wait)
        raise AssertionError("unreachable")
