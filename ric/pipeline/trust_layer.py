"""第 3 层 · 依赖检查: 先装配依赖图, 再在图上做可信传播。

信任规则(与重构前 recovery 内联闭包等价):
  * 身份种子必须为 OK(自身通过全部完整性校验且无身份冲突);
  * 增量块的字典来源 dep_id 必须在网格内、种子不是 CONFLICT,
    且来源本身可信 —— 间接污染沿传递闭包隔离;
  * 依赖环与超过 max_dep_depth 的链一律不可信, 判定必然终止;
  * 较新的重启(anchor, 无依赖)块不受受损链影响。

传播与重建分离: 本层只产出 TrustReport(每个身份的显式裁决与理由),
不做任何解压。
"""
from ..limits import Limits
from .contracts import (CONFLICT, OK, DependencyEdge, DependencyGraph,
                        IdentityTable, TrustReport, TrustVerdict)


def build_graph(table: IdentityTable) -> DependencyGraph:
    graph = DependencyGraph(tile_count=table.tile_count)
    for bid in range(table.tile_count):
        rec = table.candidate(bid)
        dep = None
        if rec is not None and rec.hdr.btype == 2:  # TYPE_DELTA
            dep = rec.dep_id
        graph.dep_of[bid] = dep
        if dep is not None:
            graph.edges.append(DependencyEdge(src=bid, dst=dep))
    return graph


def propagate_trust(table: IdentityTable, graph: DependencyGraph,
                    limits: Limits) -> TrustReport:
    """对每个种子为 OK 的身份运行带环保护的 DFS 裁决。

    state: 0 未访问 / 1 访问中(环) / 2 已定; 与旧实现相同的深度边界。
    """
    tile_count = table.tile_count
    state = [0] * tile_count
    trusted = [False] * tile_count
    reasons: dict[int, str] = {}

    def decide(bid: int, depth: int) -> bool:
        if state[bid] == 2:
            return trusted[bid]
        if state[bid] == 1 or depth > limits.max_dep_depth:
            reasons[bid] = "依赖环或依赖链超过深度上限"
            return False
        state[bid] = 1
        seed = table.seed(bid)
        ok = seed == OK
        reason = "自身完整性校验通过" if ok else f"身份种子状态为 {seed}"
        if ok:
            dep = graph.dependencies(bid)
            if dep is not None:
                if dep >= tile_count:
                    ok = False
                    reason = f"依赖 id {dep} 超出块网格 {tile_count}"
                elif table.seed(dep) == CONFLICT:
                    ok = False
                    reason = f"依赖块 {dep} 存在身份冲突"
                else:
                    dep_ok = decide(dep, depth + 1)
                    if not dep_ok:
                        ok = False
                        reason = reasons.get(dep, f"依赖块 {dep} 不可信")
                    else:
                        reason = f"依赖链 {dep} 可信"
        trusted[bid] = ok
        reasons[bid] = reason
        state[bid] = 2
        return ok

    report = TrustReport(graph=graph)
    for bid in range(tile_count):
        seed = table.seed(bid)
        if seed == OK:
            decide(bid, 0)
        verdict = TrustVerdict(bid=bid, trusted=trusted[bid], seed=seed,
                               reason=reasons.get(bid, "非 OK 种子, 不参与信任传播"))
        report.verdicts[bid] = verdict
        if trusted[bid]:
            report.trusted_bids.append(bid)
    return report
