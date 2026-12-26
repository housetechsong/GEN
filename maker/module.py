"""Finds a module in a reply and makes the complete file that is rendered and delivered."""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import settings as s
from .checks.powers import fix_unary_pow

HERE = Path(__file__).parent / "js"


def _script(name: str) -> str:
    return (HERE / name).read_text(encoding="utf-8").removesuffix("\n")


_LAST_LINES = "  return F;\n}"
LIBRARY = _script("library.js") + "\n\n"  # ready made parts and materials, put before every module
if s.SMOOTH_BODIES:
    LIBRARY = LIBRARY.replace(_LAST_LINES, "\n" + _script("fuse.js") + "\n" + _LAST_LINES)
TILT = _script("tilt.js")  # leans low objects toward the viewer


def _wrapper(name: str) -> str:
    heal, call = (_script("heal.js") + "\n", "  __heal404(THREE, root);\n") if s.HEAL_POINTS else ("", "")
    text = _script(name).replace("/*TILT*/\n", TILT)
    return text.replace("/*HEAL*/\n", heal).replace("/*HEAL CALL*/\n", call)


WRAPPER = _wrapper("wrapper.js")  # centres and scales the object
WRAPPER_FINAL = _wrapper("wrapper_final.js")  # also measures the leaned object exactly

EXPORT = re.compile(r"export\s+default\s+function\s*(?:[A-Za-z_$][\w$]*\s*)?\(")
_FENCED = re.compile(r"```(?:javascript|js|mjs)?[^\n]*\n([\s\S]*?)```")
_LINE_NUMBER = re.compile(r"\bline (\d+)(?![\d.])|\((\d+)(?=:\d+\))")
_LIBRARY_LINES = LIBRARY.count("\n")

_OPERAND = r"(?:\d+(?:\.\d+)?|[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*|\[[^\[\]\n]*\])*(?:\([^()\n]*\))?|\([^()\n]*\))"
_NEGATIVE_POWER = re.compile(rf"-\s*({_OPERAND})\s*\*\*\s*(-?\s*{_OPERAND})")
_WORD_AT_END = re.compile(r"[A-Za-z_$][\w$]*$")
_WORDS_BEFORE_VALUE = ("return", "typeof", "case", "yield", "void", "in", "of", "else", "do")

_ARGUMENT = r"([^,()]+(?:\([^()]*\))?[^,()]*)"
_SCALE_CALL = re.compile(rf"\.scale(?:\.set)?\(\s*{_ARGUMENT}\s*,\s*{_ARGUMENT}\s*,\s*{_ARGUMENT}\s*\)")
_SCALE_AXIS = re.compile(r"\.scale\.[xyz]\s*\*?=")


def find_module(reply: str) -> str | None:
    """The last code block with a module, or the whole reply when it is one."""
    reply = reply.strip()
    blocks = [block for block in _FENCED.findall(reply) if EXPORT.search(block)]
    if blocks:
        reply = blocks[-1].strip()
    return reply if EXPORT.search(reply) else None


def complete(code: str, wrapper: str = WRAPPER) -> str:
    """The module with the library in front and the wrapper as its new entry point."""
    code = _legal_powers(code)
    entry = EXPORT.search(code)
    if entry is None:
        return LIBRARY + code
    return LIBRARY + code[: entry.start()] + "function __asset404(" + code[entry.end() :] + "\n" + wrapper


def _legal_powers(code: str) -> str:
    """JavaScript rejects -x ** 2, so write -(x ** 2)."""
    parts, done = [], 0
    for found in _NEGATIVE_POWER.finditer(code):
        before = code[: found.start()].rstrip()
        word = _WORD_AT_END.search(before)
        subtracts = before and (before[-1].isalnum() or before[-1] in "_$)]}\"'`")
        if subtracts and not (word and word.group() in _WORDS_BEFORE_VALUE):
            continue
        parts += [code[done : found.start()], f"-({found[1]} ** {found[2]})"]
        done = found.end()
    code = "".join(parts) + code[done:]
    try:
        return fix_unary_pow(code)
    except Exception:
        return code


def uneven_scales(code: str) -> int:
    """How many scale calls use different values for the axes."""
    calls = sum(len({part.strip() for part in found.groups()}) > 1 for found in _SCALE_CALL.finditer(code or ""))
    return calls + len(_SCALE_AXIS.findall(code or ""))


def own_line_numbers(errors: str) -> str:
    """The errors with line numbers of the module itself, without the library in front."""

    def shift(found: re.Match[str]) -> str:
        line = int(found[1] or found[2]) - _LIBRARY_LINES
        if line <= 0:
            return found[0]
        return f"line {line}" if found[1] else f"({line}"

    return _LINE_NUMBER.sub(shift, errors)


def too_many_vertices(errors: str) -> int:
    """The number of vertices when that is the only thing wrong, otherwise 0."""
    try:
        found = json.loads(errors)
        rules = {str(failure["rule"]) for failure in found["failures"]}
        count = (found.get("metrics") or {}).get("vertices")
        if not isinstance(count, int):
            count = int(str(found["failures"][0]["detail"]).split(">")[0].strip())
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        return 0
    return count if rules == {"VERTEX_LIMIT_EXCEEDED"} and count > s.VERTEX_LIMIT else 0
