"""容器体检(辅助): 扫描 + 信任判定报告, 不输出图像。

    python3 -m ric.tools.info 文件.ric [--json]
"""
import argparse
import json
import sys

from ..recovery import STATUS_NAMES, recover


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ric.tools.info", description="RIC 扫描与信任报告")
    ap.add_argument("input")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    with open(args.input, "rb") as fh:
        res = recover(fh.read())
    bad = {code: [i for i, s in enumerate(res.status) if s == code]
           for code in res.counts if code != "ok"}
    report = {
        "size": [res.width, res.height],
        "tile": res.tile,
        "grid": [res.tiles_x, res.tiles_y],
        "counts": res.counts,
        "invalid_tiles": bad,
        "warnings": res.warnings,
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"图像 {res.width}x{res.height}, 块 {res.tiles_x}x{res.tiles_y} "
              f"(边长 {res.tile})")
        for code, n in sorted(res.counts.items()):
            print(f"  {STATUS_NAMES.get(code, code)}: {n}")
        for code, ids in bad.items():
            print(f"  {STATUS_NAMES.get(code, code)}块 id: {ids}")
        for w in res.warnings:
            print(f"  警告: {w}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
