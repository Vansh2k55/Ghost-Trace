"""Grab only the area of one window with MSS."""

from __future__ import annotations

import mss
from PIL import Image, ImageDraw

from core.window_detector import Rect, intersect


class ScreenGrabber:
    """Not thread-safe: create and use it on a single thread."""

    def __init__(self) -> None:
        self._sct = mss.mss()

    def grab(self, rect: Rect) -> tuple[Image.Image, Rect] | None:
        """Capture ``rect`` clipped to the visible desktop, or None if off screen."""
        desktop = self._sct.monitors[0]
        bounds = (
            desktop["left"],
            desktop["top"],
            desktop["left"] + desktop["width"],
            desktop["top"] + desktop["height"],
        )
        area = intersect(rect, bounds)
        if area is None:
            return None
        shot = self._sct.grab(
            {
                "left": area[0],
                "top": area[1],
                "width": area[2] - area[0],
                "height": area[3] - area[1],
            }
        )
        image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        return image, area

    def close(self) -> None:
        self._sct.close()


def mask_areas(image: Image.Image, origin: Rect, areas: list[Rect]) -> float:
    """Black out screen areas in ``image``; return the fraction of pixels covered."""
    if not areas:
        return 0.0
    covered = Image.new("L", image.size, 0)
    cover_draw = ImageDraw.Draw(covered)
    draw = ImageDraw.Draw(image)
    for area in areas:
        overlap = intersect(area, origin)
        if overlap is None:
            continue
        box = (
            overlap[0] - origin[0],
            overlap[1] - origin[1],
            overlap[2] - origin[0] - 1,
            overlap[3] - origin[1] - 1,
        )
        draw.rectangle(box, fill=(0, 0, 0))
        cover_draw.rectangle(box, fill=255)
    set_pixels = covered.histogram()[-1]
    return set_pixels / (image.width * image.height)
