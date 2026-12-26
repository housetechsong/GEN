"""Chooses how far an object leans toward the viewer: 0, 15, 22 or 30 degrees, a tall one 0, TALL_LEAN or MIDDLE_LEANS.

The wrapper leans low objects by itself. `best_by_outline` corrects that with the photo's outline. `choose` is the last step
for a photo: it renders the possible leans and lets a model and measurements decide between them.
"""

from __future__ import annotations

import hashlib
import io
import json
import random
import re
import zlib
from decimal import Decimal
from typing import Any

import numpy as np
from PIL import Image

from . import budget, evidence, outline, prompts
from . import settings as s
from .calls import Call, Desk
from .pictures import part, png, quarters
from .renderer import Renderer

LEANS = (15, 22, 30)
VIEWS = ("side_1", "side_2", "below", "above")
LETTERS = "ABCD"
PHOTO_TITLE = "\nPhoto:"
OUTLINE_MARGIN = 0.02  # how much better an outline must match before the lean changes

_LEAN_15 = "root.rotation.x = 15 * Math.PI / 180;"
_BAKE = "__bake404(THREE, root);"
_MEASURE = "const __low = new THREE.Box3().setFromObject(root, true).getSize(new THREE.Vector3());"
_WIDEST = r"Math\.max\(__low\.x, __low\.z\)"
_HEIGHT = rf"__low\.y (?:<|<=|>=) [0-9]+(?:\.[0-9]+)? \* {_WIDEST}"
_DEPTH = rf"Math\.min\(__low\.x, __low\.z\) >= 0\.25 \* {_WIDEST}"
_LEAN_LINE = re.compile(
    rf"(?:else )?if \({_HEIGHT}(?: && {_HEIGHT})?(?: && {_DEPTH})?\) root\.rotation\.x = [0-9]+(?:\.[0-9]+)? \* Math\.PI / 180;"
)
_FLAT_LINE = (
    "if (root.rotation.x > 0 && __low.y < 0.2 * Math.max(__low.x, __low.z)) "
    "root.rotation.x = Math.max(root.rotation.x, 30 * Math.PI / 180);"
)


def kept_credits() -> float:
    """What the last question about the lean costs at least."""
    chars = len(prompts.text("lean_system")) + len(prompts.text("lean") + PHOTO_TITLE) + len(LEANS) * len("Sheet A:")
    return budget.estimate(s.SOL, chars, 1 + len(LEANS), s.OUTPUT_LEAN_LEAST)


def best_by_outline(photo: bytes, source: str, renderer: Renderer) -> str:
    """The source with the lean whose outline from the front is closest to the photo's outline."""
    if source.count(_LEAN_15) != 1:
        return source
    target = outline.Photo(photo).sure_mask()
    if target is None:
        return source
    match: dict[int, float] = {}
    usual = None
    for lean in LEANS:
        leaned = source.replace(_LEAN_15, f"root.rotation.x = {lean} * Math.PI / 180;")
        mask = outline.render_mask(outline.small(renderer.render(leaned, s.STRAIGHT)))
        if mask.sum() <= 20 or (usual is not None and np.array_equal(mask, usual)):
            return source
        usual = mask if usual is None else usual
        match[lean] = outline.overlap(target, mask)
    best = max(LEANS, key=lambda lean: (match[lean], -lean))
    if best == LEANS[0] or match[best] - match[LEANS[0]] < OUTLINE_MARGIN:
        return source
    return source.replace(_LEAN_15, f"root.rotation.x = {best} * Math.PI / 180;")


def at(source: str, lean: int) -> str | None:
    """The source with a fixed lean instead of the wrapper's own rule. None when that rule is not where it should be."""
    start, end = source.rfind(_MEASURE), source.rfind(_BAKE)
    if start < 0 or end <= start:
        return None
    start += len(_MEASURE)
    lines = source[start:end].split("\n")
    rules, indent = [line.strip() for line in lines[1:-1]], lines[-1]
    if not rules or lines[0].strip() or indent.strip():
        return None
    if rules[-1] == _FLAT_LINE:
        rules.pop()
    if not rules or not rules[0].startswith("if ") or not all(map(_LEAN_LINE.fullmatch, rules)):
        return None
    line = f"root.rotation.x = {lean} * Math.PI / 180;\n{indent}" if lean else ""
    return f"{source[:start]}\n{indent}{line}{source[end:]}"


