"""恢复导出(辅助): 执行局部恢复并导出 PPM / 掩膜 / 报告。

    python3 -m ric.tools.recover 输入.ric 输出.ppm [--mask 掩膜.pgm] [--report 报告.json]
                                              [--no-placeholder]
图形界面的损伤重建入口见 ric.tools.view(README 有说明)。
"""
import argparse
import json
import sys

from ..imaging import apply_placeholder, write_ppm
from ..pipeline import STATUS_NAMES, recover
from ..quality import coverage


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ric.tools.recover", description="RIC 局部恢复导出")
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--mask", help="有效像素掩膜(PGM, 255=有效)")
    ap.add_argument("--report", help="JSON 报告路径")
    ap.add_argument("--no-placeholder", action="store_true",
                    help="无效区域不画占位棋盘格(填黑)")
    args = ap.parse_args(argv)

    with open(args.input, "rb") as fh:
        res = recover(fh.read())
    pix = res.pixels if args.no_placeholder else \
        apply_placeholder(res.width, res.height, res.pixels, res.valid)
    with open(args.output, "wb") as fh:
        fh.write(write_ppm(res.width, res.height, pix))

    cov = coverage(res.valid)
    if args.mask:
        with open(args.mask, "wb") as fh:
            fh.write(b"P5\n%d %d\n255\n" % (res.width, res.height))
            fh.write(bytes(255 if v else 0 for v in res.valid))
    report = {
        "coverage": cov,
        "counts": res.counts,
        "counts_named": {STATUS_NAMES.get(k, k): v for k, v in res.counts.items()},
        "invalid_tiles": {c: [i for i, s in enumerate(res.status) if s == c]
                          for c in res.counts if c != "ok"},
        "warnings": res.warnings,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    print(f"有效覆盖率 {cov:.1%}, 状态统计 "
          + ", ".join(f"{STATUS_NAMES.get(k, k)}={v}" for k, v in sorted(res.counts.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
