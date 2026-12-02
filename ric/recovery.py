"""恢复引擎: 依赖图信任判定 + 受限解码。

信任规则:
  * 块自身须通过完整性校验;
  * 同一身份出现内容不同的多个有效副本 → 冲突, 不可信;
  * 增量块即使自身可解, 只要其字典来源(依赖)不可信, 也不可信;
  * 隔离范围按依赖图传递闭包确定, 较新的重启块不受影响。
"""
from dataclasses import dataclass, field

from . import format as fmt
from .codec import decompress
from .container import scan
from .limits import DEFAULT_LIMITS, Limits, ResourceExceeded

OK = "ok"
CORRUPT = "corrupt"      # 块在但完整性校验失败
MISSING = "missing"      # 块缺失(被删除/截断/落入不可验证区域)
CONFLICT = "conflict"    # 重复身份且内容不一致
UNTRUSTED = "untrusted"  # 自身可解但依赖链受损
RESOURCE = "resource"    # 触发资源上限被拒绝

STATUS_NAMES = {
    OK: "有效", CORRUPT: "损坏", MISSING: "缺失",
    CONFLICT: "身份冲突", UNTRUSTED: "依赖受牵连", RESOURCE: "超限拒绝",
}


@dataclass
class RecoveryResult:
    width: int
    height: int
    tile: int
    tiles_x: int
    tiles_y: int
    pixels: bytearray          # 有效块已写入真实像素; 无效块为 0
    valid: bytearray           # 每像素 0/1 有效标记
    status: list               # 每块状态, 见 STATUS_*
    warnings: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)

    def tile_status(self, tx: int, ty: int) -> str:
        return self.status[ty * self.tiles_x + tx]


def _select_candidates(rep, tile_count):
    """按身份归并扫描结果, 返回 (candidates, status_seed, notes)。"""
    ok_by_id: dict[int, list] = {}
    failed_ids: set[int] = set()
    for b in rep.blocks:
        if b.hdr.btype == fmt.TYPE_INDEX:
            continue
        if b.hdr.block_id >= tile_count:
            continue
        if b.ok:
            ok_by_id.setdefault(b.hdr.block_id, []).append(b)
        else:
            failed_ids.add(b.hdr.block_id)
    candidates: dict[int, object] = {}
    seed: dict[int, str] = {}
    notes: list[str] = []
    for bid in range(tile_count):
        recs = ok_by_id.get(bid, [])
        if len(recs) > 1:
            if len({r.payload for r in recs}) == 1:
                notes.append(f"块 {bid} 存在内容相同的重复副本, 已去重")
                candidates[bid] = recs[0]
                seed[bid] = OK
            else:
                seed[bid] = CONFLICT
        elif recs:
            candidates[bid] = recs[0]
            seed[bid] = OK
        else:
            seed[bid] = CORRUPT if bid in failed_ids else MISSING
    return candidates, seed, notes


def recover(data: bytes, limits: Limits = DEFAULT_LIMITS) -> RecoveryResult:
    rep = scan(data, limits)
    hdr = rep.header
    tile_count = hdr.tiles_x * hdr.tiles_y
    candidates, seed, notes = _select_candidates(rep, tile_count)
    status = [seed[i] for i in range(tile_count)]
    warnings = list(rep.warnings) + notes

    # ---- 依赖图信任传播(带循环保护) ----
    # state: 0 未访问 1 访问中 2 已定
    state = [0] * tile_count
    trusted = [False] * tile_count

    def dep_of(bid: int) -> int | None:
        rec = candidates.get(bid)
        if rec is None or rec.hdr.btype != fmt.TYPE_DELTA:
            return None
        return None if rec.hdr.dep_id == fmt.DEP_NONE else rec.hdr.dep_id

    def is_trusted(bid: int, depth: int) -> bool:
        if state[bid] == 2:
            return trusted[bid]
        if state[bid] == 1 or depth > limits.max_dep_depth:
            return False  # 依赖环或过深: 不可信
        state[bid] = 1
        ok = status[bid] == OK
        if ok:
            dep = dep_of(bid)
            if dep is not None:
                ok = (dep < tile_count and status[dep] != CONFLICT
                      and is_trusted(dep, depth + 1))
        trusted[bid] = ok
        state[bid] = 2
        return ok

    for bid in range(tile_count):
        if status[bid] == OK and not is_trusted(bid, 0):
            status[bid] = UNTRUSTED

    # ---- 受限解码 ----
    tile_bytes = hdr.tile * hdr.tile * 3
    raw_cache: dict[int, bytes] = {}
    total_out = 0

    class DependencyFailed(Exception):
        pass

    def decode_tile(bid: int, depth: int) -> bytes:
        nonlocal total_out
        if bid in raw_cache:
            return raw_cache[bid]
        if depth > limits.max_dep_depth:
            raise DependencyFailed("依赖链过深")
        rec = candidates[bid]
        dep = dep_of(bid)
        zdict = None
        if dep is not None:
            try:
                zdict = decode_tile(dep, depth + 1)
            except ResourceExceeded as exc:
                raise DependencyFailed(str(exc)) from exc
        raw = decompress(rec.payload, rec.hdr.codec, tile_bytes,
                         limits.max_block_output, zdict)
        total_out += len(raw)
        if total_out > limits.max_total_output:
            raise ResourceExceeded("累计解压输出超过上限")
        raw_cache[bid] = raw
        return raw

    pixels = bytearray(hdr.width * hdr.height * 3)
    valid = bytearray(hdr.width * hdr.height)
    for bid in range(tile_count):
        if status[bid] != OK:
            continue
        try:
            raw = decode_tile(bid, 0)
        except DependencyFailed as exc:
            status[bid] = UNTRUSTED
            warnings.append(f"块 {bid} 的依赖不可用: {exc}")
            continue
        except ResourceExceeded as exc:
            status[bid] = RESOURCE
            warnings.append(f"块 {bid} 触发资源上限: {exc}")
            continue
        except (ValueError, KeyError) as exc:
            status[bid] = UNTRUSTED
            warnings.append(f"块 {bid} 解码失败: {exc}")
            continue
        tx, ty = bid % hdr.tiles_x, bid // hdr.tiles_x
        tw = min(hdr.tile, hdr.width - tx * hdr.tile)
        th = min(hdr.tile, hdr.height - ty * hdr.tile)
        for r in range(th):
            src = (r * hdr.tile) * 3
            dst = ((ty * hdr.tile + r) * hdr.width + tx * hdr.tile) * 3
            pixels[dst:dst + tw * 3] = raw[src:src + tw * 3]
            vdst = (ty * hdr.tile + r) * hdr.width + tx * hdr.tile
            valid[vdst:vdst + tw] = b"\x01" * tw

    counts: dict[str, int] = {}
    for s in status:
        counts[s] = counts.get(s, 0) + 1
    return RecoveryResult(hdr.width, hdr.height, hdr.tile, hdr.tiles_x,
                          hdr.tiles_y, pixels, valid, status, warnings, counts)
