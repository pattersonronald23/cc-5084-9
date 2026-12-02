"""局部恢复语义: 邻块、重启、重复身份、截断、索引损坏、重同步纪律。"""
import unittest
import zlib

from helpers import H, TILE, TILE_COUNT, TILES_X, W, fixture

from ric import format as fmt
from ric.codec import decompress
from ric.container import scan
from ric.corrupt import Injector
from ric.format import ContainerError
from ric.limits import DEFAULT_LIMITS
from ric.recovery import (CONFLICT, CORRUPT, MISSING, OK, UNTRUSTED, recover)


def tile_bytes(img, tx, ty):
    out = bytearray()
    for r in range(TILE):
        off = ((ty * TILE + r) * W + tx * TILE) * 3
        out += img[off:off + TILE * 3]
    return bytes(out)


class TestLocalRecovery(unittest.TestCase):
    def setUp(self):
        self.rgb, self.data = fixture()

    def test_adjacent_bad_block(self):
        inj = Injector(self.data)
        inj.trash_block(1)
        res = recover(inj.bytes())
        st = res.status
        self.assertEqual(st[1], CORRUPT)          # 坏块本身
        self.assertEqual(st[2], UNTRUSTED)        # 依赖受牵连
        self.assertEqual(st[0], OK)               # 左侧邻块不受影响
        self.assertEqual(st[3], OK)               # 右侧重启块不受影响
        self.assertEqual(st[4], OK)
        self.assertEqual(st[5], OK)
        # 有效块像素与原始逐位一致(真实解码, 非模拟)
        self.assertEqual(tile_bytes(res.pixels, 0, 0), tile_bytes(self.rgb, 0, 0))
        self.assertEqual(tile_bytes(res.pixels, 3, 0), tile_bytes(self.rgb, 3, 0))
        # 无效区域有显式标记: 行带 0 中块 0 与块 3-5 有效(每行 4*TILE 像素)
        self.assertEqual(sum(res.valid[0:TILE * W]), TILE * TILE * 4)
        for r in range(TILE):
            row = r * W
            self.assertEqual(sum(res.valid[row + TILE:row + 3 * TILE]), 0)

    def test_decodable_but_dictionary_damaged(self):
        """块 2 自身可解, 但字典来源(块1)受损 → 不得标记为可信。"""
        inj = Injector(self.data)
        inj.trash_block(1)
        damaged = inj.bytes()

        rep = scan(damaged)
        ok_ids = {b.hdr.block_id for b in rep.ok_blocks()}
        self.assertIn(2, ok_ids)  # 块 2 完整性校验是通过的

        # 用原始字典链手动解到块 2: 确实可解(单块可解)
        pristine = scan(self.data)
        ok0 = {b.hdr.block_id: b for b in pristine.ok_blocks()}
        raw0 = decompress(ok0[0].payload, ok0[0].hdr.codec, TILE * TILE * 3,
                          DEFAULT_LIMITS.max_block_output, None)
        raw1 = decompress(ok0[1].payload, ok0[1].hdr.codec, TILE * TILE * 3,
                          DEFAULT_LIMITS.max_block_output, raw0)
        b2 = next(b for b in rep.ok_blocks() if b.hdr.block_id == 2)
        raw2 = decompress(b2.payload, b2.hdr.codec, TILE * TILE * 3,
                          DEFAULT_LIMITS.max_block_output, raw1)
        self.assertEqual(len(raw2), TILE * TILE * 3)

        # 但恢复器不得信任它, 也不得发布它的像素
        res = recover(damaged)
        self.assertEqual(res.status[2], UNTRUSTED)
        for r in range(TILE):
            row = r * W
            self.assertEqual(sum(res.valid[row + 2 * TILE:row + 3 * TILE]), 0)

    def test_restart_damaged_isolates_chain(self):
        """重启信息受损: 该重启链被隔离, 较新重启处继续恢复。"""
        inj = Injector(self.data)
        rep = inj.damage_restart(1)  # 第二个锚块 = 块 3
        self.assertEqual(rep["block"], 3)
        res = recover(inj.bytes())
        st = res.status
        self.assertEqual(st[3], CORRUPT)
        self.assertEqual(st[4], UNTRUSTED)
        self.assertEqual(st[5], UNTRUSTED)
        self.assertEqual(st[0], OK)
        self.assertEqual(st[1], OK)
        self.assertEqual(st[2], OK)
        for bid in range(6, 12):  # 下一行有自己的重启块
            self.assertEqual(st[bid], OK)
        self.assertEqual(tile_bytes(res.pixels, 0, 1), tile_bytes(self.rgb, 0, 1))

    def test_duplicate_identical_deduped(self):
        inj = Injector(self.data)
        inj.duplicate_block(0, mutate=False)
        res = recover(inj.bytes())
        self.assertEqual(res.counts.get(OK), TILE_COUNT)
        self.assertTrue(any("重复" in w for w in res.warnings))

    def test_duplicate_conflict_quarantined(self):
        """重复块身份且内容不一致: 该身份不可信, 依赖者受牵连。"""
        inj = Injector(self.data)
        inj.duplicate_block(0, mutate=True)
        res = recover(inj.bytes())
        st = res.status
        self.assertEqual(st[0], CONFLICT)
        self.assertEqual(st[1], UNTRUSTED)
        self.assertEqual(st[2], UNTRUSTED)
        self.assertEqual(st[3], OK)
        self.assertEqual(res.counts.get(OK), TILE_COUNT - 3)

    def test_truncation(self):
        inj = Injector(self.data)
        inj.truncate_at_block(TILES_X * 2)  # 从第 3 行起截断
        res = recover(inj.bytes())
        for bid in range(TILES_X * 2):
            self.assertEqual(res.status[bid], OK)
        for bid in range(TILES_X * 2, TILE_COUNT):
            self.assertEqual(res.status[bid], MISSING)
        self.assertAlmostEqual(sum(res.valid) / len(res.valid), 0.5)
        self.assertTrue(any("缺失" in w for w in res.warnings))

    def test_truncation_mid_block(self):
        """截断落在块中间: 末尾不可验证区域被记录, 前部块正常。"""
        rep0 = scan(self.data)
        b12 = next(b for b in rep0.ok_blocks() if b.hdr.block_id == 12)
        inj = Injector(self.data)
        inj.truncate_at(b12.hdr.hdr_off + 7)  # 切在块 12 的块头中间
        res = recover(inj.bytes())
        for bid in range(12):
            self.assertEqual(res.status[bid], OK)
        for bid in range(12, TILE_COUNT):
            self.assertEqual(res.status[bid], MISSING)
        self.assertTrue(any("无法验证区域" in w for w in res.warnings))

    def test_drop_block_resyncs_and_stale_index(self):
        """缺块: 后续块经完整校验重同步; 过期索引只告警不误导。"""
        inj = Injector(self.data)
        inj.drop_block(4)
        damaged = inj.bytes()
        res = recover(damaged)
        st = res.status
        self.assertEqual(st[4], MISSING)
        self.assertEqual(st[5], UNTRUSTED)
        self.assertEqual(st[3], OK)
        for bid in range(6, TILE_COUNT):
            self.assertEqual(st[bid], OK)
        self.assertTrue(any("索引" in w for w in res.warnings))
        self.assertEqual(tile_bytes(res.pixels, 5, 1), tile_bytes(self.rgb, 5, 1))

    def test_index_corruption_falls_back_to_scan(self):
        inj = Injector(self.data)
        inj.corrupt_index()
        res = recover(inj.bytes())
        self.assertTrue(any("索引" in w for w in res.warnings))
        self.assertEqual(res.counts.get(OK), TILE_COUNT)
        self.assertEqual(bytes(res.pixels), bytes(self.rgb))

    def test_fake_resync_never_publishes_pixels(self):
        """在损坏缺口里埋入多个相似 magic: 未通过完整校验不得发布像素。"""
        rep0 = scan(self.data)
        b1 = next(b for b in rep0.ok_blocks() if b.hdr.block_id == 1)
        off, n = b1.hdr.hdr_off, b1.hdr.total_len
        junk = (b"BLK1" + b"\x11" * 26 + b"BLK1" + b"\x22" * 40) * 8
        junk = junk[:n].ljust(n, b"\x33")
        damaged = bytes(self.data[:off]) + junk + bytes(self.data[off + n:])

        res = recover(damaged)
        ok_ids = {b.hdr.block_id for b in scan(damaged).ok_blocks()}
        self.assertEqual(ok_ids,
                         (set(range(TILE_COUNT)) | {fmt.INDEX_BLOCK_ID}) - {1})
        self.assertEqual(res.status[1], MISSING)
        self.assertEqual(res.status[2], UNTRUSTED)
        for r in range(TILE):
            row = r * W
            self.assertEqual(sum(res.valid[row + TILE:row + 3 * TILE]), 0)

    def test_header_damage_is_total_failure(self):
        """文件头损坏无法定位网格, 属整体失败, 与局部恢复明确区分。"""
        data = bytearray(self.data)
        data[10] ^= 0xFF
        with self.assertRaises(ContainerError):
            recover(bytes(data))


if __name__ == "__main__":
    unittest.main()
