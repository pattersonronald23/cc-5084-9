"""容器格式常量与打包/解析原语。

布局:
  [文件头 52 字节][数据块...][索引块]

文件头:  magic(8) version(2) header_len(2) width(4) height(4) tile(4)
         tiles_x(4) tiles_y(4) flags(4, 低 16 位存重启间隔) index_off(8)
         index_len(4) header_crc32(4)

块头:    magic(4) block_id(4) btype(1) codec(1) tile_x(2) tile_y(2)
         dep_id(4) payload_len(4) payload_crc32(4) header_crc32(4)

索引负载: count(4) + count * (block_id(4) btype(1) offset(8) length(4))
"""
import binascii
import struct
from dataclasses import dataclass

MAGIC_FILE = b"RICBOX01"
MAGIC_BLOCK = b"BLK1"
VERSION = 1

TYPE_ANCHOR = 1   # 重启块: 独立可解码
TYPE_DELTA = 2    # 增量块: 依赖 dep_id 块的解码结果作为字典
TYPE_INDEX = 3

CODEC_STORE = 0
CODEC_ZLIB = 1
CODEC_ZLIB_DICT = 2

DEP_NONE = 0xFFFFFFFF
INDEX_BLOCK_ID = 0xFFFFFFFE

HEADER_FMT = "<8sHHIIIIIIQI"
HEADER_BODY_LEN = struct.calcsize(HEADER_FMT)
HEADER_LEN = HEADER_BODY_LEN + 4

BLOCK_FMT = "<4sIBBHHIII"
BLOCK_BODY_LEN = struct.calcsize(BLOCK_FMT)
BLOCK_HDR_LEN = BLOCK_BODY_LEN + 4

IDX_ENTRY_FMT = "<IBQI"
IDX_ENTRY_LEN = struct.calcsize(IDX_ENTRY_FMT)

TYPE_NAMES = {TYPE_ANCHOR: "anchor", TYPE_DELTA: "delta", TYPE_INDEX: "index"}


class FormatError(Exception):
    """单个结构字段无法通过校验。"""


class ContainerError(Exception):
    """容器整体不可用(如文件头损坏)。"""


@dataclass(frozen=True)
class Gap:
    """一段无法验证的字节区域。"""
    off: int
    length: int


def crc32(data: bytes) -> int:
    return binascii.crc32(data) & 0xFFFFFFFF


@dataclass(frozen=True)
class FileHeader:
    width: int
    height: int
    tile: int
    tiles_x: int
    tiles_y: int
    restart: int
    index_off: int
    index_len: int


def pack_header(width, height, tile, tiles_x, tiles_y, restart, index_off, index_len) -> bytes:
    body = struct.pack(
        HEADER_FMT, MAGIC_FILE, VERSION, HEADER_LEN,
        width, height, tile, tiles_x, tiles_y, restart & 0xFFFF,
        index_off, index_len,
    )
    return body + struct.pack("<I", crc32(body))


def parse_header(data: bytes) -> FileHeader:
    if len(data) < HEADER_LEN:
        raise ContainerError("文件太短, 不是 RIC 容器")
    if data[:8] != MAGIC_FILE:
        raise ContainerError("文件头 magic 不匹配")
    (magic, version, hlen, width, height, tile, tiles_x, tiles_y,
     restart, index_off, index_len) = struct.unpack_from(HEADER_FMT, data, 0)
    (hcrc,) = struct.unpack_from("<I", data, HEADER_BODY_LEN)
    if crc32(data[:HEADER_BODY_LEN]) != hcrc:
        raise ContainerError("文件头 CRC 校验失败")
    if version != VERSION or hlen != HEADER_LEN:
        raise ContainerError(f"不支持的版本/头长: v{version} len={hlen}")
    if not (0 < width <= 1 << 16 and 0 < height <= 1 << 16):
        raise ContainerError("图像尺寸非法")
    if not (0 < tile <= 512):
        raise ContainerError("块尺寸非法")
    if tiles_x != (width + tile - 1) // tile or tiles_y != (height + tile - 1) // tile:
        raise ContainerError("块网格与尺寸不一致")
    return FileHeader(width, height, tile, tiles_x, tiles_y, restart, index_off, index_len)


@dataclass(frozen=True)
class BlockHeader:
    block_id: int
    btype: int
    codec: int
    tile_x: int
    tile_y: int
    dep_id: int
    pay_len: int
    pay_crc: int
    hdr_off: int

    @property
    def total_len(self) -> int:
        return BLOCK_HDR_LEN + self.pay_len


def pack_block(block_id, btype, codec, tile_x, tile_y, dep_id, payload: bytes) -> bytes:
    body = struct.pack(
        BLOCK_FMT, MAGIC_BLOCK, block_id, btype, codec, tile_x, tile_y,
        dep_id, len(payload), crc32(payload),
    )
    return body + struct.pack("<I", crc32(body)) + payload


def parse_block_header(data: bytes, off: int) -> BlockHeader:
    """解析块头; magic 或头 CRC 不符时抛 FormatError。"""
    if off + BLOCK_HDR_LEN > len(data):
        raise FormatError("块头越界")
    if data[off:off + 4] != MAGIC_BLOCK:
        raise FormatError("块 magic 不匹配")
    (magic, block_id, btype, codec, tile_x, tile_y, dep_id,
     pay_len, pay_crc) = struct.unpack_from(BLOCK_FMT, data, off)
    (hcrc,) = struct.unpack_from("<I", data, off + BLOCK_BODY_LEN)
    if crc32(data[off:off + BLOCK_BODY_LEN]) != hcrc:
        raise FormatError("块头 CRC 校验失败")
    if btype not in TYPE_NAMES:
        raise FormatError(f"未知块类型 {btype}")
    return BlockHeader(block_id, btype, codec, tile_x, tile_y,
                       dep_id, pay_len, pay_crc, off)


def pack_index(entries) -> bytes:
    out = bytearray(struct.pack("<I", len(entries)))
    for block_id, btype, off, length in entries:
        out += struct.pack(IDX_ENTRY_FMT, block_id, btype, off, length)
    return bytes(out)


def parse_index(payload: bytes):
    if len(payload) < 4:
        raise FormatError("索引负载太短")
    (count,) = struct.unpack_from("<I", payload, 0)
    if count > (1 << 20) or 4 + count * IDX_ENTRY_LEN != len(payload):
        raise FormatError("索引条目数与负载长度不符")
    entries = []
    for i in range(count):
        entries.append(struct.unpack_from(IDX_ENTRY_FMT, payload, 4 + i * IDX_ENTRY_LEN))
    return entries
