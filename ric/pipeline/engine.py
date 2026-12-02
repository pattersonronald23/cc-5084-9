"""管线引擎: 按固定顺序串联五个层, 产出 PipelineReport 与兼容 RecoveryResult。

状态合并顺序严格保持重构前 recover() 的可恢复范围:
  种子(政策层) -> 信任传播降级 -> 解码显式拒绝降级 -> 装配覆盖冲突降级。
警告顺序同样保持: 解析警告 + 政策备注 + 逐块解码警告(按 bid 升序)
+ 装配冲突警告。任何层都不会把未验证像素写入有效掩膜。
"""
from ..limits import DEFAULT_LIMITS, Limits
from .assemble_layer import assemble_image
from .contracts import (COVERAGE, OK, RecoveryResult, PipelineReport)
from .decode_layer import decode_trusted
from .parse_layer import parse_container
from .policy_layer import resolve_identities
from .trust_layer import build_graph, propagate_trust


def _decode_warning(bid: int, rej) -> str:
    if rej.category == "resource":
        return f"块 {bid} 触发资源上限: {rej.detail}"
    if rej.category == "dependency":
        return f"块 {bid} 的依赖不可用: {rej.detail}"
    return f"块 {bid} 解码失败: {rej.detail}"


def run_pipeline(data: bytes, limits: Limits = DEFAULT_LIMITS) -> PipelineReport:
    parsed = parse_container(data, limits)
    hdr = parsed.header
    tile_count = hdr.tiles_x * hdr.tiles_y

    identities = resolve_identities(parsed, tile_count)
    graph = build_graph(identities)
    trust = propagate_trust(identities, graph, limits)
    decode = decode_trusted(identities, trust, hdr, limits)
    assembly = assemble_image(hdr, decode)

    status = [identities.seed(bid) for bid in range(tile_count)]
    warnings = list(parsed.warnings) + list(identities.notes)

    # 信任传播结论: 种子 OK 但图上不可信 -> 依赖受牵连
    for bid in range(tile_count):
        if status[bid] == OK and not trust.is_trusted(bid):
            status[bid] = "untrusted"

    # 重建层的显式失败结果(仅作用于实际尝试解码的可信块)
    for bid in sorted(decode.rejections):
        rej = decode.rejections[bid]
        status[bid] = rej.status
        warnings.append(_decode_warning(bid, rej))

    # 装配层覆盖冲突: 已解码但覆盖检查失败的块不发布像素
    for bid, message in sorted(assembly.coverage_rejections.items()):
        status[bid] = COVERAGE
        warnings.append(f"块 {bid} 覆盖冲突: {message}")

    counts: dict[str, int] = {}
    for code in status:
        counts[code] = counts.get(code, 0) + 1

    result = RecoveryResult(
        width=hdr.width, height=hdr.height, tile=hdr.tile,
        tiles_x=hdr.tiles_x, tiles_y=hdr.tiles_y,
        pixels=assembly.pixels, valid=assembly.valid,
        status=status, warnings=warnings, counts=counts)
    return PipelineReport(parsed=parsed, identities=identities, graph=graph,
                           trust=trust, decode=decode, assembly=assembly,
                           result=result, limits=limits)


def recover(data: bytes, limits: Limits = DEFAULT_LIMITS) -> RecoveryResult:
    """兼容入口: 与重构前 ric.recovery.recover 同签名/同返回类型。"""
    return run_pipeline(data, limits).result
