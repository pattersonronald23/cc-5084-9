"""往返与真实压缩: 不是画图模拟, 容器里是真压缩数据。"""
import unittest

from helpers import H, TILE_COUNT, W, fixture

from ric.container import scan
from ric.quality import coverage, psnr
from ric.recovery import OK, recover


class TestRoundTrip(unittest.TestCase):
    def test_lossless_roundtrip(self):
        rgb, data = fixture()
        res = recover(data)
        self.assertEqual(res.counts.get(OK), TILE_COUNT)
        self.assertEqual(res.warnings, [])
        self.assertEqual(bytes(res.pixels), bytes(rgb))
        self.assertEqual(coverage(res.valid), 1.0)
        self.assertEqual(psnr(rgb, res.pixels, res.valid), float("inf"))

    def test_real_compression(self):
        rgb, data = fixture()
        self.assertLess(len(data), len(rgb))  # 真压缩: 容器小于原始像素

    def test_index_consistent(self):
        _, data = fixture()
        rep = scan(data)
        self.assertIsNotNone(rep.index_entries)
        self.assertFalse(any("索引" in w for w in rep.warnings))

    def test_edge_tiles_padded_roundtrip(self):
        from ric.container import build_file
        from ric.imaging import make_sample
        w, h = 100, 60  # 不是块长 16 的整数倍
        rgb = make_sample(w, h)
        res = recover(build_file(rgb, w, h, 16, 3))
        self.assertEqual(bytes(res.pixels), bytes(rgb))
        self.assertEqual(coverage(res.valid), 1.0)


if __name__ == "__main__":
    unittest.main()
