"""分层恢复管线的接口契约。

管线把原来 monolithic 的 ``ric.recovery.recover`` 拆成四个独立层, 每层的
输入/输出/失败结果都是显式类型:

    字节解析层  parse_layer.parse_container
        bytes + Limits -> ParsedContainer
        (文件头损坏抛 format.ContainerError, 属整体失败; 块级问题落为证据)

    坏块政策层  policy_layer.resolve_identities
        ParsedContainer -> IdentityTable
        (按身份归并: 同内容副本去重 / 异内容冲突 / 损坏 vs 缺失种子)

    依赖检查层  trust_layer.propagate_trust
        IdentityTable + DependencyGraph -> TrustReport
        (依赖图先于恢复路径装配; 环/过深/依赖不可信 -> 显式裁决)

    重建层      decode_layer.decode_trusted
        IdentityTable + TrustReport + FileHeader -> DecodeReport
        (逐块受限解码; 每个失败是 TileRejection 数据, 不再被捕获后吞掉)

    图像装配层  assemble_layer.assemble_image
        FileHeader + DecodeReport -> Assembly
        (只写已验证块; 用已验证块检查坐标/覆盖冲突; 输出像素与逐像素掩膜)

engine.run_pipeline 串联各层并映射为兼容的 RecoveryResult;
``ric.recovery.recover`` 是保留的兼容入口。
"""
from dataclasses import dataclass, field

from .. import format as fmt
from ..format import FileHeader, BlockHeader  # noqa: F401  (类型再导出)

# ---- 块状态词表(字符串值即历史报告/JSON 中的状态码, 不得改名) ----
OK = "ok"
CORRUPT = "corrupt"          # 块在但完整性校验失败
MISSING = "missing"          # 块缺失(被删除/截断/落入不可验证区域)
CONFLICT = "conflict"        # 重复身份且内容不一致
UNTRUSTED = "untrusted"      # 自身可解但依赖链受损
RESOURCE = "resource"       # 触发资源上限被拒绝
COVERAGE = "coverage_conflict"  # 已验证块的声明坐标/覆盖与身份网格冲突

STATUS_NAMES = {
    OK: "有效",
    CORRUPT: "损坏",
    MISSING: "缺失",
    CONFLICT: "身份冲突",
    UNTRUSTED: "依赖受牵连",
    RESOURCE: "超限拒绝",
    COVERAGE: "覆盖冲突",
}

# 解码层失败类别(机器可读); 映射到最终块状态并生成明确警告。
REJECT_RESOURCE = "resource"      # 本块解压触发资源上限 -> RESOURCE
REJECT_DEPENDENCY = "dependency"   # 字典来源(依赖)不可用 -> UNTRUSTED
REJECT_CODEC = "codec"           # 压缩流/数据本身无法解码 -> UNTRUSTED


@dataclass
class RecoveryResult:
    """兼容形状的最终恢复结果(与重构前 ric.recovery.RecoveryResult 同字段)。"""
    width: int
    height: int
    tile: int
    tiles_x: int
    tiles_y: int
    pixels: bytearray          # 有效块已写入真实像素; 无效块为 0
    valid: bytearray           # 每像素 0/1 有效标记
    status: list               # 每块状态, 见 STATUS_*
    warnings: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)

    def tile_status(self, tx: int, ty: int) -> str:
        return self.status[ty * self.tiles_x + tx]


# ---- 第 1 层: 字节解析证据 ----

@dataclass(frozen=True)
class BlockEvidence:
    """单个块段的解析与完整性证据。

    verified=True 表示 magic、块头 CRC、长度边界、负载 CRC 全部通过,
    payload 可用; 否则 error 给出明确原因, payload 为 None。
    """
    hdr: BlockHeader
    verified: bool
    error: str | None = None
    payload: bytes | None = None

    @property
    def block_id(self) -> int:
        return self.hdr.block_id

    @property
    def dep_id(self) -> int | None:
        """归一化后的依赖 id; DEP_NONE 归为 None。"""
        return None if self.hdr.dep_id == 0xFFFFFFFF else self.hdr.dep_id

    @property
    def is_index(self) -> bool:
        return self.hdr.btype == fmt.TYPE_INDEX

    @property
    def payload_off(self) -> int:
        return self.hdr.hdr_off + fmt.BLOCK_HDR_LEN


@dataclass
class ParsedContainer:
    """解析层输出: 几何头 + 全部块证据 + 缺口 + 索引交叉校验结果。"""
    header: FileHeader
    evidence: list = field(default_factory=list)   # BlockEvidence
    gaps: list = field(default_factory=list)        # Gap
    index_entries: list | None = None
    warnings: list = field(default_factory=list)
    truncated: bool = False


# ---- 第 2 层: 坏块政策 / 身份归并 ----

@dataclass(frozen=True)
class IdentityChoice:
    bid: int
    candidate: BlockEvidence | None   # 被选中的唯一有效副本(冲突/缺失时为 None)
    seed: str                         # OK / CORRUPT / MISSING / CONFLICT
    note: str | None = None


