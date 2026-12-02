"""第 1 层 · 字节解析: 容器字节 -> ParsedContainer。

扫描是权威来源: 索引只作交叉校验的提示。重同步只在候选块通过
magic + 头 CRC + 长度边界 + 负载 CRC 全部检查后才接受, 绝不从任意
相似字节处猜测边界。本层不依赖图像窗口/tkinter, 可对完整字节或
任意切分的分段输入独立运行。

行为与重构前 ric.container.scan 逐行对应(警告文本保持不变),
只是输出从松散的 BlockRec 升级为显式 BlockEvidence 契约。
"""
from collections.abc import Iterable

from .. import format as fmt
from ..format import FormatError, Gap
from ..limits import DEFAULT_LIMITS, Limits
from .contracts import BlockEvidence, ParsedContainer

# 与旧扫描器相同的明确错误原因(同时参与索引交叉校验的判定)
ERR_LENGTH = "负载长度越界或超过上限"
ERR_PAYLOAD_CRC = "负载 CRC 校验失败"


def _validate_block_at(data: bytes, off: int, limits: Limits):
    """完整校验 off 处的候选块; 通过返回 (BlockEvidence, end), 否则 None。"""
    try:
        hdr = fmt.parse_block_header(data, off)
    except FormatError:
        return None
    if hdr.pay_len > limits.max_payload:
        return None
    end = off + hdr.total_len
    if end > len(data):
        return None
    payload = data[off + fmt.BLOCK_HDR_LEN:end]
    if fmt.crc32(payload) != hdr.pay_crc:
        return None
    return BlockEvidence(hdr, True, payload=payload), end


def _resync(data: bytes, start: int, limits: Limits):
    """从 start 起寻找下一个能通过全部校验的块, 返回 (evidence, end) 或 None。"""
    pos = start
    attempts = 0
    while attempts < limits.max_resync_attempts:
        cand = data.find(fmt.MAGIC_BLOCK, pos)
        if cand < 0:
            return None
        attempts += 1
        got = _validate_block_at(data, cand, limits)
        if got is not None:
            return got
        pos = cand + 1
    return None


def parse_container(data: bytes, limits: Limits = DEFAULT_LIMITS) -> ParsedContainer:
    """解析完整容器字节。

    文件头损坏(magic/CRC/网格非法)抛 fmt.ContainerError —— 头部含网格参数,
    属整体失败, 与块级局部损坏明确区分(兼容入口保持同一异常)。
    """
    header = fmt.parse_header(data)
    parsed = ParsedContainer(header=header)
    pos = fmt.HEADER_LEN
    n = len(data)
    while pos < n:
        if len(parsed.evidence) >= limits.max_blocks:
            parsed.warnings.append(f"块数量超过上限 {limits.max_blocks}, 扫描中止")
            break
        if pos + fmt.BLOCK_HDR_LEN > n:
            parsed.gaps.append(Gap(pos, n - pos))
            break
        try:
            hdr = fmt.parse_block_header(data, pos)
        except FormatError:
            got = _resync(data, pos + 1, limits)
            if got is None:
                parsed.gaps.append(Gap(pos, n - pos))
                break
            rec, end = got
            parsed.gaps.append(Gap(pos, rec.hdr.hdr_off - pos))
            parsed.evidence.append(rec)
            pos = end
            continue
        end = pos + hdr.total_len
        if hdr.pay_len > limits.max_payload or end > n:
            # 头 CRC 通过说明头完整, 但长度越界/超限: 记录失败块后重同步
            parsed.evidence.append(BlockEvidence(hdr, False, ERR_LENGTH))
            got = _resync(data, pos + 1, limits)
            if got is None:
                parsed.gaps.append(Gap(pos, n - pos))
                break
            rec, end2 = got
            parsed.gaps.append(Gap(pos, rec.hdr.hdr_off - pos))
            parsed.evidence.append(rec)
            pos = end2
            continue
        payload = data[pos + fmt.BLOCK_HDR_LEN:end]
        if fmt.crc32(payload) != hdr.pay_crc:
            # 边界/长度可信(头 CRC 通过), 仅负载损坏: 精确跳过本块
            parsed.evidence.append(BlockEvidence(hdr, False, ERR_PAYLOAD_CRC))
        else:
            parsed.evidence.append(BlockEvidence(hdr, True, payload=payload))
        pos = end

    if parsed.gaps and parsed.gaps[-1].off + parsed.gaps[-1].length == n:
        parsed.truncated = True
    for g in parsed.gaps:
        parsed.warnings.append(f"无法验证区域: 偏移 {g.off} 起 {g.length} 字节")

    tile_count = header.tiles_x * header.tiles_y
    found = {b.block_id for b in parsed.evidence
             if b.verified and not b.is_index and b.block_id < tile_count}
    if len(found) < tile_count:
        parsed.warnings.append(f"{tile_count - len(found)} 个数据块缺失或不可验证")

    _cross_check_index(data, parsed)
    return parsed


def parse_segments(segments: Iterable[bytes],
                   limits: Limits = DEFAULT_LIMITS) -> ParsedContainer:
    """对分段到达的输入(任意切分的字节块序列)做与完整字节完全相同的解析。

    解析层不持有跨调用游标: 分段只在本函数内拼接为一次性字节视图,
    随后走同一个 parse_container 路径。
    """
    return parse_container(b"".join(bytes(seg) for seg in segments), limits)


def _cross_check_index(data: bytes, parsed: ParsedContainer) -> None:
    idx = next((b for b in parsed.evidence
                if b.verified and b.is_index
                and b.block_id == fmt.INDEX_BLOCK_ID), None)
    if idx is None:
        parsed.warnings.append("索引块缺失或损坏, 以顺序扫描结果为准")
        return
    try:
        parsed.index_entries = fmt.parse_index(idx.payload)
    except FormatError as exc:
        parsed.warnings.append(f"索引解析失败({exc}), 以顺序扫描结果为准")
        return
    want = {(e[0], e[2], e[3]) for e in parsed.index_entries}
    # 负载 CRC 失败但头 CRC 通过的块, 其边界/长度仍然可信, 参与比对
    got = {(b.block_id, b.hdr.hdr_off, b.hdr.total_len)
           for b in parsed.evidence
           if not b.is_index
           and (b.verified or b.error == ERR_PAYLOAD_CRC)}
    if want != got:
        parsed.warnings.append(
            f"索引与扫描结果不一致(索引 {len(want)} 项/扫描 {len(got)} 项), "
            "索引可能损坏或过期, 以扫描为准")
