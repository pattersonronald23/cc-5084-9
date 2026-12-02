"""错误注入器: 在容器字节上制造真实损伤, 用于验证局部恢复能力。

每个操作返回报告(dict), 记录受影响偏移与块身份, 便于核对可恢复范围。
Injector 针对单次操作设计: 组合多种损伤时, 对上次输出重新构造 Injector。
"""
from . import format as fmt
from .pipeline.parse_layer import parse_container


class InjectError(Exception):
    pass


class Injector:
    def __init__(self, data: bytes):
        self.data = bytearray(data)
        self.rep = parse_container(bytes(self.data))
        self._ok = {b.block_id: b for b in self.rep.evidence if b.verified}

    def _tile_block(self, block_id: int):
        rec = self._ok.get(block_id)
        if rec is None or rec.hdr.btype == fmt.TYPE_INDEX:
            raise InjectError(f"块 {block_id} 不存在或未通过校验")
        return rec

    # ---- 原始字节操作 ----
    def flip_bytes(self, off: int, length: int) -> dict:
        if off < 0 or off + length > len(self.data):
            raise InjectError("偏移范围越界")
        for i in range(off, off + length):
            self.data[i] ^= 0xFF
        return {"op": "flip", "offset": off, "length": length}

    def zero_bytes(self, off: int, length: int) -> dict:
        if off < 0 or off + length > len(self.data):
            raise InjectError("偏移范围越界")
        self.data[off:off + length] = b"\0" * length
        return {"op": "zero", "offset": off, "length": length}

    # ---- 块级操作 ----
    def trash_block(self, block_id: int) -> dict:
        """原位污染负载(保持长度): 边界仍在, 内容无法通过 CRC。"""
        rec = self._tile_block(block_id)
        off, n = rec.payload_off, rec.hdr.pay_len
        for i in range(off, off + n):
            self.data[i] ^= 0xA5
        return {"op": "trash_block", "block": block_id, "offset": off, "length": n}

    def drop_block(self, block_id: int) -> dict:
        """整块删除(文件变短, 后续偏移与索引全部过期)。"""
        rec = self._tile_block(block_id)
        off, n = rec.hdr.hdr_off, rec.hdr.total_len
        del self.data[off:off + n]
        return {"op": "drop_block", "block": block_id, "offset": off, "length": n}

    def truncate_at_block(self, block_id: int) -> dict:
        """从指定块起截断文件。"""
        rec = self._tile_block(block_id)
        off = rec.hdr.hdr_off
        del self.data[off:]
        return {"op": "truncate", "at_block": block_id, "offset": off}

    def truncate_at(self, offset: int) -> dict:
        """在任意字节偏移处截断(可落在块中间)。"""
        if not 0 < offset < len(self.data):
            raise InjectError("截断偏移越界")
        del self.data[offset:]
        return {"op": "truncate_at", "offset": offset}

    def duplicate_block(self, block_id: int, mutate: bool = True) -> dict:
        """在原块后插入同身份副本。mutate=True 时内容不同但 CRC 有效,
        制造身份冲突; mutate=False 时为完全相同的副本(应被去重)。"""
        rec = self._tile_block(block_id)
        payload = bytearray(rec.payload)
        if mutate:
            payload[0] ^= 0x01
            payload[-1] ^= 0x80
        blk = fmt.pack_block(rec.hdr.block_id, rec.hdr.btype, rec.hdr.codec,
                             rec.hdr.tile_x, rec.hdr.tile_y, rec.hdr.dep_id,
                             bytes(payload))
        at = rec.hdr.hdr_off + rec.hdr.total_len
        self.data[at:at] = blk
        return {"op": "duplicate", "block": block_id, "mutate": mutate,
                "offset": at, "length": len(blk)}

    def corrupt_index(self) -> dict:
        """污染索引块负载(索引自身 CRC 将失败)。"""
        idx = self._ok.get(fmt.INDEX_BLOCK_ID)
        if idx is None:
            raise InjectError("索引块不可用")
        off = idx.payload_off
        n = min(16, idx.hdr.pay_len)
        for i in range(off, off + n):
            self.data[i] ^= 0xFF
        return {"op": "corrupt_index", "offset": off, "length": n}

    def damage_restart(self, k: int = 0) -> dict:
        """污染第 k 个重启(锚)块的负载。"""
        anchors = [b for b in self.rep.evidence
                   if b.verified and b.hdr.btype == fmt.TYPE_ANCHOR]
        if not anchors or k >= len(anchors):
            raise InjectError("没有可用的重启块")
        return self.trash_block(anchors[k].block_id)

    def bytes(self) -> bytes:
        return bytes(self.data)
