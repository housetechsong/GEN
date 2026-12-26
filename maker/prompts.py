"""The texts in prompts/ and the answer formats. Every text file ends with one line break that is not part of the text."""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Any

from . import settings

HERE = Path(__file__).parent
Schema = dict[str, Any]


@cache
def text(name: str) -> str:
    return (HERE / "prompts" / f"{name}.md").read_text(encoding="utf-8").removesuffix("\n")


def builder(reply: str = "module", *, slanted: bool = False, face_on: bool = False, visible_text: str = "") -> str:
    """The standing instructions for every request that writes code. `reply` is module, edits or lines."""
    return (
        text("builder")
        .replace("<<REPLY>>", text(f"builder_reply_{reply}"))
        .replace("<<SMOOTH>>", text("builder_smooth") + "\n" if settings.SMOOTH_BODIES else "")
        .replace("<<SLANT>>", text("builder_slant") if slanted else "")
        .replace("<<LOW OBJECT>>", text("builder_face_on" if face_on else "builder_low_object"))
        + visible_text
    )


def rewrite(reply: str, focus: str, source: str) -> str:
    """The request to improve a module. `reply` is full, edits or lines."""
    return text("rewrite").format(reply=text(f"rewrite_reply_{reply}"), focus=focus, source=source)


def repair_vertices(count: int, limit: int, goal: int, source: str) -> str:
    cut = (100 * (count - goal) + count - 1) // count
    return text("repair_vertices").format(count=count, limit=limit, goal=goal, cut=cut, source=source)


def repair_speed(loops: list[tuple[str | None, int]], source: str) -> str:
    lines = [f"- the loop in {name or 'the main function'}: about {pixels:,} pixel passes" for name, pixels in loops]
    return text("repair_speed").format(
        loops="\n".join(lines) if lines else "- (see the texture functions)", source=source
    )


STRING: Schema = {"type": "string"}


def record(**fields: Schema) -> Schema:
    return {"type": "object", "additionalProperties": False, "required": list(fields), "properties": fields}


def answer(name: str, **fields: Schema) -> Schema:
    return {"format": {"type": "json_schema", "name": name, "strict": True, "schema": record(**fields)}}


VISIBLE_TEXT = answer(
    "visible_text",
    texts={"type": "array", "items": record(text=STRING, where=STRING, colour=STRING, style=STRING, size=STRING)},
)
CHECKLIST = answer(
    "checklist", items={"type": "array", "items": record(what=STRING, count=STRING, where=STRING, look=STRING)}
)
PENALTIES = answer("penalties", penalty_1={"type": "integer"}, penalty_2={"type": "integer"}, issues=STRING)
FACE_ON = answer("face_on", answer={"type": "string", "enum": ["yes", "no"]})
STANDS = answer("camera", camera_down={"type": "number"}, stands={"type": "boolean"}, tops={"type": "number"})


def lean_choice(letters: str, views: tuple[str, ...]) -> Schema:
    marks = record(**{view: {"type": "number"} for view in views})
    return answer(
        "lean_choice",
        photo_camera=STRING,
        penalties=record(**dict.fromkeys(letters, marks)),
        best={"type": "string", "enum": list(letters)},
        sure={"type": "boolean"},
    )
