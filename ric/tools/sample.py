"""示例图像生成(辅助)。

    python3 -m ric.tools.sample 输出.ppm [--width 480] [--height 360]
"""
import argparse
import sys

from ..imaging import make_sample, write_ppm


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ric.tools.sample", description="生成测试用 PPM 图像")
    ap.add_argument("output")
    ap.add_argument("--width", type=int, default=480)
    ap.add_argument("--height", type=int, default=360)
    args = ap.parse_args(argv)
    with open(args.output, "wb") as fh:
        fh.write(write_ppm(args.width, args.height, make_sample(args.width, args.height)))
    print(f"已生成 {args.width}x{args.height} 示例图像: {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