def choose(photo: bytes, source: str, renderer: Renderer, desk: Desk) -> str:
    """The source with the best lean. It stays as it is when that is not clear or does not fit the budget."""
    upright = at(source, 0)
    if upright is None or renderer.short_of(0) or not desk.budget.allows([], keep_calls=1, hard=s.LEAN_LAST_CREDITS):
        return source
    options = _options(renderer.render(upright, s.FAR_PAIR))
    if not options:
        return source
    tall = options == (0, s.TALL_LEAN)
    looks_down = (
        _camera_down(photo, desk, 0.0 if tall else desk.kept_for_lean, standing_only=tall)
        if tall or s.HIGH_CAMERA
        else None
    )
    if s.HIGH_CAMERA and looks_down is not None and looks_down >= s.HIGH_CAMERA and not renderer.short_of(1):
        leaned = at(source, s.HIGH_LEAN)
        if leaned:
            _checked(renderer.render(leaned, s.FRONT), s.FRONT.img_size)
            return leaned
    if options == (0, 15):
        return _small_or_none(photo, source, upright, renderer)
    if tall and looks_down is None:
        return source
    if tall and s.MIDDLE_CAMERA and looks_down is not None and looks_down >= s.MIDDLE_CAMERA:
        options = s.MIDDLE_LEANS
    return _by_question(photo, source, options, renderer, desk)


def _camera_down(photo: bytes, desk: Desk, keep: float, standing_only: bool) -> float | None:
    """By how many degrees the photo looks down on the object. None when that is not known, or with `standing_only` when
    the object does not stand on its own base (worn, held, floating). `keep` = credits for the question after this one.
    """
    text, system = prompts.text("stands"), prompts.text("stands_system")
    content = [{"type": "input_text", "text": text}, part(photo, "png")]
    call = Call(s.ID_STANDS, s.SOL, "high", system, content, s.OUTPUT_LEAN, prompts.STANDS, hard=s.LEAN_LAST_CREDITS)
    if not _shorten_to_fit(call, desk, keep):
        return None
    reply = desk.send_one(call)
    try:
        answer = json.loads(reply.output_text) if reply is not None else {}
        return float(answer["camera_down"]) if answer["stands"] is True or not standing_only else None
    except (ValueError, TypeError, KeyError):
        return None


def _small_or_none(photo: bytes, source: str, upright: str, renderer: Renderer) -> str:
    """For objects that are a little too tall for the wrapper's rule."""
    leaned = at(source, 15)
    if not leaned or renderer.short_of(3):
        return source
    with renderer.keeping(1):
        before = _checked(renderer.render(upright, s.FRONT_HALF), s.FRONT_HALF.img_size)
        now = _checked(renderer.render(source, s.FRONT_HALF), s.FRONT_HALF.img_size)
        if not evidence.same_picture(before, now):
            return source
        after = _checked(renderer.render(leaned, s.FRONT_HALF), s.FRONT_HALF.img_size)
        if not evidence.confirms_small_lean(photo, before, after):
            return source
    _checked(renderer.render(leaned, s.FRONT), s.FRONT.img_size)
    return leaned


def _by_question(photo: bytes, source: str, options: tuple[int, ...], renderer: Renderer, desk: Desk) -> str:
    if not desk.budget.allows([desk.kept_for_lean], hard=s.LEAN_LAST_CREDITS):
        return source
    leans = list(options)
    random.Random(hashlib.sha256(source.encode()).hexdigest()).shuffle(leans)
    leaned = {lean: at(source, lean) or "" for lean in leans}
    if not all(leaned.values()) or renderer.short_of(len(leans)):
        return source
    with renderer.keeping(1):
        half = s.FRONT_HALF
        sheets = {lean: _checked(renderer.render(leaned[lean], half), half.img_size) for lean in leans}
    call = Call(
        s.ID_LEAN, s.SOL, "high", prompts.text("lean_system"), _question(photo, list(sheets.values())), s.OUTPUT_LEAN,
        answer=prompts.lean_choice(LETTERS[: len(leans)], VIEWS), hard=s.LEAN_LAST_CREDITS,
    )  # fmt: skip
    if not _shorten_to_fit(call, desk):
        return source
    reply = desk.send_one(call)
    if reply is None or reply.status != "completed":
        return source
    plain, weighted = _read_answer(reply.output_text, leans)
    best = plain if options == s.MIDDLE_LEANS else weighted
    if best == 22 and not renderer.short_of(1) and evidence.grows_past_photo(photo, sheets[15], sheets[22]):
        with renderer.keeping(1):
            now = _checked(renderer.render(source, half), half.img_size)
        if [lean for lean in leans if evidence.same_picture(now, sheets[lean])] == [15]:
            return source
    if plain == 15 and best == 22 and evidence.opposes_more_lean(photo, sheets[15], sheets[22]):
        best = 15
    _checked(renderer.render(leaned[best], s.FRONT), s.FRONT.img_size)
    return leaned[best]


def _options(pair: bytes) -> tuple[int, ...]:
    """The leans worth trying, from the object's height and width seen from the front and the side."""
    _check_png(pair)
    with Image.open(io.BytesIO(pair)) as opened:
        if opened.size != (512, 256):
            return ()
        pixels = np.asarray(_on_white(opened))
    sizes = []
    for view in (pixels[:, :256], pixels[:, 256:]):
        mask = (view < 245).any(-1)
        if not np.any(np.ptp(view, axis=(0, 1))) or not mask.any():
            return ()
        sizes.append(outline.box(mask))
    height = max(h for h, _ in sizes)
    wide, narrow = max(w for _, w in sizes), min(w for _, w in sizes)
    if narrow < 0.25 * wide:
        return ()
    if 0.5 <= height / wide < 0.65:
        return (0, 15)
    if height / wide >= 0.65 and s.TALL_LEAN:
        return (0, s.TALL_LEAN)
    return LEANS if 0.2 <= height / wide < 0.5 else ()


