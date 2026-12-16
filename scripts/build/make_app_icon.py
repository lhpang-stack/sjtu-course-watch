"""Render the app's simple course-card mark with no imaging dependencies."""
from pathlib import Path
import struct
import subprocess
import zlib


def rounded(x, y, left, top, right, bottom, radius):
    dx = max(left + radius - x, 0, x - (right - radius))
    dy = max(top + radius - y, 0, y - (bottom - radius))
    return left <= x <= right and top <= y <= bottom and dx * dx + dy * dy <= radius * radius


def pixel(x, y):
    if not rounded(x, y, 32, 32, 992, 992, 205):
        return (0, 0, 0, 0)
    light = int((2048 - x - y) / 36)
    color = (7 + light // 3, 26 + light, 61 + 2 * light, 255)
    if y < 512 and not rounded(x, y, 41, 43, 983, 983, 198):
        color = (95, 148, 213, 255)
    if rounded(x, y, 197, 224, 827, 839, 76):
        color = (6, 26, 60, 255)
    if rounded(x, y, 197, 195, 827, 814, 76):
        color = (158, 186, 224, 255)
    if rounded(x, y, 197, 192, 827, 793, 76):
        shade = int((y - 192) / 19)
        color = (255 - shade, 255 - shade // 2, 255, 255)
    if rounded(x, y, 260, 269, 301, 719, 20):
        color = (76, 137, 214, 255)
    for top, right in ((333, 699), (473, 593), (613, 538)):
        if rounded(x, y, 363, top, right, top + 54, 25):
            color = (19, 54, 104, 255)
    distance = (x - 734) ** 2 + (y - 687) ** 2
    if distance <= 171 ** 2:
        color = (245, 250, 255, 255)
    if distance <= 147 ** 2:
        glow = int((840 - y) / 4)
        color = (20, 70 + glow, 156 + glow, 255)
        if rounded(x, y, 715, 581, 753, 705, 19) or rounded(x, y, 715, 668, 828, 706, 19):
            color = (255, 255, 255, 255)
    return color


def png(size):
    samples = 4 if size < 256 else 1
    raw = bytearray()
    for iy in range(size):
        raw.append(0)
        for ix in range(size):
            values = [pixel((ix + (sx + .5) / samples) * 1024 / size,
                            (iy + (sy + .5) / samples) * 1024 / size)
                      for sy in range(samples) for sx in range(samples)]
            raw.extend(round(sum(value[c] for value in values) / len(values)) for c in range(4))
    def chunk(name, value):
        return struct.pack('!I', len(value)) + name + value + struct.pack('!I', zlib.crc32(name + value))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!2I5B', size, size, 8, 6, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b'')


def generate(output):
    output = Path(output)
    folder = output.with_suffix('.iconset')
    folder.mkdir(parents=True, exist_ok=True)
    cache = {}
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            resolution = size * scale
            if resolution not in cache:
                cache[resolution] = png(resolution)
            suffix = '@2x' if scale == 2 else ''
            (folder / f'icon_{size}x{size}{suffix}.png').write_bytes(cache[resolution])
    subprocess.run(['/usr/bin/iconutil', '-c', 'icns', str(folder), '-o', str(output)], check=True)


def generate_windows(output):
    """ICO with a PNG frame, supported by Windows Vista and later."""
    image = png(256)
    header = struct.pack('<HHH', 0, 1, 1)
    entry = struct.pack('<BBBBHHII', 0, 0, 0, 0, 1, 32, len(image), 22)
    Path(output).write_bytes(header + entry + image)
