"""Measures whether another lean brings the four front views closer to the photo, without asking a model."""

from __future__ import annotations

import io
import math

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from .outline import FRAME, SIDE, Mask, Photo, Pixels, edges, framed, render_mask

Numbers = NDArray[np.float64]
SMOOTH = Image.Resampling.BILINEAR
SHEET = (1024, 1024)
CORNERS = ((0, 0), (512, 0), (0, 512), (512, 512))
SHAPE, COLOUR, BOTH = range(3)  # columns of a comparison
LEFT, RIGHT, BELOW, ABOVE = range(4)  # rows of a comparison


def confirms_small_lean(photo: bytes, upright: bytes, leaned: bytes) -> bool:
    if not _usual_size(photo):
        return False
    gain = _gain(photo, upright, leaned)
    if gain is None:
        return False
    vertical = gain[BELOW] + gain[ABOVE]
    total = gain[LEFT][BOTH] + gain[RIGHT][BOTH] + 2 * vertical[BOTH]
    return bool(gain[BELOW][BOTH] > 0 and min(vertical) > 0 and total > 0)


def opposes_more_lean(photo: bytes, less: bytes, more: bytes) -> bool:
    if not _usual_size(photo):
        return False
    gain = _gain(photo, less, more)
    if gain is None:
        return False
    total = gain[LEFT] + gain[RIGHT] + 2 * (gain[BELOW] + gain[ABOVE])
    return bool((gain[:BELOW] < 0).all() and (total < 0).all() and (gain[BELOW:, BOTH] < 0).any())


def grows_past_photo(photo: bytes, less: bytes, more: bytes) -> bool:
    """Whether leaning further makes the object taller than it is in the photo, at two resolutions."""
    for size in (192, 256):
        heights = _heights(photo, less, more, size)
        if heights is None or not heights[0] < heights[1] < heights[2]:
            return False
    return True


def same_picture(a: bytes, b: bytes) -> bool:
    if a == b:
        return True
    with Image.open(io.BytesIO(a)) as first, Image.open(io.BytesIO(b)) as second:
        return first.convert("RGBA").tobytes() == second.convert("RGBA").tobytes()


def _usual_size(photo: bytes) -> bool:
    with Image.open(io.BytesIO(photo)) as opened:
        return max(opened.size) <= 4096 and min(opened.size) >= 64


def _gain(photo: bytes, before: bytes, after: bytes) -> Numbers | None:
    """How much each of the four views gains in shape, in colour and in both."""
    taken = Photo(photo)
    mask = taken.sure_mask()
    target = _aligned(mask, taken.pixels) if mask is not None else None
    if target is None:
        return None
    first, second = _likeness(target, before), _likeness(target, after)
    return None if first is None or second is None else second - first


def _likeness(target: tuple[Mask, Pixels], sheet: bytes) -> Numbers | None:
    scores = []
    with Image.open(io.BytesIO(sheet)) as opened:
        views = opened.convert("RGB")
    if views.size != SHEET:
        return None
    for x, y in CORNERS:
        view = views.crop((x, y, x + 512, y + 512)).resize((SIDE, SIDE), SMOOTH)
        pixels = np.asarray(view, dtype=np.float32)
        found = _aligned(render_mask(pixels), pixels)
        if found is None:
            return None
        union, common = found[0] | target[0], found[0] & target[0]
        if not union.sum() or not common.any():
            return None
        shape = int(common.sum()) / int(union.sum())
        colour = 1 - np.mean(np.abs(found[1][common] - target[1][common])) / 2
        scores.append([shape, colour, shape * colour])
    return np.array(scores)


def _aligned(mask: Mask, pixels: Pixels) -> tuple[Mask, Pixels] | None:
    """The object's outline and its colours relative to its usual colour, enlarged to fill the frame."""
    if not mask.any():
        return None
    top, bottom, left, right = edges(mask)
    h, w = bottom - top, right - left
    if min(h, w) < 8:
        return None
    scale = FRAME / max(h, w)
    width, height = max(1, round(scale * w)), max(1, round(scale * h))
    colours = _lab(pixels)
    away = colours - np.median(colours[mask], axis=0)
    spread = np.maximum(10, np.percentile(np.abs(away[mask]), 90, axis=0))
    relative = np.clip(away / spread, -1, 1)
    relative[~mask] = 0
    patch = np.uint8(np.rint(127.5 * (1 + relative[top:bottom, left:right])))
    resized = np.asarray(Image.fromarray(patch).resize((width, height), SMOOTH))
    frame = np.zeros((FRAME, FRAME, 3), np.float32)
    y, x = (FRAME - height) // 2, (FRAME - width) // 2
    frame[y : y + height, x : x + width] = (resized.astype(np.float32) - 127.5) / 127.5
    return framed(mask), frame


def _lab(pixels: Pixels) -> Pixels:
    """CIE Lab colours."""
    part = pixels / 255.0
    linear = np.where(part > 0.04045, ((part + 0.055) / 1.055) ** 2.4, part / 12.92)
    to_xyz = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = linear @ to_xyz.T / np.array([0.9505, 1.0, 1.089])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def _heights(photo: bytes, less: bytes, more: bytes, size: int) -> tuple[float, float, float] | None:
    """How tall the object looks for its width: in the photo and in the two sheets."""
    with Image.open(io.BytesIO(photo)) as opened:
        if opened.width != opened.height or min(opened.size) < 64 or max(opened.size) > 4096:
            return None
        target = _height_for_width(opened.convert("RGB"), size)
    if target is None:
        return None
    usual = []
    for sheet in (less, more):
        with Image.open(io.BytesIO(sheet)) as opened:
            if opened.size != SHEET:
                return None
            views = opened.convert("RGB")
        found = [_height_for_width(views.crop((x, y, x + 512, y + 512)), size) for x, y in CORNERS]
        known = [value for value in found if value is not None]
        if len(known) < len(found):
            return None
        usual.append(float(np.median(np.array(known))))
    return target, usual[0], usual[1]


def _height_for_width(picture: Image.Image, size: int) -> float | None:
    """The logarithm of height divided by width, measured from edges. None when the background is too busy."""
    pixels = np.asarray(picture.resize((size, size), SMOOTH), dtype=np.float32)
    across = np.abs(pixels[:, 2:] - pixels[:, :-2]).max(axis=2)[1:-1]
    down = np.abs(pixels[2:] - pixels[:-2]).max(axis=2)[:, 1:-1]
    strength = np.hypot(across, down)
    margin = max(2, size // 32)
    sides = (strength[:margin], strength[-margin:], strength[:, :margin], strength[:, -margin:])
    border = np.concatenate([side.ravel() for side in sides])
    floor = max(8.0, float(np.percentile(border, 95)))
    if floor >= 24:
        return None
    # Clip the contrast, so that a few sharp edges do not outweigh many faint ones.
    weight = np.clip(strength - floor, 0, 24)
    if weight.sum() < size * 12 or np.clip(border - floor, 0, 24).sum() > weight.sum() / 32:
        return None
    width, height = _span(weight.sum(axis=0)), _span(weight.sum(axis=1))
    return None if min(width, height) < 8 else math.log(height / width)


def _span(weight: NDArray[np.float32]) -> int:
    """The length that holds the middle 95 percent of the weight."""
    total = np.cumsum(weight)
    if total[-1] <= 0:
        return 0
    first, last = np.searchsorted(total, total[-1] * np.array([0.025, 0.975]))
    return int(last - first + 1)
