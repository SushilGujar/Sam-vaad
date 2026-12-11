from __future__ import annotations

import os
import struct
import zlib
from pathlib import Path


def write_png(path: Path, size: int) -> None:
    """Create a crisp RGBA PNG icon with a rounded-blue shield badge and white diamond."""
    rows = []
    radius = size / 4.0
    cx = (size - 1) / 2.0
    cy = (size - 1) / 2.0
    half = size / 2.0

    for y in range(size):
        row = bytearray([0])  # filter type 0
        for x in range(size):
            dx = max(abs(x - cx) - (half - radius), 0.0)
            dy = max(abs(y - cy) - (half - radius), 0.0)
            inside_rounded = (dx * dx + dy * dy) <= (radius * radius)
            if not inside_rounded:
                row.extend((0, 0, 0, 0))
                continue

            # White inner diamond glyph
            manh = abs(x - cx) + abs(y - cy)
            if manh <= size * 0.28 and manh >= size * 0.14:
                row.extend((255, 255, 255, 255))
            elif manh < size * 0.09:
                row.extend((96, 165, 250, 255))
            else:
                row.extend((29, 78, 216, 255))
        rows.append(bytes(row))

    raw_data = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw_data, 9))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def main() -> None:
    out_dir = Path(__file__).resolve().parents[1] / "extension" / "icons"
    os.makedirs(out_dir, exist_ok=True)
    for size in (16, 48, 128):
        write_png(out_dir / f"icon-{size}.png", size)


if __name__ == "__main__":
    main()
