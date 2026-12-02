#!/usr/bin/env python3
"""固定损伤集合的前后差分套件(重构护栏)。

三个比较维度, 每个用例都记录:
  1. 有效像素: valid 掩膜哈希 + 仅有效位置的像素字节哈希 + 与参考图逐点核对;
  2. 拒绝位置: 每块状态序列与按状态分组的块 id;
  3. 资源上限: 触发上限/环/深度的用例的状态与计数。
另外记录逐块装配区域哈希, 保证正常文件的逐块解码结果不变。

用法:
  python3 scripts/parity_suite.py snapshot materials/parity/before_snapshot.json
  python3 scripts/parity_suite.py verify materials/parity/before_snapshot.json \
      --after materials/parity/after_snapshot.json \
      --report materials/parity/parity_report.md

套件只依赖标准库与仓库内 ric 包, 不需要图像窗口/tkinter。
"""
import argparse
import hashlib
import json
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from helpers import H as SMALL_H  # noqa: E402
from helpers import TILE as SMALL_TILE  # noqa: E402
from helpers import TILE_COUNT as SMALL_TILE_COUNT  # noqa: E402
from helpers import TILES_X as SMALL_TX  # noqa: E402
from helpers import W as SMALL_W  # noqa: E402
from helpers import fixture as small_fixture  # noqa: E402

from ric import format as fmt  # noqa: E402
from ric.container import build_file, scan  # noqa: E402
from ric.corrupt import Injector  # noqa: E402
from ric.imaging import make_sample, read_ppm  # noqa: E402
from ric.limits import Limits  # noqa: E402
from ric.recovery import recover  # noqa: E402

DEMO = ROOT / "demo"


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def valid_pixels_hash(pixels, valid) -> str:
    h = hashlib.sha256()
    for i, v in enumerate(valid):
        if v:
            o = i * 3
            h.update(bytes(pixels[o:o + 3]))
    return h.hexdigest()


def mask_hash(valid) -> str:
    return hashlib.sha256(bytes(valid)).hexdigest()


def tile_region_hashes(res, reference=None) -> dict:
    """每个块在最终图像中的实际放置区域(边缘块按裁剪尺寸)哈希。"""
    out = {}
    for bid in range(res.tiles_x * res.tiles_y):
        tx, ty = bid % res.tiles_x, bid // res.tiles_x
        tw = min(res.tile, res.width - tx * res.tile)
        th = min(res.tile, res.height - ty * res.tile)
        h = hashlib.sha256()
        hr = hashlib.sha256() if reference is not None else None
        for r in range(th):
            dst = ((ty * res.tile + r) * res.width + tx * res.tile) * 3
            h.update(bytes(res.pixels[dst:dst + tw * 3]))
            if hr is not None:
                src = ((ty * res.tile + r) * res.width + tx * res.tile) * 3
                hr.update(bytes(reference[src:src + tw * 3]))
        entry = {"placed": h.hexdigest()}
        if hr is not None:
            entry["reference"] = hr.hexdigest()
            entry["match"] = entry["placed"] == entry["reference"]
        out[str(bid)] = entry
    return out


def snapshot_case(name, data, limits=None, reference=None, note=""):
    res = recover(data, limits if limits is not None else Limits())
    rejections = {}
    for bid, code in enumerate(res.status):
        if code != "ok":
            rejections.setdefault(code, []).append(bid)
    ref_pointwise = None
    if reference is not None:
        total = int(sum(res.valid))
        mismatches = 0
        for i, v in enumerate(res.valid):
            if v:
                o = i * 3
                if bytes(res.pixels[o:o + 3]) != bytes(reference[o:o + 3]):
                    mismatches += 1
        ref_pointwise = {"valid_pixels": total, "mismatches": mismatches,
                         "all_match": mismatches == 0 and total > 0}
    return {
        "name": name,
        "note": note,
        "limits": limits_to_dict(limits),
        "width": res.width,
        "height": res.height,
        "tile": res.tile,
        "tiles_x": res.tiles_x,
        "tiles_y": res.tiles_y,
        "status": list(res.status),
        "counts": dict(sorted(res.counts.items())),
        "coverage": sum(res.valid) / len(res.valid),
        "valid_mask_sha256": mask_hash(res.valid),
        "pixels_sha256": sha256_bytes(bytes(res.pixels)),
        "valid_pixels_sha256": valid_pixels_hash(res.pixels, res.valid),
        "reference_valid_pixels_sha256": (
            valid_pixels_hash(reference, res.valid) if reference is not None else None),
        "reference_pointwise": ref_pointwise,
        "rejections": {k: v for k, v in sorted(rejections.items())},
        "warnings": list(res.warnings),
        "tile_regions": tile_region_hashes(res, reference),
    }


