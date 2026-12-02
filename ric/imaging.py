"""PPM(P6) 读写、无效区域占位渲染、示例图像生成。

占位方式(说明过的): 无效区域以 8x8 品红/深灰棋盘格填充, 仅供显示;
占位值不参与质量统计(见 quality.py, 统计只覆盖 valid 标记的像素)。
"""
import math
import random

PLACEHOLDER_A = (198, 0, 198)   # 品红
PLACEHOLDER_B = (48, 48, 48)    # 深灰
PLACEHOLDER_CELL = 8


def write_ppm(width: int, height: int, rgb) -> bytes:
    return b"P6\n%d %d\n255\n" % (width, height) + bytes(rgb)


def read_ppm(data: bytes):
    """解析二进制 P6 PPM, 返回 (width, height, rgb bytearray)。"""
    if not data.startswith(b"P6"):
        raise ValueError("仅支持 P6 二进制 PPM")
    tokens, i = [], 2
    while len(tokens) < 3:
        while i < len(data) and data[i:i + 1].isspace():
            i += 1
        if data[i:i + 1] == b"#":
            while i < len(data) and data[i] != 0x0A:
                i += 1
            continue
        j = i
        while j < len(data) and not data[j:j + 1].isspace():
            j += 1
        tokens.append(int(data[i:j]))
        i = j
    i += 1  # 单个空白分隔符
    width, height, maxval = tokens
    if maxval != 255:
        raise ValueError("仅支持 maxval=255")
    need = width * height * 3
    if len(data) - i < need:
        raise ValueError("PPM 像素数据不足")
    return width, height, bytearray(data[i:i + need])


def apply_placeholder(width: int, height: int, pixels, valid) -> bytearray:
    """返回显示用副本: 无效像素绘制为棋盘格, 有效像素保持真实解码值。"""
    out = bytearray(pixels)
    a = bytes(PLACEHOLDER_A)
    b = bytes(PLACEHOLDER_B)
    for y in range(height):
        row = y * width
        band = (y // PLACEHOLDER_CELL) & 1
        for x in range(width):
            if valid[row + x]:
                continue
            off = (row + x) * 3
            out[off:off + 3] = a if ((x // PLACEHOLDER_CELL) & 1) == band else b
    return out


def make_sample(width: int, height: int) -> bytearray:
    """生成确定性的类照片测试图: 平滑渐变 + 圆形 + 正弦条纹,
    中部一条纹理带含噪声(压缩行为更接近真实图像)。"""
    rnd = random.Random(7)
    img = bytearray(width * height * 3)
    circles = [(width // 4, height // 3, height // 5),
               (width * 3 // 4, height // 2, height // 4),
               (width // 2, height * 4 // 5, height // 6)]
    noise_top, noise_bot = height // 3, height // 3 + max(1, height // 6)
    for y in range(height):
        for x in range(width):
            r = 30 + (x * 180) // max(1, width - 1)
            g = 30 + (y * 180) // max(1, height - 1)
            b = 120 + int(60 * math.sin((x + y) / 23.0))
            for cx, cy, rad in circles:
                d2 = (x - cx) ** 2 + (y - cy) ** 2
                if d2 < rad * rad:
                    k = 1.0 - (d2 ** 0.5) / rad
                    r = min(255, int(r + 90 * k))
                    g = min(255, int(g + 30 * k))
                    b = max(0, int(b - 50 * k))
            n = rnd.randint(-2, 2) if noise_top <= y < noise_bot else 0
            off = (y * width + x) * 3
            img[off] = max(0, min(255, r + n))
            img[off + 1] = max(0, min(255, g + n))
            img[off + 2] = max(0, min(255, b + n))
    return img
