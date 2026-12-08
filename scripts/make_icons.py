#!/usr/bin/env python3
"""Generate fnPanel package icons with Python standard library only.

Produces a rounded-square brand mark with the fnOS-style triangle glyph.
Used by `python scripts/make_icons.py` before `fnpack build`.
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _chunk(tag: bytes, data: bytes) -> bytes:
    """Build one PNG chunk: length + type + data + CRC32."""
    return struct.pack(">I", len(data)) + tag + data + struct.pack(
        ">I", zlib.crc32(tag + data) & 0xFFFFFFFF
    )


def _rounded_rect(x: float, y: float, lo: float, hi: float, radius: float) -> bool:
    """Return True when (x, y) is inside a rounded square [lo, hi]."""
    if x < lo or x > hi or y < lo or y > hi:
        return False
    cx = min(max(x, lo + radius), hi - radius)
    cy = min(max(y, lo + radius), hi - radius)
    return (x - cx) ** 2 + (y - cy) ** 2 <= radius ** 2


def _in_triangle(
    px: float, py: float,
    a: tuple[float, float], b: tuple[float, float], c: tuple[float, float],
) -> bool:
    """Point-in-triangle test using the cross-product sign method."""
    def cross(p: tuple[float, float], q: tuple[float, float]) -> float:
        return (q[0] - p[0]) * (py - p[1]) - (q[1] - p[1]) * (px - p[0])

    d1, d2, d3 = cross(a, b), cross(b, c), cross(c, a)
    return not (d1 < 0 or d2 < 0 or d3 < 0) or not (d1 > 0 or d2 > 0 or d3 > 0)


def _mix(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(c1, c2))


def render(size: int) -> bytes:
    """Render one RGBA PNG of the requested square size."""
    scale = 4  # supersampling for smooth edges
    n = size * scale
    margin = n * 0.055
    radius = n * 0.22
    lo, hi = margin, n - margin

    # Brand triangle: outer shape + inner cut-out forms an "A" glyph.
    outer = (
        (n * 0.50, n * 0.235),
        (n * 0.245, n * 0.735),
        (n * 0.755, n * 0.735),
    )
    inner = (
        (n * 0.50, n * 0.475),
        (n * 0.395, n * 0.735),
        (n * 0.605, n * 0.735),
    )
    top = (91, 165, 247)
    bottom = (43, 84, 186)

    rows: list[bytearray] = []
    for y in range(size):
        row = bytearray()
        for x in range(size):
            acc = [0, 0, 0, 0]
            for sy in range(scale):
                py = y * scale + sy + 0.5
                for sx in range(scale):
                    px = x * scale + sx + 0.5
                    if not _rounded_rect(px, py, lo, hi, radius):
                        continue
                    t = min(1.0, max(0.0, (py - lo) / (hi - lo)))
                    r, g, b = _mix(top, bottom, t)
                    a = 255
                    if _in_triangle(px, py, *outer) and not _in_triangle(px, py, *inner):
                        r, g, b = (255, 255, 255)
                    acc[0] += r
                    acc[1] += g
                    acc[2] += b
                    acc[3] += a
            count = scale * scale
            row.extend(
                (
                    acc[0] // count,
                    acc[1] // count,
                    acc[2] // count,
                    acc[3] // count,
                )
            )
        rows.append(b"\x00" + bytes(row))  # PNG filter type 0 per scanline

    raw = b"".join(rows)
    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(raw, 9))
        + _chunk(b"IEND", b"")
    )


def main() -> None:
    targets = [
        (ROOT / "ICON.PNG", 64),
        (ROOT / "ICON_256.PNG", 256),
        (ROOT / "app" / "ui" / "images" / "icon_64.png", 64),
        (ROOT / "app" / "ui" / "images" / "icon_256.png", 256),
    ]
    for path, size in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = render(size)
        path.write_bytes(data)
        print(f"wrote {path.relative_to(ROOT)} ({size}x{size}, {len(data)} bytes)")


if __name__ == "__main__":
    main()
