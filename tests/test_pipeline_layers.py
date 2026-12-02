"""分层管线契约测试: 每层的类型化输入/输出、覆盖冲突、显式失败传播、
分段输入独立性, 以及兼容入口与新管线的一致性。"""
import unittest
import zlib

from helpers import TILE, TILE_COUNT, fixture

from ric import format as fmt
from ric.limits import Limits
from ric.pipeline import (COVERAGE, OK, REJECT_CODEC, REJECT_RESOURCE,
                          run_pipeline)
from ric.pipeline.assemble_layer import assemble_image
from ric.pipeline.decode_layer import decode_trusted
from ric.pipeline.parse_layer import parse_container, parse_segments
from ric.pipeline.policy_layer import resolve_identities
from ric.pipeline.trust_layer import build_graph, propagate_trust
from ric.recovery import recover as compat_recover

TB = TILE * TILE * 3


def build_container(blocks, w=48, h=16, tile=16, restart=3):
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
                                             restart, idx_off, len(idx))
    return bytes(blob)


def raw_pattern(seed=0x55):
    return bytes((i * seed + 1) & 0xFF for i in range(TB))


class TestLayerContracts(unittest.TestCase):
    def setUp(self):
        self.rgb, self.data = fixture()

    def test_layer_outputs_have_explicit_types(self):
        parsed = parse_container(self.data)
        self.assertEqual(parsed.header.tiles_x * parsed.header.tiles_y,
                         TILE_COUNT)
        self.assertTrue(all(hasattr(e, "verified") for e in parsed.evidence))
        self.assertTrue(any(e.is_index for e in parsed.evidence))

        table = resolve_identities(parsed, TILE_COUNT)
        self.assertEqual(len(table.choices), TILE_COUNT)
        self.assertEqual(table.seed(0), OK)

        graph = build_graph(table)
        self.assertIsNone(graph.dependencies(0))  # 行首锚块
        self.assertEqual(graph.dependencies(1), 0)  # delta 显式依赖

        trust = propagate_trust(table, graph, Limits())
        self.assertTrue(trust.is_trusted(0))
        self.assertEqual(len(trust.trusted_bids), TILE_COUNT)

        decoded = decode_trusted(table, trust, parsed.header, Limits())
        self.assertEqual(set(decoded.tiles), set(range(TILE_COUNT)))
        self.assertEqual(decoded.rejections, {})

        assembly = assemble_image(parsed.header, decoded)
        self.assertEqual(assembly.placed, list(range(TILE_COUNT)))
        self.assertEqual(bytes(assembly.pixels), bytes(self.rgb))
        self.assertEqual(sum(assembly.valid), len(assembly.valid))

    def test_engine_matches_compat_entry(self):
        report = run_pipeline(self.data)
        legacy = compat_recover(self.data)
        self.assertEqual(report.result.status, legacy.status)
        self.assertEqual(report.result.counts, legacy.counts)
        self.assertEqual(bytes(report.result.pixels), bytes(legacy.pixels))
        self.assertEqual(report.result.warnings, legacy.warnings)
        # 会话/窗口可直接拿到分层诊断
        self.assertIsInstance(report.diagnostics(), list)

    def test_segmented_input_identical_to_full_parse(self):
        chunks = [self.data[i:i + n] for i, n in
                  [(0, 1), (1, 37), (38, 256), (294, 7), (301, len(self.data))]]
        chunks = [c for c in chunks if c]
        full = parse_container(self.data)
        segmented = parse_segments(iter(chunks))
        self.assertEqual(segmented.warnings, full.warnings)
        self.assertEqual(len(segmented.evidence), len(full.evidence))
        for a, b in zip(segmented.evidence, full.evidence):
            self.assertEqual(a.hdr.hdr_off, b.hdr.hdr_off)
            self.assertEqual(a.verified, b.verified)
            self.assertEqual(a.error, b.error)
            self.assertEqual(a.payload, b.payload)

    def test_parser_layer_is_headless(self):
        # 解析层模块不得依赖 tkinter/会话/成像窗口
        import ric.pipeline.parse_layer as pl
        self.assertFalse(hasattr(pl, "tk"))
        parsed = pl.parse_container(self.data)
        self.assertIsNotNone(parsed.header)


class TestCoverageConflict(unittest.TestCase):
    def test_declared_coordinate_mismatch_rejected_by_assembly(self):
        raw = raw_pattern()
        # bid=0 的身份网格单元是 (0,0), 但块头声明坐标 (1,0): 覆盖冲突
        data = build_container([
            (0, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 1, 0, fmt.DEP_NONE,
             zlib.compress(raw)),
            (1, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 1, 0, fmt.DEP_NONE,
             zlib.compress(raw)),
        ], w=32, h=16)
        report = run_pipeline(data)
        res = report.result
        self.assertEqual(res.status[0], COVERAGE)
        self.assertEqual(res.status[1], OK)
        self.assertIn(0, report.assembly.coverage_rejections)
        self.assertTrue(any(i.kind == "coordinate_mismatch"
                            for i in report.assembly.issues))
        # 冲突块像素绝不发布: 块0 区域全 0/无效; 块1 逐点正确
        for y in range(TILE):
            row = y * 32
            self.assertEqual(sum(res.valid[row:row + TILE]), 0)
            off = (row + TILE) * 3
            self.assertEqual(bytes(res.pixels[off:off + TILE * 3]),
                             raw[y * TILE * 3:(y + 1) * TILE * 3])
        self.assertTrue(any("覆盖冲突" in w for w in res.warnings))


class TestExplicitFailures(unittest.TestCase):
    def test_crc_valid_but_broken_stream_is_typed_rejection(self):
        """CRC 有效但压缩流损坏: 解码层返回显式 codec 拒绝, 不再隐式吞掉。"""
        raw = raw_pattern()
        broken = b"this is not a zlib stream" * 4
        data = build_container([
            (0, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 0, 0, fmt.DEP_NONE, broken),
            (1, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 1, 0, fmt.DEP_NONE,
             zlib.compress(raw)),
        ], w=32, h=16)
        parsed = parse_container(data)
        self.assertTrue(parsed.evidence[0].verified)  # 完整性证据通过
        report = run_pipeline(data)
        rej = report.decode.rejections.get(0)
        self.assertIsNotNone(rej)
        self.assertEqual(rej.category, REJECT_CODEC)
        self.assertEqual(rej.status, "untrusted")
        self.assertEqual(rej.source, "error")  # zlib.error 类型名
        self.assertEqual(report.result.status[0], "untrusted")
        self.assertEqual(report.result.status[1], OK)
        self.assertTrue(any("块 0 解码失败" in w for w in report.result.warnings))
        # 坏块没有任何像素进入装配
        for y in range(TILE):
            self.assertEqual(sum(report.result.valid[y * 32:y * 32 + TILE]), 0)

    def test_resource_rejection_is_typed(self):
        bomb = zlib.compress(b"\0" * (TB * 64))
        raw = raw_pattern(0x21)
        data = build_container([
            (0, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 0, 0, fmt.DEP_NONE, bomb),
            (1, fmt.TYPE_ANCHOR, fmt.CODEC_ZLIB, 1, 0, fmt.DEP_NONE,
             zlib.compress(raw)),
        ], w=32, h=16)
        report = run_pipeline(data)
        rej = report.decode.rejections[0]
        self.assertEqual(rej.category, REJECT_RESOURCE)
        self.assertEqual(rej.status, "resource")
        self.assertEqual(report.result.status[0], "resource")
        self.assertEqual(report.result.status[1], OK)


if __name__ == "__main__":
    unittest.main()
