"""WebP screenshot files under the data directory."""

from __future__ import annotations

import io
import logging
import os
import uuid
from datetime import datetime
from pathlib import Path

from PIL import Image

log = logging.getLogger(__name__)


class ScreenshotStore:
    def __init__(self, data_dir: Path) -> None:
        self.root = Path(data_dir) / "screenshots"
        self.root.mkdir(parents=True, exist_ok=True)

    def resolve(self, relative: str) -> Path:
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root.resolve()):
            raise ValueError("Screenshot path escapes the storage directory")
        return path

    def save(self, image: Image.Image, captured_at: float, quality: int) -> tuple[str, int]:
        """Write a new screenshot; return its relative path and size in bytes."""
        folder = datetime.fromtimestamp(captured_at).strftime("%Y/%m/%d")
        relative = f"{folder}/{uuid.uuid4().hex}.webp"
        return relative, self.overwrite(relative, image, quality)

    def overwrite(self, relative: str, image: Image.Image, quality: int) -> int:
        target = self.resolve(relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        data = encode_webp(image, quality)
        # Write then rename so a crash never leaves a half-written screenshot.
        temp = target.with_suffix(".tmp")
        temp.write_bytes(data)
        os.replace(temp, target)
        return len(data)

    def load(self, relative: str) -> Image.Image:
        with Image.open(self.resolve(relative)) as image:
            return image.convert("RGB")

    def delete(self, relative: str) -> bool:
        try:
            self.resolve(relative).unlink(missing_ok=True)
            return True
        except OSError:
            # Left for the orphan sweep on the next start.
            log.warning("Could not delete a screenshot file", exc_info=True)
            return False

    def all_files(self) -> list[str]:
        return [
            path.relative_to(self.root).as_posix()
            for path in self.root.rglob("*")
            if path.is_file()
        ]

    def remove_orphans(self, known: set[str]) -> int:
        """Delete files with no database row (left over from an interrupted run)."""
        removed = sum(self.delete(name) for name in self.all_files() if name not in known)
        self.prune_empty_folders()
        return removed

    def prune_empty_folders(self) -> None:
        folders = sorted(
            (p for p in self.root.rglob("*") if p.is_dir()),
            key=lambda p: len(p.parts),
            reverse=True,
        )
        for folder in folders:
            try:
                folder.rmdir()  # only succeeds when empty
            except OSError:
                continue


def encode_webp(image: Image.Image, quality: int) -> bytes:
    buffer = io.BytesIO()
    if quality >= 100:
        image.save(buffer, "WEBP", lossless=True, method=4)
    else:
        image.save(buffer, "WEBP", quality=quality, method=4)
    return buffer.getvalue()
