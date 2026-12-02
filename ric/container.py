"""容器构建与扫描。

扫描是权威来源: 索引只作交叉校验的提示。重同步只在候选块通过
magic + 头 CRC + 长度边界 + 负载 CRC 全部检查后才接受, 绝不从
任意相似字节处猜测边界并发布像素。
"""
from dataclasses import dataclass, field

from . import format as fmt
from .format import FormatError
from .limits import DEFAULT_LIMITS, Limits


@dataclass
class BlockRec:
    hdr: fmt.BlockHeader
    ok: bool
    error: str | None = None
    payload: bytes | None = None

    @property
    def payload_off(self) -> int:
        return self.hdr.hdr_off + fmt.BLOCK_HDR_LEN


@dataclass
class Gap:
    off: int
    length: int


@dataclass
class ScanReport:
    header: fmt.FileHeader
    blocks: list = field(default_factory=list)   # BlockRec, 含校验失败但可定位的块
    gaps: list = field(default_factory=list)     # 无法验证的字节区域
    index_entries: list | None = None            # 索引块有效时的条目
    warnings: list = field(default_factory=list)
    truncated: bool = False

    def ok_blocks(self):
        return [b for b in self.blocks if b.ok]


def build_file(rgb: bytes, width: int, height: int, tile: int,
               restart: int, level: int = 9) -> bytes:
    """把 RGB 字节流编码为容器。边缘块用边缘像素复制补齐为整块。"""
    from .codec import compress

    tiles_x = (width + tile - 1) // tile
    tiles_y = (height + tile - 1) // tile
    tile_bytes = tile * tile * 3

    def tile_raw(tx: int, ty: int) -> bytes:
        out = bytearray(tile_bytes)
        for r in range(tile):
            sy = min(ty * tile + r, height - 1)
            for c in range(tile):
                sx = min(tx * tile + c, width - 1)
                src = (sy * width + sx) * 3
                dst = (r * tile + c) * 3
                out[dst:dst + 3] = rgb[src:src + 3]
        return bytes(out)

    blob = bytearray(b"\0" * fmt.HEADER_LEN)
    entries = []
    prev_raw: bytes | None = None
    for ty in range(tiles_y):
        for tx in range(tiles_x):
            bid = ty * tiles_x + tx
            raw = tile_raw(tx, ty)
            anchor = (tx % max(1, restart)) == 0
            if anchor or prev_raw is None:
                codec, payload = compress(raw, level, None)
                btype, dep = fmt.TYPE_ANCHOR, fmt.DEP_NONE
            else:
                codec, payload = compress(raw, level, prev_raw)
                btype, dep = fmt.TYPE_DELTA, bid - 1
            blk = fmt.pack_block(bid, btype, codec, tx, ty, dep, payload)
            entries.append((bid, btype, len(blob), len(blk)))
            blob += blk
            prev_raw = raw

    idx_off = len(blob)
    idx_blk = fmt.pack_block(fmt.INDEX_BLOCK_ID, fmt.TYPE_INDEX,
                             fmt.CODEC_STORE, 0, 0, fmt.DEP_NONE,
                             fmt.pack_index(entries))
    blob += idx_blk
    blob[0:fmt.HEADER_LEN] = fmt.pack_header(
        width, height, tile, tiles_x, tiles_y, restart, idx_off, len(idx_blk))
    return bytes(blob)


def _validate_block_at(data: bytes, off: int, limits: Limits):
    """完整校验 off 处的候选块; 通过则返回 (BlockRec, end), 否则返回 None。"""
    try:
        hdr = fmt.parse_block_header(data, off)
    except FormatError:
        return None
    if hdr.pay_len > limits.max_payload:
        return None
    end = off + hdr.total_len
    if end > len(data):
        return None
    payload = data[off + fmt.BLOCK_HDR_LEN:end]
    if fmt.crc32(payload) != hdr.pay_crc:
        return None
    return BlockRec(hdr, True, payload=payload), end


