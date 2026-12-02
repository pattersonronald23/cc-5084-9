"""生成演示产物: 真实压缩容器 + 各类损伤 + 局部恢复结果。

    python3 scripts/make_demo.py [输出目录]

产物:
    sample.ppm                 原始示例图
    intact.ric                 完整容器(真实压缩数据)
    damaged_*.ric              缺块 / 截断 / 索引损坏 / 重启块受损 变体
    recovered_*.ppm            各变体的局部恢复结果(无效区为占位棋盘格)
    report_*.json              各变体的恢复报告
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ric.container import build_file
from ric.corrupt import Injector
from ric.imaging import apply_placeholder, make_sample, write_ppm
from ric.quality import coverage, psnr
from ric.recovery import STATUS_NAMES, recover

W, H, TILE, RESTART = 480, 360, 32, 4


def run_variant(out, name, damaged, reference):
    res = recover(damaged)
    disp = apply_placeholder(res.width, res.height, res.pixels, res.valid)
    (out / f"recovered_{name}.ppm").write_bytes(
        write_ppm(res.width, res.height, disp))
    report = {
        "variant": name,
        "coverage": coverage(res.valid),
        "psnr_valid_only": psnr(reference, res.pixels, res.valid),
        "counts": res.counts,
        "counts_named": {STATUS_NAMES.get(k, k): v for k, v in res.counts.items()},
        "invalid_tiles": {c: [i for i, s in enumerate(res.status) if s == c]
                          for c in res.counts if c != "ok"},
        "warnings": res.warnings,
    }
    txt = json.dumps(report, ensure_ascii=False, indent=2, default=str)
    (out / f"report_{name}.json").write_text(txt + "\n", encoding="utf-8")
    counts = ", ".join(f"{STATUS_NAMES.get(k, k)}={v}"
                       for k, v in sorted(res.counts.items()))
    p = report["psnr_valid_only"]
    p = "inf" if p == float("inf") else (f"{p:.2f}" if p is not None else "n/a")
    print(f"  {name:<16} 覆盖率 {report['coverage']:.1%}  "
          f"PSNR(有效区) {p}  [{counts}]")


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "demo")
    out.mkdir(exist_ok=True)

    rgb = make_sample(W, H)
    (out / "sample.ppm").write_bytes(write_ppm(W, H, rgb))
    intact = build_file(rgb, W, H, TILE, RESTART)
    (out / "intact.ric").write_bytes(intact)
    raw = W * H * 3
    print(f"容器 {W}x{H}, 块 {TILE}px 重启间隔 {RESTART}: "
          f"{raw} -> {len(intact)} 字节 ({len(intact) / raw:.1%})")

    base = recover(intact)
    assert bytes(base.pixels) == bytes(rgb), "完整容器必须无损往返"
    reference = bytes(base.pixels)

    variants = {}
    inj = Injector(intact)
    inj.drop_block(47)                       # 缺块: 整块删除
    variants["missing_block"] = inj.bytes()

    inj = Injector(intact)
    inj.truncate_at(len(intact) * 3 // 4)    # 截断: 末尾 1/4 丢失
    variants["truncated"] = inj.bytes()

    inj = Injector(intact)
    inj.corrupt_index()                      # 索引损坏
    variants["index_corrupt"] = inj.bytes()

    inj = Injector(intact)
    inj.damage_restart(5)                    # 重启块受损
    variants["restart_damaged"] = inj.bytes()

    inj = Injector(intact)
    inj.trash_block(20)                      # 单块污染(依赖牵连演示)
    variants["block_trashed"] = inj.bytes()

    for name, data in variants.items():
        (out / f"damaged_{name}.ric").write_bytes(data)
        run_variant(out, name, data, reference)
    print(f"产物已写入 {out}/")


if __name__ == "__main__":
    main()
