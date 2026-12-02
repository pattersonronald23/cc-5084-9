"""差分契约: 固定损伤集合的当前管线输出必须与重构前基线快照逐字段一致。

基线材料 materials/parity/before_snapshot.json 由重构前的单体恢复器生成;
scripts/parity_suite.py 定义同一套固定损伤(有效像素/拒绝位置/资源上限/
逐块区域/警告)。本测试把该差分套件纳入 unittest, 防止后续改动悄悄
扩大或缩小可恢复范围。
"""
import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUITE_PATH = ROOT / "scripts" / "parity_suite.py"
BASELINE = ROOT / "materials" / "parity" / "before_snapshot.json"


def _load_suite():
    spec = importlib.util.spec_from_file_location("parity_suite_contract",
                                                  SUITE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestParityContract(unittest.TestCase):
    def test_fixed_damage_set_matches_before_baseline(self):
        self.assertTrue(BASELINE.exists(), f"缺少基线材料 {BASELINE}")
        suite = _load_suite()
        before = json.loads(BASELINE.read_text(encoding="utf-8"))
        after = suite.capture(verbose=False)
        all_pass, rows = suite.compare(before, after)
        if not all_pass:
            details = []
            for name, ok, diffs in rows:
                if not ok:
                    details.append(f"{name}:\n  " + "\n  ".join(diffs))
            self.fail("固定损伤差分不一致:\n" + "\n".join(details))
        self.assertEqual(len(rows), before["case_count"])

    def test_parity_suite_covers_three_required_dimensions(self):
        suite = _load_suite()
        cases = suite.fixed_cases()
        names = {c[0] for c in cases}
        # 固定集合必须包含: 正常逐块解码、五类演示损伤、资源上限/环/截断
        for required in ("small_pristine", "demo_block_trashed",
                         "demo_missing_block", "demo_truncated",
                         "demo_index_corrupt", "demo_restart_damaged",
                         "resource_bomb", "dependency_cycle",
                         "block_count_cap", "resync_attempts_cap"):
            self.assertIn(required, names)


if __name__ == "__main__":
    unittest.main()
