"""Which model improves the module in each step, and what it is told to look at.

The first steps are the same for every photo. After them the short schedule follows: line edits by FINISHER for as long as
the credits allow one, then up to LEFTOVER_EDITS cheaper ones. A photo without room for the first of the edits by FINISHER
follows the long schedule instead.
"""

from __future__ import annotations

from dataclasses import dataclass

from .prompts import text
from .settings import CAREFUL, FINISHER, FINISHER_FIRST_STEP, JUDGE_DRAW, SHAPE_EDIT, SOL, SURFACE_DETAIL, SURFACE_EDIT

Worker = tuple[str, str]  # model and effort


@dataclass(frozen=True)
class Step:
    worker: Worker | None  # None skips the step
    fallback: Worker | None = None  # when the first choice does not fit the budget
    edit: bool = False  # change some lines instead of writing the whole module again
    focus: str = ""
    nudges: tuple[str, ...] = ()
    angles: int = 2  # how many views the judge compares
    draw: float = JUDGE_DRAW  # how much worse the new version may be

    def nudge(self, slanted: bool) -> str:
        return "".join(text(f"nudge_{name}") for name in self.nudges if slanted or name != "playbook")


HIGH, XHIGH = (SOL, "high"), (SOL, "xhigh")
FIRST = (
    Step(XHIGH, HIGH, focus="shape"),
    Step(XHIGH, HIGH, focus="materials"),
    Step(XHIGH, HIGH, nudges=("playbook",)),
    Step(XHIGH, HIGH, focus="surface" if SURFACE_DETAIL else ""),
    Step(XHIGH, HIGH, nudges=("playbook",)),
)
DETAILS = Step(XHIGH, HIGH, nudges=("details",))
DETAILS_EDIT = Step(XHIGH, HIGH, edit=True, nudges=("details",))
LAST_EDIT = Step(XHIGH, HIGH, edit=True, nudges=("details",), angles=1)

FINISHING = Step((FINISHER, "high"), edit=True, nudges=("biggest_faults",))
SURFACES = Step((FINISHER, "high"), edit=True, focus="surface_edit") if SURFACE_EDIT else FINISHING
SHAPES = Step((FINISHER, "high"), edit=True, nudges=("shape_first",)) if SHAPE_EDIT else FINISHING
SHORT = FIRST[:FINISHER_FIRST_STEP] + (SHAPES, SURFACES) + (FINISHING,) * (12 - FINISHER_FIRST_STEP)
LEFTOVER = Step(HIGH, edit=True, nudges=("biggest_faults", "keep_light"), draw=0.0)  # after the edits by FINISHER
LONG = FIRST + (
    Step((SOL, "max"), XHIGH, nudges=("details", "checked_work")),
    Step((CAREFUL, "high"), edit=True, nudges=("careful_edit", "details")),
    DETAILS,
    Step((CAREFUL, "high"), edit=True, nudges=("careful_edit", "details", "raised")),
    DETAILS,
    DETAILS,
    DETAILS_EDIT,
    DETAILS_EDIT,
    LAST_EDIT,
)
TAIL = (LAST_EDIT, LAST_EDIT)

# When the long schedule does not fit the credits, its steps get cheaper in this order: (change, step).
EARLY, MIDDLE, LATE = (3, 2, 1), (7, 6, 5, 4), tuple(range(16, 7, -1))
SAVINGS = (
    *(("high", n) for n in LATE),
    *(("drop", n) for n in LATE),
    *(("xhigh", n) for n in MIDDLE),
    *(("high", n) for n in MIDDLE),
    *(("drop", n) for n in MIDDLE),
    *(("xhigh", n) for n in EARLY),
    *(("high", n) for n in EARLY),
)
