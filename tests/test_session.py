"""损伤重建会话(GUI 核心)的端到端流程。"""
import os
import tempfile
import unittest

from helpers import TILE, TILE_COUNT, W, fixture

from ric.corrupt import Injector
from ric.imaging import PLACEHOLDER_A, PLACEHOLDER_B, read_ppm
from ric.recovery import CORRUPT, OK, UNTRUSTED
from ric.session import DamageSession, SessionError


class TestSession(unittest.TestCase):
    def setUp(self):
        self.rgb, self.data = fixture()
        fd, self.path = tempfile.mkstemp(suffix=".ric")
        with os.fdopen(fd, "wb") as fh:
            fh.write(self.data)
        self.addCleanup(os.unlink, self.path)

    def test_full_flow(self):
        sess = DamageSession.open(self.path)
        # 完整容器打开即有参考(来自真实解码)
        self.assertIsNotNone(sess.reference_ppm())
        self.assertEqual(len(sess.block_rows()), TILE_COUNT + 1)  # 含索引块

        sess.select(1)
        rep = sess.inject("trash")
        self.assertEqual(rep["block"], 1)
        res = sess.recover()
        self.assertEqual(res.status[1], CORRUPT)
        self.assertEqual(res.status[2], UNTRUSTED)
        self.assertEqual(res.status[0], OK)

        st = sess.stats()
        self.assertTrue(st.reference)
        self.assertAlmostEqual(st.coverage, (TILE_COUNT - 2) / TILE_COUNT)
        self.assertEqual(st.psnr, float("inf"))

        # 显示输出: 有效区是真实像素, 无效区是占位棋盘格
        w, h, disp = read_ppm(sess.recovered_ppm())
        good = (2 * w + 2) * 3           # 块 0 内一点
        self.assertEqual(bytes(disp[good:good + 3]),
                         bytes(self.rgb[good:good + 3]))
        bad = (2 * w + TILE + 2) * 3     # 块 1 内一点
        self.assertIn(bytes(disp[bad:bad + 3]),
                      (bytes(PLACEHOLDER_A), bytes(PLACEHOLDER_B)))

        sess.reset()
        res = sess.recover()
        self.assertEqual(res.counts.get(OK), TILE_COUNT)

    def test_inject_requires_selection(self):
        sess = DamageSession.open(self.path)
        with self.assertRaises(SessionError):
            sess.inject("trash")

    def test_stats_requires_recover(self):
        sess = DamageSession.open(self.path)
        with self.assertRaises(SessionError):
            sess.stats()

    def test_open_damaged_has_no_reference(self):
        inj = Injector(self.data)
        inj.trash_block(0)
        fd, path = tempfile.mkstemp(suffix=".ric")
        with os.fdopen(fd, "wb") as fh:
            fh.write(inj.bytes())
        self.addCleanup(os.unlink, path)
        sess = DamageSession.open(path)
        self.assertIsNone(sess.reference_ppm())
        sess.recover()
        st = sess.stats()
        self.assertFalse(st.reference)
        self.assertIsNone(st.psnr)


if __name__ == "__main__":
    unittest.main()