def _question(photo: bytes, sheets: list[bytes]) -> list[dict[str, Any]]:
    picture = Image.open(io.BytesIO(photo))
    picture.thumbnail((768, 768))
    content = [{"type": "input_text", "text": prompts.text("lean") + PHOTO_TITLE}, part(png(picture.convert("RGB")))]
    for letter, sheet in zip(LETTERS, sheets, strict=False):
        with Image.open(io.BytesIO(sheet)) as opened:
            content += [{"type": "input_text", "text": f"Sheet {letter}:"}, part(png(_on_white(opened)))]
    return content


def _shorten_to_fit(call: Call, desk: Desk, keep: float = 0.0) -> bool:
    """Lowers the output cap to the highest one that fits the credits and leaves `keep`."""

    def fits(cap: int) -> bool:
        return desk.budget.allows([call.estimate(cap)], keep_credits=keep, hard=s.LEAN_LAST_CREDITS)

    low, high = s.OUTPUT_LEAN_LEAST, call.cap
    if fits(high):
        return True
    if not fits(low):
        return False
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (middle, high) if fits(middle) else (low, middle)
    call.cap = low
    return True


def _read_answer(reply: str, leans: list[int]) -> tuple[int, int]:
    """The best lean by the plain sum of the penalties, and by a sum that counts the views from below and above twice.
    The second one is only used when it is really better."""

    def once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        if len(dict(pairs)) != len(pairs):
            raise ValueError("a field appears twice")
        return dict(pairs)

    data = json.loads(reply, parse_float=Decimal, object_pairs_hook=once)
    letters = LETTERS[: len(leans)]
    if (
        not isinstance(data, dict)
        or set(data) != {"photo_camera", "penalties", "best", "sure"}
        or not isinstance(data["photo_camera"], str)
        or type(data["sure"]) is not bool
        or data["best"] not in tuple(letters)
        or not isinstance(data["penalties"], dict)
        or set(data["penalties"]) != set(letters)
    ):
        raise ValueError("not the answer that was asked for")
    plain: dict[int, Any] = {}
    weighted: dict[int, Any] = {}
    for letter, lean in zip(letters, leans, strict=True):
        marks = data["penalties"][letter]
        if not isinstance(marks, dict) or set(marks) != set(VIEWS):
            raise ValueError("a view is missing")
        values = [marks[view] for view in VIEWS]
        left, right, below, above = values
        if any(type(value) not in (int, Decimal) or not 0 <= value <= 10 for value in values):
            raise ValueError("not a penalty")
        plain[lean] = sum(values)
        weighted[lean] = left + right + 2 * (below + above)
    first = min(plain, key=lambda lean: (plain[lean], lean))
    second = min(weighted, key=lambda lean: (weighted[lean], plain[lean], lean))
    return first, second if weighted[second] < weighted[first] else first


def _checked(data: bytes, size: int) -> bytes:
    """The sheet itself, after making sure that it is complete and shows four real views."""
    _check_png(data)
    with Image.open(io.BytesIO(data)) as opened:
        if opened.size != (2 * size, 2 * size):
            raise ValueError("wrong sheet size")
        views = quarters(_on_white(opened))
    if any(all(low == high for low, high in _ranges(view)) for view in views):
        raise ValueError("empty view")
    if len({view.tobytes() for view in views}) == 1:
        raise ValueError("all views are the same")
    return data


def _ranges(image: Image.Image) -> list[tuple[int, int]]:
    """The lowest and highest value of every colour channel."""
    found: Any = image.getextrema()
    return list(found)


def _on_white(image: Image.Image) -> Image.Image:
    if "A" in image.getbands() or "transparency" in image.info:
        clear = image.convert("RGBA")
        if _ranges(clear)[3][0] < 255:
            white = Image.new("RGB", image.size, "white")
            white.paste(clear, mask=clear.getchannel("A"))
            return white
    return image.convert("RGB")


def _check_png(data: bytes) -> None:
    """Raises ValueError for a PNG that is damaged or cut off. Pillow would show a part of it without an error."""
    if not isinstance(data, bytes | bytearray):
        raise ValueError("not a picture")
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return
    at = 8
    while at + 12 <= len(data):
        end = at + 8 + int.from_bytes(data[at : at + 4], "big")
        if end + 4 > len(data):
            break
        if zlib.crc32(data[at + 4 : end]) != int.from_bytes(data[end : end + 4], "big"):
            raise ValueError("damaged picture")
        if data[at + 4 : at + 8] == b"IEND":
            if end != at + 8 or end + 4 != len(data):
                raise ValueError("damaged end of a picture")
            return
        at = end + 4
    raise ValueError("incomplete picture")
