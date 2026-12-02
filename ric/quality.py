"""质量统计: 只覆盖有效像素, 占位值不参与。"""
import math


def valid_count(valid) -> int:
    return sum(valid)


def coverage(valid) -> float:
    return sum(valid) / len(valid) if valid else 0.0


def psnr(ref, got, valid):
    """仅在 valid 标记的像素上计算 PSNR。

    返回 float('inf') 表示有效区域完全一致; 无有效像素时返回 None。
    """
    n = sum(valid)
    if n == 0:
        return None
    se = 0
    for i in range(len(valid)):
        if not valid[i]:
            continue
        o = i * 3
        dr = ref[o] - got[o]
        dg = ref[o + 1] - got[o + 1]
        db = ref[o + 2] - got[o + 2]
        se += dr * dr + dg * dg + db * db
    if se == 0:
        return float("inf")
    mse = se / (n * 3)
    return 10.0 * math.log10(255.0 * 255.0 / mse)
