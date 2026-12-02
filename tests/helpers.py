"""测试共享装置: 标准小容器 96x64, 块 16, 重启间隔 3 → 6x4=24 块。

行 0 依赖链: 0(A) 1(D←0) 2(D←1) | 3(A) 4(D←3) 5(D←4), 其余行同理。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ric.container import build_file  # noqa: E402
from ric.imaging import make_sample  # noqa: E402

W, H, TILE, RESTART = 96, 64, 16, 3
TILES_X, TILES_Y = 6, 4
TILE_COUNT = TILES_X * TILES_Y


def fixture():
    rgb = make_sample(W, H)
    data = build_file(rgb, W, H, TILE, RESTART)
    return rgb, data