def _resync(data: bytes, start: int, limits: Limits):
    """从 start 起寻找下一个能通过全部校验的块, 返回 (BlockRec, end) 或 None。"""
    pos = start
    attempts = 0
    while attempts < limits.max_resync_attempts:
        cand = data.find(fmt.MAGIC_BLOCK, pos)
        if cand < 0:
            return None
        attempts += 1
        got = _validate_block_at(data, cand, limits)
        if got is not None:
            return got
        pos = cand + 1
    return None


def scan(data: bytes, limits: Limits = DEFAULT_LIMITS) -> ScanReport:
    header = fmt.parse_header(data)  # 头部损坏属整体失败, 抛 ContainerError
    rep = ScanReport(header=header)
    pos = fmt.HEADER_LEN
    n = len(data)
    while pos < n:
        if len(rep.blocks) >= limits.max_blocks:
            rep.warnings.append(f"块数量超过上限 {limits.max_blocks}, 扫描中止")
            break
        if pos + fmt.BLOCK_HDR_LEN > n:
            rep.gaps.append(Gap(pos, n - pos))
            break
        try:
            hdr = fmt.parse_block_header(data, pos)
        except FormatError:
            got = _resync(data, pos + 1, limits)
            if got is None:
                rep.gaps.append(Gap(pos, n - pos))
                break
            rec, end = got
            rep.gaps.append(Gap(pos, rec.hdr.hdr_off - pos))
            rep.blocks.append(rec)
            pos = end
            continue
        end = pos + hdr.total_len
        if hdr.pay_len > limits.max_payload or end > n:
            # 头 CRC 通过说明头完整, 但长度越界/超限: 记录失败块后重同步
            rep.blocks.append(BlockRec(hdr, False, "负载长度越界或超过上限"))
            got = _resync(data, pos + 1, limits)
            if got is None:
                rep.gaps.append(Gap(pos, n - pos))
                break
            rec, end2 = got
            rep.gaps.append(Gap(pos, rec.hdr.hdr_off - pos))
            rep.blocks.append(rec)
            pos = end2
            continue
        payload = data[pos + fmt.BLOCK_HDR_LEN:end]
        if fmt.crc32(payload) != hdr.pay_crc:
            # 边界/长度可信(头 CRC 通过), 仅负载损坏: 精确跳过本块
            rep.blocks.append(BlockRec(hdr, False, "负载 CRC 校验失败"))
        else:
            rep.blocks.append(BlockRec(hdr, True, payload=payload))
        pos = end

    if rep.gaps and rep.gaps[-1].off + rep.gaps[-1].length == n:
        rep.truncated = True
    for g in rep.gaps:
        rep.warnings.append(f"无法验证区域: 偏移 {g.off} 起 {g.length} 字节")

    tile_count = header.tiles_x * header.tiles_y
    found = {b.hdr.block_id for b in rep.ok_blocks()
             if b.hdr.btype != fmt.TYPE_INDEX and b.hdr.block_id < tile_count}
    if len(found) < tile_count:
        rep.warnings.append(f"{tile_count - len(found)} 个数据块缺失或不可验证")

    _cross_check_index(data, rep)
    return rep


def _cross_check_index(data: bytes, rep: ScanReport) -> None:
    idx = next((b for b in rep.blocks
                if b.ok and b.hdr.btype == fmt.TYPE_INDEX
                and b.hdr.block_id == fmt.INDEX_BLOCK_ID), None)
    if idx is None:
        rep.warnings.append("索引块缺失或损坏, 以顺序扫描结果为准")
        return
    try:
        rep.index_entries = fmt.parse_index(idx.payload)
    except FormatError as exc:
        rep.warnings.append(f"索引解析失败({exc}), 以顺序扫描结果为准")
        return
    want = {(e[0], e[2], e[3]) for e in rep.index_entries}
    # 负载 CRC 失败但头 CRC 通过的块, 其边界/长度仍然可信, 参与比对
    got = {(b.hdr.block_id, b.hdr.hdr_off, b.hdr.total_len)
           for b in rep.blocks
           if b.hdr.btype != fmt.TYPE_INDEX
           and (b.ok or b.error == "负载 CRC 校验失败")}
    if want != got:
        rep.warnings.append(
            f"索引与扫描结果不一致(索引 {len(want)} 项/扫描 {len(got)} 项), "
            "索引可能损坏或过期, 以扫描为准")
