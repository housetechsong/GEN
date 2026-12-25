"""Prepares pictures for the models: crops, close-ups and pairs of photo and render."""

from __future__ import annotations

import base64
import io
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageFilter

SMOOTH, FINE = Image.Resampling.BILINEAR, Image.Resampling.LANCZOS
CLOSEUP_SIDE = 1024
VIEW_SIDES = (512, 768)  # smallest and largest close-up of a render
DETAIL_SIDE = 640
Box = tuple[int, int, int, int]


def load(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data)).convert("RGB")


def png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def jpeg(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "JPEG", quality=90, subsampling=0)
    return buffer.getvalue()


def part(data: bytes, kind: str | None = None) -> dict[str, Any]:
    """The picture as part of a request."""
    kind = kind or ("jpeg" if data.startswith(b"\xff\xd8") else "png")
    address = f"data:image/{kind};base64," + base64.b64encode(data).decode("ascii")
    return {"type": "input_image", "image_url": address, "detail": "high"}


def quarters(sheet: Image.Image) -> list[Image.Image]:
    """The four views of a two by two sheet."""
    w, h = sheet.width // 2, sheet.height // 2
    return [sheet.crop((x, y, x + w, y + h)) for x, y in ((0, 0), (w, 0), (0, h), (w, h))]


def _extent(mask: NDArray[np.bool_]) -> Box | None:
    ys, xs = np.flatnonzero(mask.any(axis=1)), np.flatnonzero(mask.any(axis=0))
    return (int(xs[0]), int(ys[0]), int(xs[-1]) + 1, int(ys[-1]) + 1) if ys.size else None


