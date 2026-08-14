# -*- coding: utf-8 -*-
"""分析 LPC tile 素材：按 32px 网格输出每格覆盖度/平均色，辅助确认 tile 索引。

用法：
  python scripts/analyze_lpc.py <png 路径> [tile_size=32]
输出每格（col,row）：不透明度均值、不透明像素平均 RGB、该格是否实心。
"""
import struct
import sys
import zlib


def decode_png(path: str) -> tuple[int, int, bytearray]:
    """解码 8-bit RGBA 非隔行 PNG → (width, height, rgba bytes)。"""
    with open(path, "rb") as f:
        data = f.read()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    pos = 8
    width = height = 0
    idat = bytearray()
    color_type = bit_depth = 0
    while pos < len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        if ctype == b"IHDR":
            width, height, bit_depth, color_type = struct.unpack(">IIBB", chunk[:10])
        elif ctype == b"IDAT":
            idat += chunk
        elif ctype == b"IEND":
            break
        pos += 12 + length
    assert color_type == 6 and bit_depth == 8, (
        f"需要 8-bit RGBA PNG，得到 color_type={color_type} bit_depth={bit_depth}")
    raw = zlib.decompress(bytes(idat))
    bpp = 4
    stride = width * bpp
    out = bytearray(width * height * bpp)
    prev = bytearray(stride)
    p = 0
    for y in range(height):
        filt = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        if filt == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif filt == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif filt == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif filt == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pa = abs(b - c)
                pb = abs(a - c)
                pc = abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 0xFF
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return width, height, out


def analyze(path: str, tile: int = 32) -> None:
    w, h, buf = decode_png(path)
    cols, rows = w // tile, h // tile
    print(f"{path}: {w}x{h} → {cols}x{rows} tiles")
    print("(col,row): coverage%  meanRGB  #hex  solid?")
    for r in range(rows):
        line = []
        for c in range(cols):
            n = 0
            sr = sg = sb = 0
            for ty in range(tile):
                for tx in range(tile):
                    i = ((r * tile + ty) * w + (c * tile + tx)) * 4
                    if buf[i + 3] > 24:
                        n += 1
                        sr += buf[i]
                        sg += buf[i + 1]
                        sb += buf[i + 2]
            if n == 0:
                line.append(f"({c},{r}): empty")
                continue
            cov = n * 100 // (tile * tile)
            mr, mg, mb = sr // n, sg // n, sb // n
            solid = "solid" if cov >= 98 else ("dense" if cov >= 80 else "sparse")
            line.append(f"({c},{r}):{cov}% ({mr},{mg},{mb}) #{mr:02x}{mg:02x}{mb:02x} {solid}")
        print("  " + " | ".join(line))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    analyze(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 32)
