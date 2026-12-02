"""第 5 层 · 图像装配: 已验证解码块 -> 像素缓冲 + 逐像素有效掩膜。

装配是独立层: 它只接收几何头与 DecodeReport, 不触碰字节解析与信任判定。
写入前用已验证块自身的块头坐标检查覆盖冲突:
  * 块头声明的 (tile_x, tile_y) 必须与其身份 bid 推导出的网格单元一致;
  * 任何两个被装配块不得声明同一/重叠像素矩形。
冲突块不写入任何像素, 产出显式 AssemblyIssue 与 COVERAGE 状态,
绝不靠后写覆盖先写来掩盖矛盾。

像素拷贝与占位规则保持重构前行为: 边缘块按图像实际边界裁剪,
无效像素保持 0 并由 valid=0 标记, 显示端棋盘格占位仍由 imaging 负责。
"""
from ..format import FileHeader
from .contracts import (COVERAGE, Assembly, AssemblyIssue, DecodeReport)


def _rect_overlap(a, b) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def assemble_image(header: FileHeader, decode: DecodeReport) -> Assembly:
    w, h, tile = header.width, header.height, header.tile
    tx_n, ty_n = header.tiles_x, header.tiles_y
    pixels = bytearray(w * h * 3)
    valid = bytearray(w * h)
    assembly = Assembly(width=w, height=h, tile=tile, tiles_x=tx_n, tiles_y=ty_n,
                        pixels=pixels, valid=valid)
    claimed: list[tuple[int, int, int, int, int]] = []  # x0,y0,x1,y1,bid

    for bid in sorted(decode.tiles):
        tile_out = decode.tiles[bid]
        cx, cy = bid % tx_n, bid // tx_n
        if not (0 <= cx < tx_n and 0 <= cy < ty_n):
            assembly.issues.append(AssemblyIssue(
                bid, "grid_out_of_range", f"bid {bid} 不在网格 {tx_n}x{ty_n} 内"))
            assembly.coverage_rejections[bid] = "块身份超出网格"
            continue
        if tile_out.declared_tx != cx or tile_out.declared_ty != cy:
            msg = (f"块头声明坐标 ({tile_out.declared_tx},{tile_out.declared_ty}) "
                   f"与身份网格 ({cx},{cy}) 不一致")
            assembly.issues.append(AssemblyIssue(bid, "coordinate_mismatch", msg))
            assembly.coverage_rejections[bid] = msg
            continue

        tw = min(tile, w - cx * tile)
        th = min(tile, h - cy * tile)
        rect = (cx * tile, cy * tile, cx * tile + tw, cy * tile + th, bid)
        conflict_with = next((c for c in claimed if _rect_overlap(rect[:4], c[:4])),
                             None)
        if conflict_with is not None:
            msg = f"与块 {conflict_with[4]} 的覆盖矩形重叠"
            assembly.issues.append(AssemblyIssue(bid, "coverage_overlap", msg))
            assembly.coverage_rejections[bid] = msg
            continue

        raw = tile_out.raw
        for r in range(th):
            src = (r * tile) * 3
            dst = ((cy * tile + r) * w + cx * tile) * 3
            pixels[dst:dst + tw * 3] = raw[src:src + tw * 3]
            vdst = (cy * tile + r) * w + cx * tile
            valid[vdst:vdst + tw] = b"\x01" * tw
        claimed.append(rect)
        assembly.placed.append(bid)

    return assembly


def coverage_statuses(assembly: Assembly) -> dict:
    """装配层检出的覆盖冲突 -> 最终状态映射(供引擎合并)。"""
    return {bid: COVERAGE for bid in assembly.coverage_rejections}
