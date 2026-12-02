"""容器构建与扫描兼容层。

字节扫描的实际实现已迁入分层管线的解析层
(``ric.pipeline.parse_layer.parse_container``), 输出带显式证据类型的
``ParsedContainer``。本模块保留:
  * ``build_file`` —— 容器编码构建(编码器/演示脚本使用);
  * ``scan`` / ``BlockRec`` / ``Gap`` / ``ScanReport`` —— 历史扫描 API,
    作为解析层之上的兼容适配器, 行为与警告文本保持不变。
"""
from dataclasses import dataclass, field

from . import format as fmt
from .format import Gap
from .limits import DEFAULT_LIMITS, Limits
from .pipeline.parse_layer import parse_container

__all__ = ["BlockRec", "Gap", "ScanReport", "build_file", "scan"]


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


def scan(data: bytes, limits: Limits = DEFAULT_LIMITS) -> ScanReport:
    """历史扫描入口: 委托解析层并把类型化证据适配为 BlockRec 报告。"""
    parsed = parse_container(data, limits)
    rep = ScanReport(header=parsed.header)
    rep.blocks = [
        BlockRec(hdr=ev.hdr, ok=ev.verified, error=ev.error, payload=ev.payload)
        for ev in parsed.evidence
    ]
    rep.gaps = list(parsed.gaps)
    rep.index_entries = parsed.index_entries
    rep.warnings = list(parsed.warnings)
    rep.truncated = parsed.truncated
    return rep