def limits_to_dict(limits):
    if limits is None:
        return None
    return {k: getattr(limits, k) for k in
            ("max_blocks", "max_payload", "max_block_output",
             "max_total_output", "max_resync_attempts", "max_dep_depth")}


# ---- 手工构造的资源/图用例(与 tests/test_limits.py 同一构造方式) ----

TB = SMALL_TILE * SMALL_TILE * 3


def build_manual(blocks, w=48, h=16, tile=16):
    tiles_x = (w + tile - 1) // tile
    tiles_y = (h + tile - 1) // tile
    blob = bytearray(b"\0" * fmt.HEADER_LEN)
    entries = []
    for bid, btype, codec, tx, ty, dep, payload in blocks:
        blk = fmt.pack_block(bid, btype, codec, tx, ty, dep, payload)
        entries.append((bid, btype, len(blob), len(blk)))
        blob += blk
    idx_off = len(blob)
    idx = fmt.pack_block(fmt.INDEX_BLOCK_ID, fmt.TYPE_INDEX, fmt.CODEC_STORE,
                         0, 0, fmt.DEP_NONE, fmt.pack_index(entries))
    blob += idx
    blob[0:fmt.HEADER_LEN] = fmt.pack_header(w, h, tile, tiles_x, tiles_y,
                                             3, idx_off, len(idx))
    return bytes(blob)


