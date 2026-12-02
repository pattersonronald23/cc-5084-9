"""质量统计: 占位值不参与, 只覆盖有效像素。"""
import unittest

from helpers import TILE_COUNT, fixture

from ric.corrupt import Injector
from ric.imaging import PLACEHOLDER_A, PLACEHOLDER_B, apply_placeholder
from ric.quality import coverage, psnr
from ric.recovery import OK, recover


class TestQuality(unittest.TestCase):
    def setUp(self):
        self.rgb, self.data = fixture()

    def test_psnr_only_over_valid_pixels(self):
        inj = Injector(self.data)
        inj.trash_block(1)
        res = recover(inj.bytes())
        # 有效区域与原始逐位一致 → PSNR 无穷
        self.assertEqual(psnr(self.rgb, res.pixels, res.valid), float("inf"))
        self.assertAlmostEqual(coverage(res.valid), (TILE_COUNT - 2) / TILE_COUNT)

    def test_placeholder_never_enters_stats(self):
        """显示副本画了占位棋盘格, 但统计仍只算有效像素。"""
        inj = Injector(self.data)
        inj.trash_block(1)
        res = recover(inj.bytes())
        display = apply_placeholder(res.width, res.height, res.pixels, res.valid)
        # 占位色确实出现在无效区域(显示端标记真实存在)
        a = bytes(PLACEHOLDER_A)
        b = bytes(PLACEHOLDER_B)
        off = (0 * res.width + 20) * 3  # 块 1 区域内
        self.assertIn(bytes(display[off:off + 3]), (a, b))
        # 用显示副本做统计, 结果与未占位时一致 → 占位值未参与
        self.assertEqual(psnr(self.rgb, display, res.valid), float("inf"))
        # 若错误地把占位值纳入统计, PSNR 会显著变差(对照证明区分有效)
        full_mask = bytearray(b"\x01" * len(res.valid))
        self.assertLess(psnr(self.rgb, display, full_mask), 40.0)

    def test_no_valid_pixels(self):
        self.assertIsNone(psnr(self.rgb, self.rgb, bytearray(len(self.rgb) // 3)))

    def test_pristine_full_coverage(self):
        res = recover(self.data)
        self.assertEqual(res.counts.get(OK), TILE_COUNT)
        self.assertEqual(coverage(res.valid), 1.0)


if __name__ == "__main__":
    unittest.main()
