#!/usr/bin/env python3
"""Generate SuperAgent's crescent app icons (PNG, ICO, ICNS) with stdlib only."""
from __future__ import annotations

import math
import os
import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "superagent" / "web"


def _clamp(value, low=0.0, high=1.0):
    return low if value < low else (high if value > high else value)


def _mix(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def _inside_rounded_rect(x, y, radius):
    inner = 0.5 - radius
    dx = abs(x - 0.5) - inner
    dy = abs(y - 0.5) - inner
    if dx <= 0 and dy <= 0:
        return True
    if dx > 0 and dy > 0:
        return dx * dx + dy * dy <= radius * radius
    return False


def _pixel(x, y):
    if not _inside_rounded_rect(x, y, 0.22):
        return None
    # Warm dark-red / solar background gradient.
    bg_t = _clamp((x * 0.55 + y * 0.45))
    color = _mix((0.235, 0.082, 0.067), (0.102, 0.047, 0.039), bg_t)
    # Crescent: outer disk minus an offset cutout circle.
    ox, oy, orad = 0.485, 0.515, 0.305
    cx, cy, crad = 0.59, 0.435, 0.265
    in_outer = (x - ox) ** 2 + (y - oy) ** 2 <= orad * orad
    in_cut = (x - cx) ** 2 + (y - cy) ** 2 <= crad * crad
    if in_outer and not in_cut:
        moon_t = _clamp((x * 0.6 + y * 0.4))
        color = _mix((1.0, 0.824, 0.604), (0.91, 0.439, 0.31), moon_t)
    # Small solar spark beside the crescent.
    if (x - 0.735) ** 2 + (y - 0.285) ** 2 <= 0.026 ** 2:
        color = (1.0, 0.89, 0.74)
    return color


def render(size, supersample=None):
    if supersample is None:
        supersample = 4 if size <= 64 else (3 if size <= 128 else 2)
    high = size * supersample
    inv = 1.0 / high
    rows = []
    for py in range(size):
        row = bytearray()
        for px in range(size):
            rsum = gsum = bsum = asum = 0.0
            count = 0
            for sy in range(supersample):
                y = (py * supersample + sy + 0.5) * inv
                for sx in range(supersample):
                    x = (px * supersample + sx + 0.5) * inv
                    color = _pixel(x, y)
                    count += 1
                    if color is not None:
                        rsum += color[0]
                        gsum += color[1]
                        bsum += color[2]
                        asum += 1.0
            if asum > 0:
                r = int(round(_clamp(rsum / asum) * 255))
                g = int(round(_clamp(gsum / asum) * 255))
                b = int(round(_clamp(bsum / asum) * 255))
                a = int(round((asum / count) * 255))
            else:
                r = g = b = a = 0
            row.extend((r, g, b, a))
        rows.append(bytes(row))
    return png_bytes(size, rows)


def _chunk(kind, payload):
    return (struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))


def png_bytes(size, rows):
    raw = b"".join(b"\x00" + row for row in rows)
    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", header)
            + _chunk(b"IDAT", zlib.compress(raw, 9))
            + _chunk(b"IEND", b""))


def ico_bytes(images):
    entries = []
    payload = b""
    offset = 6 + 16 * len(images)
    for size, data in images:
        w = 0 if size >= 256 else size
        entries.append(struct.pack("<BBBBHHII", w, w, 0, 0, 1, 32,
                                   len(data), offset + len(payload)))
        payload += data
    return struct.pack("<HHH", 0, 1, len(images)) + b"".join(entries) + payload


def icns_bytes(chunks):
    body = b"".join(kind + struct.pack(">I", len(data) + 8) + data
                    for kind, data in chunks)
    return b"icns" + struct.pack(">I", len(body) + 8) + body


def main():
    cache = {}

    def sized(size):
        if size not in cache:
            cache[size] = render(size)
        return cache[size]

    png = sized(512)
    (WEB / "icon.png").write_bytes(png)
    ico_sizes = [16, 24, 32, 48, 64, 128, 256]
    (WEB / "icon.ico").write_bytes(
        ico_bytes([(s, sized(s)) for s in ico_sizes]))
    (WEB / "icon.icns").write_bytes(icns_bytes([
        (b"ic07", sized(128)),
        (b"ic08", sized(256)),
        (b"ic09", sized(512)),
    ]))
    print("Wrote", WEB / "icon.png", WEB / "icon.ico", WEB / "icon.icns")


if __name__ == "__main__":
    main()
