"""第 4 层 · 重建: 按信任报告选择恢复路径, 受限逐块解码。

只解码 TrustReport 认定可信的身份; 增量块以依赖块的解码字节为 zlib
字典, 成功块进入缓存(同一块只解压一次), 累计输出受 max_total_output
约束。每个块的失败都返回显式 TileRejection(类别 + 底层消息 + 异常类型),
不再在恢复循环里被 `except` 隐式吞成一个状态。

失败分类与重构前的控制流逐一对应:
  * 本块解压抛 ResourceExceeded      -> RESOURCE / resource
  * 依赖解码失败(含依赖侧超限/链过深) -> UNTRUSTED / dependency
  * 压缩流/数据错误(ValueError 等)   -> UNTRUSTED / codec
"""
import zlib

from ..codec import decompress
from ..format import FileHeader
from ..limits import Limits, ResourceExceeded
from .contracts import (REJECT_CODEC, REJECT_DEPENDENCY, REJECT_RESOURCE,
                        DecodeReport, DecodedTile, IdentityTable,
                        TileRejection, TrustReport, UNTRUSTED, RESOURCE)


class _DependencyUnavailable(Exception):
    """依赖字典无法重建(对应旧恢复器内部 DependencyFailed)。"""


class TileDecoder:
    """单次管线运行内的有缓存解码器; 不共享任何跨运行全局状态。"""

    def __init__(self, table: IdentityTable, header: FileHeader,
                 limits: Limits):
        self.table = table
        self.header = header
        self.limits = limits
        self.tile_bytes = header.tile * header.tile * 3
        self._cache: dict[int, bytes] = {}
        self.total_output = 0

    def _dep_of(self, bid: int) -> int | None:
        rec = self.table.candidate(bid)
        if rec is None or rec.hdr.btype != 2:  # TYPE_DELTA
            return None
        return rec.dep_id

    def _decode_chain(self, bid: int, depth: int) -> bytes:
        if bid in self._cache:
            return self._cache[bid]
        if depth > self.limits.max_dep_depth:
            raise _DependencyUnavailable("依赖链过深")
        rec = self.table.candidate(bid)
        dep = self._dep_of(bid)
        zdict = None
        if dep is not None:
            try:
                zdict = self._decode_chain(dep, depth + 1)
            except ResourceExceeded as exc:
                # 依赖侧触发资源上限: 对当前块表现为字典不可用
                raise _DependencyUnavailable(str(exc)) from exc
        raw = decompress(rec.payload, rec.hdr.codec, self.tile_bytes,
                         self.limits.max_block_output, zdict)
        self.total_output += len(raw)
        if self.total_output > self.limits.max_total_output:
            raise ResourceExceeded("累计解压输出超过上限")
        self._cache[bid] = raw
        return raw

    def decode_one(self, bid: int) -> DecodedTile | TileRejection:
        try:
            raw = self._decode_chain(bid, 0)
        except _DependencyUnavailable as exc:
            return TileRejection(bid=bid, status=UNTRUSTED,
                                 category=REJECT_DEPENDENCY, detail=str(exc),
                                 source=type(exc).__name__)
        except ResourceExceeded as exc:
            return TileRejection(bid=bid, status=RESOURCE,
                                 category=REJECT_RESOURCE, detail=str(exc),
                                 source=type(exc).__name__)
        except (ValueError, KeyError, zlib.error) as exc:
            return TileRejection(bid=bid, status=UNTRUSTED,
                                 category=REJECT_CODEC, detail=str(exc),
                                 source=type(exc).__name__)
        rec = self.table.candidate(bid)
        return DecodedTile(bid=bid, raw=raw,
                          declared_tx=rec.hdr.tile_x,
                          declared_ty=rec.hdr.tile_y)


def decode_trusted(table: IdentityTable, trust: TrustReport,
                   header: FileHeader,
                   limits: Limits) -> DecodeReport:
    """按 bid 升序对可信身份执行解码(与旧恢复循环顺序一致)。"""
    decoder = TileDecoder(table, header, limits)
    report = DecodeReport()
    for bid in trust.trusted_bids:
        outcome = decoder.decode_one(bid)
        if isinstance(outcome, DecodedTile):
            report.tiles[bid] = outcome
        else:
            report.rejections[bid] = outcome
    report.total_output = decoder.total_output
    return report
