"""RIC 分层恢复管线。

公开契约:
    run_pipeline(data, limits) -> PipelineReport   # 分层总报告(含各层类型化输出)
    recover(data, limits)      -> RecoveryResult   # 兼容入口(同 ric.recovery.recover)

各层可独立使用:
    parse_container / parse_segments   字节解析层(无窗口、可处理分段输入)
    resolve_identities                 坏块政策层(身份归并)
    build_graph / propagate_trust      依赖检查层(先图后传播)
    decode_trusted / TileDecoder       重建层(显式逐块失败)
    assemble_image                     图像装配层(覆盖冲突检查)
"""
from .contracts import (COVERAGE, CONFLICT, CORRUPT, MISSING, OK,
                        REJECT_CODEC, REJECT_DEPENDENCY, REJECT_RESOURCE,
                        RESOURCE, UNTRUSTED, STATUS_NAMES, Assembly,
                        AssemblyIssue, BlockEvidence, DecodeReport, DecodedTile,
                        DependencyGraph, IdentityChoice, IdentityTable,
                        ParsedContainer, PipelineReport, RecoveryResult,
                        TileRejection, TrustReport, TrustVerdict)
from .assemble_layer import assemble_image
from .decode_layer import TileDecoder, decode_trusted
from .engine import recover, run_pipeline
from .parse_layer import parse_container, parse_segments
from .policy_layer import resolve_identities
from .trust_layer import build_graph, propagate_trust

__all__ = [
    "run_pipeline", "recover",
    "parse_container", "parse_segments",
    "resolve_identities",
    "build_graph", "propagate_trust",
    "decode_trusted", "TileDecoder",
    "assemble_image",
    "PipelineReport", "RecoveryResult",
    "ParsedContainer", "BlockEvidence",
    "IdentityTable", "IdentityChoice",
    "DependencyGraph", "TrustReport", "TrustVerdict",
    "DecodeReport", "DecodedTile", "TileRejection",
    "Assembly", "AssemblyIssue",
    "OK", "CORRUPT", "MISSING", "CONFLICT", "UNTRUSTED", "RESOURCE",
    "COVERAGE", "STATUS_NAMES",
    "REJECT_RESOURCE", "REJECT_DEPENDENCY", "REJECT_CODEC",
]
