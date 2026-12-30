"""앱 아이콘(app.ico) 만들기 – 외부 라이브러리 없이 직접 그린다."""

import struct
import zlib


def png(size, pixels):
    raw = b"".join(b"\x00" + bytes(pixels[y * size * 4:(y + 1) * size * 4]) for y in range(size))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def shade(u, v):
    """0..1 좌표의 색 (r, g, b, a)."""
    def rrect(x0, y0, x1, y1, r):
        cx = min(max(u, x0 + r), x1 - r)
        cy = min(max(v, y0 + r), y1 - r)
        return (u - cx) ** 2 + (v - cy) ** 2 <= r * r and x0 <= u <= x1 and y0 <= v <= y1
    if not rrect(0.04, 0.04, 0.96, 0.96, 0.2):
        return (0, 0, 0, 0)
    t = v
    bg = (int(56 - 20 * t), int(110 - 30 * t), int(235 - 25 * t), 255)  # 파란 그라데이션
    # 흰 문서 (오른쪽 위 접힌 모서리)
    x0, y0, x1, y1, fold = 0.25, 0.16, 0.75, 0.84, 0.15
    if x0 <= u <= x1 and y0 <= v <= y1 and not (u > x1 - fold and v < y0 + fold and (u - (x1 - fold)) > (v - y0)):
        if u > x1 - fold and v < y0 + fold:
            return (200, 214, 245, 255)  # 접힌 면
        # 글줄
        for i, ly in enumerate((0.40, 0.50, 0.60, 0.70)):
            w = 0.38 if i < 3 else 0.24
            if abs(v - ly) < 0.022 and 0.32 <= u <= 0.32 + w:
                return (43, 95, 217, 255)
        if abs(v - 0.28) < 0.03 and 0.32 <= u <= 0.52:
            return (43, 95, 217, 255)
        return (255, 255, 255, 255)
    return bg


def render(size, ss=4):
    px = []
    for y in range(size):
        for x in range(size):
            acc = [0, 0, 0, 0]
            for sy in range(ss):
                for sx in range(ss):
                    c = shade((x + (sx + .5) / ss) / size, (y + (sy + .5) / ss) / size)
                    a = c[3]
                    acc[0] += c[0] * a
                    acc[1] += c[1] * a
                    acc[2] += c[2] * a
                    acc[3] += a
            n = ss * ss
            a = acc[3] / n
            px += [int(acc[i] / acc[3]) if acc[3] else 0 for i in range(3)] + [int(a)]
    return png(size, px)


def main(path="app.ico"):
    sizes = [16, 24, 32, 48, 64, 128, 256]
    imgs = [render(s, 4 if s <= 64 else 2) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries, data = b"", b""
    for s, im in zip(sizes, imgs):
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(im), offset + len(data))
        data += im
    with open(path, "wb") as f:
        f.write(header + entries + data)
    with open("app-icon.png", "wb") as f:
        f.write(imgs[-1])


if __name__ == "__main__":
    main()
