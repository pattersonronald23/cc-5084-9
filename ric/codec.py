"""块级编解码: zlib 压缩, 增量块以前一块的原始字节作为字典。"""
import zlib

from .format import CODEC_STORE, CODEC_ZLIB, CODEC_ZLIB_DICT
from .limits import ResourceExceeded


def compress(raw: bytes, level: int, zdict: bytes | None) -> tuple[int, bytes]:
    if zdict is None:
        return CODEC_ZLIB, zlib.compress(raw, level)
    co = zlib.compressobj(level, zlib.DEFLATED, zlib.MAX_WBITS,
                          zlib.DEF_MEM_LEVEL, zlib.Z_DEFAULT_STRATEGY, zdict)
    return CODEC_ZLIB_DICT, co.compress(raw) + co.flush()


def decompress(payload: bytes, codec: int, expected: int, cap: int,
               zdict: bytes | None) -> bytes:
    """解压并强制输出恰好 expected 字节; 超过 cap 抛 ResourceExceeded。

    拉取上限取 expected+1: 恰好 expected 字节的合法流会在到达上限前
    结束(eof), 超出 expected 的流必然触碰上限而被拒绝。
    """
    if codec == CODEC_STORE:
        if len(payload) != expected:
            raise ResourceExceeded("存储块长度与期望不符")
        return bytes(payload)
    if expected > cap:
        raise ResourceExceeded(f"期望输出 {expected} 超过单块上限 {cap}")
    limit = expected + 1
    d = zlib.decompressobj(zlib.MAX_WBITS, zdict if codec == CODEC_ZLIB_DICT else b"")
    out = bytearray()
    out += d.decompress(payload, limit)
    while d.unconsumed_tail:
        if len(out) >= limit:
            raise ResourceExceeded("解压输出超过上限")
        out += d.decompress(d.unconsumed_tail, limit - len(out))
    if not d.eof:
        raise ValueError("压缩流不完整")
    out += d.flush()
    if len(out) != expected:
        raise ResourceExceeded(f"解压输出 {len(out)} 与期望 {expected} 不符")
    return bytes(out)