def fixed_cases():
    """返回 [(name, data, limits, reference, note)] 的固定损伤集合。"""
    rgb, data = small_fixture()
    cases = []

    def add(name, damaged, limits=None, reference=rgb, note=""):
        cases.append((name, damaged, limits, reference, note))

    add("small_pristine", data, note="正常文件: 24 块逐块解码必须保持")
    edge_rgb = make_sample(100, 60)
    add("small_edge_100x60", build_file(edge_rgb, 100, 60, 16, 3),
        reference=edge_rgb, note="非整块网格边缘补齐往返")

    inj = Injector(data)
    inj.trash_block(1)
    add("trash_block_1", inj.bytes(), note="单块污染 + 依赖牵连 2")

    inj = Injector(data)
    inj.duplicate_block(0, mutate=True)
    add("dup_conflict_block_0", inj.bytes(), note="身份冲突隔离传递")

    inj = Injector(data)
    inj.duplicate_block(0, mutate=False)
    add("dup_identical_block_0", inj.bytes(), note="相同副本去重")

    inj = Injector(data)
    inj.drop_block(4)
    add("drop_block_4", inj.bytes(), note="整块删除 + 重同步 + 过期索引")

    inj = Injector(data)
    inj.truncate_at_block(SMALL_TX * 2)
    add("truncate_at_row2", inj.bytes(), note="从第 3 行首块截断")

    rep0 = scan(data)
    b12 = next(b for b in rep0.ok_blocks() if b.hdr.block_id == 12)
    inj = Injector(data)
    inj.truncate_at(b12.hdr.hdr_off + 7)
    add("truncate_mid_block_12", inj.bytes(), note="截断落在块头中间")

    inj = Injector(data)
    inj.corrupt_index()
    add("index_corrupt", inj.bytes(), note="索引损坏回退扫描")

    inj = Injector(data)
    inj.damage_restart(1)
    add("restart_damaged_k1", inj.bytes(), note="第二个锚块(id=3)受损隔离链")

    b1 = next(b for b in rep0.ok_blocks() if b.hdr.block_id == 1)
    off, n = b1.hdr.hdr_off, b1.hdr.total_len
    junk = (b"BLK1" + b"\x11" * 26 + b"BLK1" + b"\x22" * 40) * 8
    junk = junk[:n].ljust(n, b"\x33")
    add("fake_magic_resync_block1",
        bytes(data[:off]) + junk + bytes(data[off + n:]),
        note="缺口内伪 magic 不得发布像素")

    raw2 = bytes((i * 7) & 0xFF for i in range(TB))
    bomb = zlib.compress(b"\0" * (TB * 64))
    add("resource_bomb", build_manual([
        (0, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 0, 0, fmt.DEP_NONE, bomb),
        (1, fmt.TYPE_DELTA, fmt.CODEC_ZLIB_DICT, 1, 0, 0, zlib.compress(raw2)),
        (2, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 2, 0, fmt.DEP_NONE,
         zlib.compress(raw2)),
    ]), reference=None, note="解压炸弹: 块0 超限拒绝, 块1 牵连")

    raw = bytes((i * 5) & 0xFF for i in range(TB))
    good = fmt.pack_block(1, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 1, 0,
                          fmt.DEP_NONE, zlib.compress(raw))
    evil_hdr = fmt.pack_block(0, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 0, 0,
                              fmt.DEP_NONE, b"")[:fmt.BLOCK_HDR_LEN]
    body = bytearray(evil_hdr[:fmt.BLOCK_BODY_LEN])
    body[18:22] = (1 << 30).to_bytes(4, "little")
    evil = bytes(body) + fmt.crc32(bytes(body)).to_bytes(4, "little")
    over = bytearray(b"\0" * fmt.HEADER_LEN) + evil + good
    idx_off = len(over)
    idx = fmt.pack_block(fmt.INDEX_BLOCK_ID, fmt.TYPE_INDEX,
                         fmt.CODEC_STORE, 0, 0, fmt.DEP_NONE,
                         fmt.pack_index([(1, fmt.TYPE_ANCHOR,
                                          fmt.HEADER_LEN + len(evil), len(good))]))
    over += idx
    over[0:fmt.HEADER_LEN] = fmt.pack_header(32, 16, 16, 2, 1, 3,
                                            idx_off, len(idx))
    add("oversize_declared_length", bytes(over), reference=None,
        note="声明长度越界: 块0 损坏, 块1 正常逐点")

    add("block_count_cap", data, limits=Limits(max_blocks=5), reference=None,
        note="块数上限触发扫描中止")

    raw = bytes((i * 3) & 0xFF for i in range(TB))
    add("dependency_cycle", build_manual([
        (0, fmt.TYPE_DELTA, fmt.CODEC_ZLIB_DICT, 0, 0, 1, zlib.compress(raw)),
        (1, fmt.TYPE_DELTA, fmt.CODEC_ZLIB_DICT, 1, 0, 0, zlib.compress(raw)),
        (2, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 2, 0, fmt.DEP_NONE,
         zlib.compress(raw)),
    ]), reference=None, note="依赖环必然终止且双方不可信")

    good = fmt.pack_block(1, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 1, 0,
                          fmt.DEP_NONE, zlib.compress(raw))
    garbage = (b"BLK1" + b"\x00" * 100) * 600
    cap_data = bytearray(b"\0" * fmt.HEADER_LEN) + garbage + good
    idx_off = len(cap_data)
    idx = fmt.pack_block(fmt.INDEX_BLOCK_ID, fmt.TYPE_INDEX,
                          fmt.CODEC_STORE, 0, 0, fmt.DEP_NONE,
                          fmt.pack_index([]))
    cap_data += idx
    cap_data[0:fmt.HEADER_LEN] = fmt.pack_header(32, 16, 16, 2, 1, 3,
                                                idx_off, len(idx))
    add("resync_attempts_cap", bytes(cap_data),
        limits=Limits(max_resync_attempts=64), reference=None,
        note="重同步尝试上限")

    # ---- demo/ 中提交的固定 480x360 损伤集合 ----
    dw, dh, dref = read_ppm((DEMO / "sample.ppm").read_bytes())
    assert (dw, dh) == (480, 360)
    add("demo_intact", (DEMO / "intact.ric").read_bytes(),
        reference=dref, note="演示固定集: 完整容器")
    for name in ("missing_block", "truncated", "index_corrupt",
                 "restart_damaged", "block_trashed"):
        add(f"demo_{name}", (DEMO / f"damaged_{name}.ric").read_bytes(),
            reference=dref, note=f"演示固定损伤 {name}")
    return cases