@dataclass
class IdentityTable:
    """按块身份(bid)归并后的政策表: 每个网格身份一个明确选择。"""
    tile_count: int
    choices: dict = field(default_factory=dict)   # bid -> IdentityChoice
    notes: list = field(default_factory=list)      # 去重等政策说明

    def candidate(self, bid: int) -> BlockEvidence | None:
        choice = self.choices.get(bid)
        return choice.candidate if choice else None

    def seed(self, bid: int) -> str:
        return self.choices[bid].seed


# ---- 第 3 层: 依赖图与可信传播 ----

@dataclass(frozen=True)
class DependencyEdge:
    src: int          # 增量块 bid
    dst: int          # 字典来源 dep_id(可能越界, 由裁决层判定)


@dataclass
class DependencyGraph:
    tile_count: int
    edges: list = field(default_factory=list)          # DependencyEdge
    dep_of: dict = field(default_factory=dict)         # bid -> dep_id | None

    def dependencies(self, bid: int) -> int | None:
        return self.dep_of.get(bid)


@dataclass(frozen=True)
class TrustVerdict:
    bid: int
    trusted: bool
    seed: str
    reason: str        # 人读的裁决理由(机器不需要时仍可用于诊断)


@dataclass
class TrustReport:
    graph: DependencyGraph
    verdicts: dict = field(default_factory=dict)      # bid -> TrustVerdict
    trusted_bids: list = field(default_factory=list)  # 按 bid 升序的可信集合

    def is_trusted(self, bid: int) -> bool:
        v = self.verdicts.get(bid)
        return bool(v and v.trusted)


# ---- 第 4 层: 重建(受限解码) ----

@dataclass(frozen=True)
class TileRejection:
    """一个块的解码失败结果(显式类型, 不再被异常捕获隐式吞掉)。"""
    bid: int
    status: str          # 映射到的最终块状态
    category: str        # REJECT_RESOURCE / REJECT_DEPENDENCY / REJECT_CODEC
    detail: str          # 底层错误消息
    source: str | None = None  # 异常类型名


@dataclass
class DecodedTile:
    bid: int
    raw: bytes                 # 恰好 tile*tile*3 的整块原始像素字节
    declared_tx: int           # 块头声明坐标(供装配层覆盖检查)
    declared_ty: int


@dataclass
class DecodeReport:
    tiles: dict = field(default_factory=dict)        # bid -> DecodedTile
    rejections: dict = field(default_factory=dict)   # bid -> TileRejection
    total_output: int = 0


# ---- 第 5 层: 图像装配 ----

@dataclass(frozen=True)
class AssemblyIssue:
    bid: int
    kind: str          # coordinate_mismatch / coverage_overlap / grid_out_of_range
    message: str


@dataclass
class Assembly:
    width: int
    height: int
    tile: int
    tiles_x: int
    tiles_y: int
    pixels: bytearray
    valid: bytearray
    placed: list = field(default_factory=list)                 # 实际写入的 bid
    issues: list = field(default_factory=list)                 # AssemblyIssue
    coverage_rejections: dict = field(default_factory=dict)   # bid -> 原因


# ---- 引擎总报告 ----

@dataclass
class PipelineReport:
    parsed: ParsedContainer
    identities: IdentityTable
    graph: DependencyGraph
    trust: TrustReport
    decode: DecodeReport
    assembly: Assembly
    result: RecoveryResult
    limits: object = None

    @property
    def warnings(self) -> list:
        return self.result.warnings

    def diagnostics(self) -> list:
        """供窗口/批处理展示的分层诊断行: (层, 影响面, 消息)。

        覆盖解析警告、政策种子裁决(损坏/缺失/冲突)、依赖传播降级、
        重建层显式拒绝与装配覆盖冲突; 每行标注影响「有效图像」还是
        「损坏标记」(块级异常两者同时影响)。
        """
        lines = []
        for w in self.parsed.warnings:
            lines.append(("解析", "恢复范围/损坏标记", w))
        for n in self.identities.notes:
            lines.append(("坏块政策", "损坏标记", n))
        for bid in range(self.identities.tile_count):
            choice = self.identities.choices[bid]
            if choice.seed != OK:
                detail = f": {choice.note}" if choice.note else ""
                lines.append(("坏块政策", "有效图像+损坏标记",
                              f"块 {bid} 判定为 {STATUS_NAMES.get(choice.seed, choice.seed)}"
                              f"{detail}"))
            elif not self.trust.is_trusted(bid):
                verdict = self.trust.verdicts[bid]
                lines.append(("依赖检查", "有效图像+损坏标记",
                              f"块 {bid} 依赖受牵连(不可信): {verdict.reason}"))
        for bid, rej in sorted(self.decode.rejections.items()):
            lines.append((f"重建/{rej.category}", "有效图像+损坏标记",
                          f"块 {bid} 解码拒绝({STATUS_NAMES.get(rej.status, rej.status)}): "
                          f"{rej.detail}"))
        for iss in self.assembly.issues:
            lines.append(("装配", "有效图像+损坏标记",
                          f"块 {iss.bid} 覆盖冲突({iss.kind}): {iss.message}"))
        return lines
