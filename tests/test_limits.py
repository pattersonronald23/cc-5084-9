"""资源限制: 异常输入不得造成无限消耗。"""
import unittest
import zlib

from helpers import TILE, fixture

from ric import format as fmt
from ric.container import scan
from ric.limits import Limits
from ric.recovery import CORRUPT, MISSING, OK, RESOURCE, UNTRUSTED, recover

TB = TILE * TILE * 3


def build_manual(blocks, w=48, h=16, tile=16):
    """用给定块手工拼容器(块列表: (id, btype, codec, tx, ty, dep, payload))。"""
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


class TestLimits(unittest.TestCase):
    def test_bomb_block_rejected_others_survive(self):
        """解压炸弹: 单块超限被拒绝, 依赖者受牵连, 其余块正常。"""
        raw2 = bytes((i * 7) & 0xFF for i in range(TB))
        bomb = zlib.compress(b"\0" * (TB * 64))  # 合法 zlib 流, 输出远超上限
        data = build_manual([
            (0, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 0, 0, fmt.DEP_NONE, bomb),
            (1, fmt.TYPE_DELTA, fmt.CODEC_ZLIB_DICT, 1, 0, 0, zlib.compress(raw2)),
            (2, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 2, 0, fmt.DEP_NONE,
             zlib.compress(raw2)),
        ])
        res = recover(data)
        self.assertEqual(res.status[0], RESOURCE)
        self.assertEqual(res.status[1], UNTRUSTED)
        self.assertEqual(res.status[2], OK)

    def test_oversize_declared_length(self):
        """头 CRC 有效但声明长度越界: 拒绝该块并重同步到后续真实块。"""
        raw = bytes((i * 5) & 0xFF for i in range(TB))
        good = fmt.pack_block(1, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 1, 0,
                              fmt.DEP_NONE, zlib.compress(raw))
        evil_hdr = fmt.pack_block(0, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 0, 0,
                                  fmt.DEP_NONE, b"")[:fmt.BLOCK_HDR_LEN]
        # 改写声明长度为一个巨大值并重算头 CRC
        body = bytearray(evil_hdr[:fmt.BLOCK_BODY_LEN])
        body[18:22] = (1 << 30).to_bytes(4, "little")  # pay_len 字段
        evil = bytes(body) + fmt.crc32(bytes(body)).to_bytes(4, "little")
        data = bytearray(b"\0" * fmt.HEADER_LEN) + evil + good
        idx_off = len(data)
        idx = fmt.pack_block(fmt.INDEX_BLOCK_ID, fmt.TYPE_INDEX,
                             fmt.CODEC_STORE, 0, 0, fmt.DEP_NONE,
                             fmt.pack_index([(1, fmt.TYPE_ANCHOR,
                                              fmt.HEADER_LEN + len(evil), len(good))]))
        data += idx
        data[0:fmt.HEADER_LEN] = fmt.pack_header(32, 16, 16, 2, 1, 3,
                                                 idx_off, len(idx))
        res = recover(bytes(data))
        self.assertEqual(res.status[0], CORRUPT)
        self.assertEqual(res.status[1], OK)
        for y in range(16):  # 块 1 覆盖 x∈[16,32), 逐行核对真实像素
            off = (y * 32 + 16) * 3
            self.assertEqual(bytes(res.pixels[off:off + 48]), raw[y * 48:(y + 1) * 48])

    def test_block_count_cap(self):
        _, data = fixture()
        res = recover(data, Limits(max_blocks=5))
        self.assertTrue(any("块数量超过上限" in w for w in res.warnings))
        self.assertGreater(res.counts.get(MISSING, 0), 0)

    def test_dependency_cycle_rejected(self):
        """依赖环: 双方均不可信且判定必然终止。"""
        raw = bytes((i * 3) & 0xFF for i in range(TB))
        data = build_manual([
            (0, fmt.TYPE_DELTA, fmt.CODEC_ZLIB_DICT, 0, 0, 1, zlib.compress(raw)),
            (1, fmt.TYPE_DELTA, fmt.CODEC_ZLIB_DICT, 1, 0, 0, zlib.compress(raw)),
            (2, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 2, 0, fmt.DEP_NONE,
             zlib.compress(raw)),
        ])
        res = recover(data)
        self.assertEqual(res.status[0], UNTRUSTED)
        self.assertEqual(res.status[1], UNTRUSTED)
        self.assertEqual(res.status[2], OK)

    def test_resync_attempts_bounded(self):
        """缺口内大量伪 magic: 重同步尝试有上限, 不会无限扫描。"""
        raw = bytes((i * 11) & 0xFF for i in range(TB))
        good = fmt.pack_block(1, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 1, 0,
                              fmt.DEP_NONE, zlib.compress(raw))
        garbage = b"BLK1" + b"\x00" * 100
        garbage = garbage * 600  # 数千个伪候选
        data = bytearray(b"\0" * fmt.HEADER_LEN) + garbage + good
        idx_off = len(data)
        idx = fmt.pack_block(fmt.INDEX_BLOCK_ID, fmt.TYPE_INDEX,
                             fmt.CODEC_STORE, 0, 0, fmt.DEP_NONE,
                             fmt.pack_index([]))
        data += idx
        data[0:fmt.HEADER_LEN] = fmt.pack_header(32, 16, 16, 2, 1, 3,
                                                 idx_off, len(idx))
        rep = scan(bytes(data), Limits(max_resync_attempts=64))
        self.assertTrue(rep.gaps)  # 放弃重同步, 整段记为不可验证区域
        res = recover(bytes(data), Limits(max_resync_attempts=64))
        self.assertEqual(res.status[0], MISSING)
        self.assertEqual(res.status[1], MISSING)


if __name__ == "__main__":
    unittest.main()
