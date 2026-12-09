"""What Weiter and Zurück step through inside the running program row.

Weiter (POST /program/next) and Zurück (POST /program/back) first ask the
running row whether something in it takes the press: today its song (every
slide, then black; app/songs.py), later e.g. the pages of a Bible passage.
Only when nothing takes it does the program move: Weiter starts the next
row, Zurück chooses the row before as "Als Nächstes" (app/api/program.py).

A stepper is registered once at import (``register``) and has two calls:

    state(app_state, item, direction) -> dict | None
        What the press would do now ("step", "key", ...), or None when the
        stepper has nothing to step in this row (not on screen, done, its
        screen does not answer). Read-only, no network: GET /program/status
        and the page's labels use it. "key" names the state stepped from;
        a page sends it back as "expected_step".

    step(request, item, direction, expected) -> answer | None
        Do the step (under the stepper's own lock; the caller holds the
        program lock). None when the stepper does not take it after all
        (the program moves on); a dict (200) or a Response (409 "program
        moved on" when ``expected`` no longer matches, 502 ...).

``direction`` is "next" or "back". The first stepper with a state wins.
"""

from __future__ import annotations

from typing import Callable, List, Optional, Protocol

DIRECTIONS = ("next", "back")


class RowStepper(Protocol):
    name: str

    def state(self, app_state, item: dict, direction: str) -> Optional[dict]: ...

    async def step(self, request, item: dict, direction: str, expected: Optional[str]): ...


STEPPERS: List[RowStepper] = []


def register(stepper: RowStepper) -> RowStepper:
    if all(existing.name != stepper.name for existing in STEPPERS):
        STEPPERS.append(stepper)
    return stepper


def row_state(app_state, item: Optional[dict], direction: str) -> Optional[dict]:
    """The first stepper's state for this press, with its "by" (name)."""
    if not item:
        return None
    for stepper in STEPPERS:
        state = stepper.state(app_state, item, direction)
        if state is not None:
            return {**state, "by": stepper.name}
    return None


async def row_step(request, item: Optional[dict], direction: str, expected: Optional[str]):
    """The first stepper that takes the press; None when none does."""
    if not item:
        return None
    for stepper in STEPPERS:
        if stepper.state(request.app.state, item, direction) is None:
            continue
        answer = await stepper.step(request, item, direction, expected)
        if answer is not None:
            return answer
    return None


class FunctionStepper:
    """A stepper from two functions (what app/songs.py registers)."""

    def __init__(self, name: str, state: Callable, step: Callable) -> None:
        self.name, self._state, self._step = name, state, step

    def state(self, app_state, item, direction):
        return self._state(app_state, item, direction)

    async def step(self, request, item, direction, expected):
        return await self._step(request, item, direction, expected)