def capture():
    snapshots = []
    for name, data, limits, reference, note in fixed_cases():
        try:
            snap = snapshot_case(name, data, limits, reference, note)
            snap["error"] = None
        except Exception as exc:  # 套件要记录失败而不是中断
            snap = {"name": name, "note": note, "error":
                    f"{type(exc).__name__}: {exc}"}
        snapshots.append(snap)
        if snap.get("error"):
            print(f"  [ERROR] {name}: {snap['error']}")
        else:
            rp = snap.get("reference_pointwise")
            rp_txt = "" if rp is None else (
                f" ref={'MATCH' if rp['all_match'] else 'MISMATCH'}"
                f"({rp['mismatches']}px)")
            print(f"  {name:<28} {snap['counts']}{rp_txt}")
    return {"suite": "ric-fixed-damage-parity", "case_count": len(snapshots),
            "cases": snapshots}


COMPARE_FIELDS = [
    "status", "counts", "coverage", "valid_mask_sha256", "pixels_sha256",
    "valid_pixels_sha256", "reference_valid_pixels_sha256",
    "reference_pointwise", "rejections", "warnings", "tile_regions",
    "width", "height", "tile", "tiles_x", "tiles_y", "limits",
]


def compare(before: dict, after: dict):
    bm = {c["name"]: c for c in before["cases"]}
    am = {c["name"]: c for c in after["cases"]}
    rows = []
    all_pass = True
    for name in bm:
        b, a = bm.get(name), am.get(name)
        if a is None:
            rows.append((name, False, ["after 缺少用例"]))
            all_pass = False
            continue
        diffs = []
        if b.get("error") or a.get("error"):
            if b.get("error") != a.get("error"):
                diffs.append(f"error before={b.get('error')} after={a.get('error')}")
        for field in COMPARE_FIELDS:
            if b.get(field) != a.get(field):
                if field == "status":
                    bd, ad = b.get(field), a.get(field)
                    diffs.append(f"status 序列不同: before={bd} after={ad}")
                elif field == "rejections":
                    diffs.append(f"拒绝位置不同: before={b.get(field)} after={a.get(field)}")
                elif field == "warnings":
                    diffs.append("warnings 不同:\n"
                                 f"  before={b.get(field)}\n  after ={a.get(field)}")
                elif field == "tile_regions":
                    td = []
                    for bid, be in (b.get(field) or {}).items():
                        ae = (a.get(field) or {}).get(bid)
                        if ae != be:
                            td.append(bid)
                    diffs.append(f"逐块区域哈希不同的块: {td}")
                else:
                    diffs.append(f"{field}: before={b.get(field)} after={a.get(field)}")
        ok = not diffs
        all_pass &= ok
        rows.append((name, ok, diffs))
    for name in am:
        if name not in bm:
            rows.append((name, False, ["before 缺少用例"]))
            all_pass = False
    return all_pass, rows


def write_report(path: Path, before: dict, after: dict, all_pass: bool, rows):
    lines = ["# RIC 重构前后差分报告", "",
             f"- 用例数: {before['case_count']}",
             f"- 结论: **{'全部一致 (PARITY PASS)' if all_pass else '存在差异 (PARITY FAIL)'}**",
             "", "| 用例 | 结果 | 说明 |", "|---|---|---|"]
    for name, ok, diffs in rows:
        detail = "一致" if ok else "<br>".join(d.replace("|", "\\|") for d in diffs)
        lines.append(f"| `{name}` | {'PASS' if ok else 'FAIL'} | {detail} |")
    lines += ["", "比较维度: 有效像素哈希/逐点核对、每块状态与拒绝位置、"
                  "资源上限用例计数、逐块装配区域哈希、警告文本。", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="固定损伤集合前后差分套件")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_snap = sub.add_parser("snapshot")
    p_snap.add_argument("out")
    p_ver = sub.add_parser("verify")
    p_ver.add_argument("baseline")
    p_ver.add_argument("--after", default="")
    p_ver.add_argument("--report", default="")
    args = ap.parse_args(argv)

    if args.cmd == "snapshot":
        snap = capture()
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(snap, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
        print(f"基线快照已写入 {out} ({snap['case_count']} 用例)")
        return 0

    before = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    after = capture()
    if args.after:
        apath = Path(args.after)
        apath.parent.mkdir(parents=True, exist_ok=True)
        apath.write_text(json.dumps(after, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
        print(f"当前快照已写入 {apath}")
    all_pass, rows = compare(before, after)
    for name, ok, diffs in rows:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
        for d in diffs:
            for line in d.splitlines():
                print(f"      {line}")
    if args.report:
        write_report(Path(args.report), before, after, all_pass, rows)
        print(f"差分报告已写入 {args.report}")
    print("PARITY", "PASS" if all_pass else "FAIL")
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
