"""Convert between fractions of the page as displayed and PDF user space.

Fields are stored as fractions (0..1, origin top-left) of the page as a viewer shows it, that
is after CropBox and /Rotate. The stored value is therefore independent of zoom and screen.
"""

from __future__ import annotations

Box = tuple[float, float, float, float]


def display_size(crop: Box, rotate: int) -> tuple[float, float]:
    w, h = crop[2] - crop[0], crop[3] - crop[1]
    return (h, w) if rotate % 180 else (w, h)


def to_user_rect(crop: Box, rotate: int, x: float, y: float, w: float, h: float) -> Box:
    dw, dh = display_size(crop, rotate)

    def point(px: float, py: float) -> tuple[float, float]:
        if rotate == 90:
            return crop[0] + py, crop[1] + px
        if rotate == 180:
            return crop[2] - px, crop[1] + py
        if rotate == 270:
            return crop[2] - py, crop[3] - px
        return crop[0] + px, crop[3] - py

    ax, ay = point(x * dw, y * dh)
    bx, by = point((x + w) * dw, (y + h) * dh)
    return min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)


def from_user_rect(crop: Box, rotate: int, rect: Box) -> tuple[float, float, float, float]:
    dw, dh = display_size(crop, rotate)

    def point(ux: float, uy: float) -> tuple[float, float]:
        if rotate == 90:
            return uy - crop[1], ux - crop[0]
        if rotate == 180:
            return crop[2] - ux, uy - crop[1]
        if rotate == 270:
            return crop[3] - uy, crop[2] - ux
        return ux - crop[0], crop[3] - uy

    ax, ay = point(rect[0], rect[1])
    bx, by = point(rect[2], rect[3])
    x0, x1, y0, y1 = min(ax, bx), max(ax, bx), min(ay, by), max(ay, by)
    return x0 / dw, y0 / dh, (x1 - x0) / dw, (y1 - y0) / dh


# Turns an upright appearance so it reads upright once the viewer applies /Rotate.
APPEARANCE_MATRIX: dict[int, tuple[int, int, int, int, int, int]] = {
    0: (1, 0, 0, 1, 0, 0),
    90: (0, 1, -1, 0, 0, 0),
    180: (-1, 0, 0, -1, 0, 0),
    270: (0, -1, 1, 0, 0, 0),
}