def close_views(sheet: bytes, painted: bytes | None = None) -> list[bytes]:
    """The four views of a sheet on white, cropped to the object at one common scale. With `painted`, the crops are
    taken from that second sheet, which shows the same views on another background."""
    white = load(sheet)
    pixels = np.asarray(white)
    width, height = white.width // 2, white.height // 2
    corners = [(0, 0), (width, 0), (0, height), (width, height)]
    boxes = [_extent((pixels[y : y + height, x : x + width] < 250).any(axis=2)) for x, y in corners]
    largest = max((max(b[2] - b[0], b[3] - b[1]) for b in boxes if b), default=min(width, height))
    side = min(width, height, int(largest * 1.16) + 2)
    output = min(VIEW_SIDES[1], max(VIEW_SIDES[0], side))
    source = load(painted) if painted is not None else white
    views = []
    for (x, y), box in zip(corners, boxes, strict=True):
        middle_x = (2 * x + box[0] + box[2]) // 2 if box else x + width // 2
        middle_y = (2 * y + box[1] + box[3]) // 2 if box else y + height // 2
        left = min(max(middle_x - side // 2, x), x + width - side)
        top = min(max(middle_y - side // 2, y), y + height - side)
        view = source.crop((left, top, left + side, top + side))
        views.append(jpeg(view if side == output else view.resize((output, output), FINE)))
    return views


def beside(photo: Image.Image, view: bytes) -> bytes:
    """The photo on the left and the render on the right, equally large."""
    right = load(view)
    size = right.height
    pair = Image.new("RGB", (2 * size + 6, size), (255, 255, 255))
    pair.paste(photo.resize((size, size), FINE), (0, 0))
    pair.paste(right.resize((size, size)), (size + 6, 0))
    return jpeg(pair)


def _window_sums(values: NDArray[Any], size: int) -> NDArray[Any]:
    """The sum of the values in every square of this size."""
    sums = np.pad(values.cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)))
    return np.asarray(sums[size:, size:] - sums[:-size, size:] - sums[size:, :-size] + sums[:-size, :-size])


def detail_pairs(photo: Image.Image, view: bytes, count: int = 3) -> list[bytes]:
    """The parts of the photo with the most surface detail, each beside the same place of a render. `photo` is the
    square crop of the object, and the render is cropped the same way."""
    render = load(view)
    box = _extent((np.asarray(render) < 250).any(axis=2))
    mask = _object_area(photo, 0.95)
    if box is None or mask is None:
        return []
    side = min(render.width, int(max(box[2] - box[0], box[3] - box[1]) * 1.16) + 2)
    left = min(max((box[0] + box[2] - side) // 2, 0), render.width - side)
    top = min(max((box[1] + box[3] - side) // 2, 0), render.height - side)
    render = render.crop((left, top, left + side, top + side))
    # Changes of brightness inside the object, without its outline
    inner = np.asarray(Image.fromarray(mask).convert("L").filter(ImageFilter.MinFilter(9))) > 0
    light = np.asarray(photo.convert("L").resize((512, 512), FINE), dtype=np.float32)
    down, across = np.gradient(light)
    strength = np.hypot(down, across).reshape(256, 2, 256, 2).mean(axis=(1, 3)) * inner
    size = 92  # of 256
    covered = _window_sums(mask.astype(np.float64), size) / size**2
    score = _window_sums(np.minimum(strength, 24), size) * covered
    pairs = []
    for _ in range(count):
        y, x = divmod(int(np.argmax(score)), score.shape[1])
        if score[y, x] <= 0:
            break
        tiles = []
        for source in (photo, render):
            k = source.width / 256
            crop = source.crop((int(x * k), int(y * k), int((x + size) * k), int((y + size) * k)))
            tiles.append(crop.resize((DETAIL_SIDE, DETAIL_SIDE), FINE))
        pair = Image.new("RGB", (2 * DETAIL_SIDE + 6, DETAIL_SIDE), (255, 255, 255))
        pair.paste(tiles[0], (0, 0))
        pair.paste(tiles[1], (DETAIL_SIDE + 6, 0))
        pairs.append(jpeg(pair))
        near = size * 3 // 4
        score[max(0, y - near) : y + near, max(0, x - near) : x + near] = 0
    return pairs


def background(photo: bytes) -> str | None:
    """The photo's background as six hex digits, or None when it is nearly white."""
    pixels = np.asarray(load(photo), dtype=np.uint8)
    edges = (pixels[:16], pixels[-16:], pixels[:, :16], pixels[:, -16:])
    usual = np.median(np.concatenate([edge.reshape(-1, 3) for edge in edges]), axis=0).astype(int)
    return None if usual.min() >= 245 else "".join(f"{int(value):02x}" for value in usual)


def _object_area(photo: Image.Image, most: float) -> NDArray[np.bool_] | None:
    """Where a 256 pixel copy of the photo differs from its border. None when the area is not believable."""
    small = np.asarray(photo.resize((256, 256), SMOOTH), dtype=np.float32)
    border = np.concatenate([small[0], small[-1], small[:, 0], small[:, -1]])
    mask = np.sqrt(((small - np.median(border, axis=0)) ** 2).sum(axis=2)) > 30.0
    return mask if 0.002 < mask.mean() < most else None


def closeup(data: bytes) -> bytes | None:
    """The object enlarged, or None when it already fills the photo."""
    photo = load(data)
    mask = _object_area(photo, 0.9)
    box = _extent(mask) if mask is not None else None
    if box is None:
        return None
    pad = 0.08 * max(box[2] - 1 - box[0], box[3] - 1 - box[1])
    left, right = max(0.0, box[0] - pad) / 256, min(256.0, box[2] + pad) / 256
    top, bottom = max(0.0, box[1] - pad) / 256, min(256.0, box[3] + pad) / 256
    if (right - left) * (bottom - top) > 0.6:
        return None
    w, h = photo.size
    crop = photo.crop((int(left * w), int(top * h), int(right * w), int(bottom * h)))
    scale = CLOSEUP_SIDE / max(crop.size)
    return jpeg(crop.resize((max(1, round(crop.width * scale)), max(1, round(crop.height * scale))), FINE))


def object_square(data: bytes) -> Image.Image:
    """The object in a square crop, to put beside a render."""
    photo = load(data)
    mask = _object_area(photo, 0.95)
    box = _extent(mask) if mask is not None else None
    if box is None:
        return photo
    side = min(256.0, max(box[2] - 1 - box[0], box[3] - 1 - box[1]) * 1.16 + 2)
    left = min(max(0.0, (box[0] + box[2]) / 2 - side / 2), 256.0 - side)
    top = min(max(0.0, (box[1] + box[3]) / 2 - side / 2), 256.0 - side)
    k = photo.width / 256
    return photo.crop((int(left * k), int(top * k), int((left + side) * k), int((top + side) * k)))
