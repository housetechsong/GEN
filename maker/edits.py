"""Applies the edits of a reply to a module: SEARCH/REPLACE blocks or line ranges.

The formats and their matching rules come from a project under the MIT License, see NOTICE.md.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .module import find_module

_HEAD, _MIDDLE, _END = r"^<{5,9} ?", r"^={5,9}[ \t]*\n", r"^>{5,9} ?REPLACE[ \t]*$"
_SEARCH = re.compile(rf"{_HEAD}SEARCH[ \t]*\n(.*?){_MIDDLE}(.*?){_END}", re.DOTALL | re.MULTILINE)
_LINES = re.compile(rf"{_HEAD}LINES (\d+)(?: ?- ?(\d+))?[ \t]*\n(.*?){_MIDDLE}(.*?){_END}", re.DOTALL | re.MULTILINE)
_NUMBER = re.compile(r"^ *\d+\| ?")
_NEAR = 8  # how far a quoted line may be from its number


@dataclass(frozen=True)
class Edited:
    code: str | None  # None when nothing could be applied
    whole: bool = False  # the reply held a whole module instead of edits


def numbered(code: str) -> str:
    return "\n".join(f"{number}|{line}" for number, line in enumerate(code.split("\n"), 1))


def has_line_edits(reply: str) -> bool:
    return bool(_LINES.search(reply or ""))


def by_search(code: str, reply: str) -> Edited:
    """Applies the blocks one after another and leaves out those whose SEARCH text is missing or not unique."""
    found = _SEARCH.findall(reply or "")
    if not found:
        module = find_module(reply)
        return Edited(module, whole=module is not None)
    result = None
    for search, replacement in found:
        changed = _replace_once(code, search, replacement)
        if changed is not None:
            code = result = changed
    return Edited(result)


def by_lines(code: str, reply: str) -> Edited:
    """All line numbers refer to `code` as it was sent. A reply without line ranges is read as SEARCH/REPLACE blocks."""
    found = _LINES.findall(reply or "")
    if not found:
        return by_search(code, reply)
    lines = code.split("\n")
    spans: list[tuple[int, int, list[str]]] = []
    for first, last, quoted, replacement in found:
        span = _span(lines, first, last, quoted)
        if span and not any(span[0] <= stop and start <= span[1] for start, stop, _ in spans):
            spans.append((*span, _new_lines(replacement)))
    for start, stop, new in sorted(spans, key=lambda span: span[0], reverse=True):
        lines[start : stop + 1] = new
    return Edited("\n".join(lines) if spans else None)


def _replace_once(code: str, search: str, replacement: str) -> str | None:
    if not search.strip():
        return None
    times = code.count(search)
    if times:
        return code.replace(search, replacement, 1) if times == 1 else None
    # Try again without the spaces at the ends of the lines.
    lines = code.split("\n")
    bare = [line.rstrip() for line in lines]
    wanted = "\n".join(line.rstrip() for line in search.split("\n")).rstrip("\n").split("\n")
    hits = [at for at in range(len(lines) - len(wanted) + 1) if bare[at : at + len(wanted)] == wanted]
    if len(hits) != 1:
        return None
    new = replacement.rstrip("\n").split("\n") if replacement.strip() else []
    return "\n".join(lines[: hits[0]] + new + lines[hits[0] + len(wanted) :])


def _span(lines: list[str], first: str, last: str, quoted: str) -> tuple[int, int] | None:
    quotes = quoted.rstrip("\n").split("\n")
    start = stop = _locate(lines, int(first), quotes[0])
    if last and last != first:
        stop = _locate(lines, int(last), quotes[-1]) if len(quotes) > 1 else None
    return None if start is None or stop is None or stop < start else (start, stop)


def _locate(lines: list[str], number: int, quote: str) -> int | None:
    """The line with this number, or else the nearest line close by, that starts as quoted."""
    wanted, at = _NUMBER.sub("", quote).strip(), number - 1
    if not wanted:
        return at if 0 <= at < len(lines) and not lines[at].strip() else None
    for step in range(_NEAR + 1):
        hits = [n for n in {at - step, at + step} if 0 <= n < len(lines) and lines[n].strip().startswith(wanted)]
        if hits:
            return hits[0] if len(hits) == 1 else None
    return None


def _new_lines(replacement: str) -> list[str]:
    new = replacement[:-1].split("\n") if replacement.strip() else []
    if new and all(_NUMBER.match(line) for line in new if line.strip()):
        new = [_NUMBER.sub("", line, count=1) for line in new]  # the numbers were copied along
    return new
