"""编码工具(辅助): PPM -> RIC 容器。

    python3 -m ric.tools.encode 输入.ppm 输出.ric [--tile 32] [--restart 4] [--level 9]
"""
import argparse
import sys

from ..container import build_file
from ..imaging import read_ppm


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ric.tools.encode", description="把 P6 PPM 编码为 RIC 容器")
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--tile", type=int, default=32, help="块边长(像素)")
    ap.add_argument("--restart", type=int, default=4, help="每多少块插入一个重启块")
    ap.add_argument("--level", type=int, default=9, help="zlib 压缩级别 1-9")
    args = ap.parse_args(argv)

    with open(args.input, "rb") as fh:
        width, height, rgb = read_ppm(fh.read())
    data = build_file(rgb, width, height, args.tile, args.restart, args.level)
    with open(args.output, "wb") as fh:
        fh.write(data)
    tiles_x = (width + args.tile - 1) // args.tile
    tiles_y = (height + args.tile - 1) // args.tile
    raw = width * height * 3
    print(f"已编码 {width}x{height}, 块 {tiles_x}x{tiles_y}={tiles_x * tiles_y} "
          f"(重启间隔 {args.restart}), {raw} -> {len(data)} 字节 "
          f"({len(data) / raw:.1%})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
