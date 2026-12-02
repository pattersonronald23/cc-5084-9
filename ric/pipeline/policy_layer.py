"""第 2 层 · 坏块政策: 解析证据 -> 按身份归并的 IdentityTable。

政策(与重构前 _select_candidates 完全一致, 不扩大任何接受范围):
  * 索引块与越界 id 不参与瓦片身份;
  * 同一身份有多份有效副本: 负载完全相同 -> 去重保留一份;
    内容不同 -> CONFLICT, 该身份不选候选;
  * 只有校验失败但可定位的块留下 failed 标记 -> 种子 CORRUPT;
  * 其余身份 -> MISSING。
"""
from .contracts import (CONFLICT, CORRUPT, MISSING, OK, BlockEvidence,
                        IdentityChoice, IdentityTable, ParsedContainer)


def resolve_identities(parsed: ParsedContainer, tile_count: int) -> IdentityTable:
    ok_by_id: dict[int, list[BlockEvidence]] = {}
    failed_ids: set[int] = set()
    for ev in parsed.evidence:
        if ev.is_index:
            continue
        if ev.block_id >= tile_count:
            continue
        if ev.verified:
            ok_by_id.setdefault(ev.block_id, []).append(ev)
        else:
            failed_ids.add(ev.block_id)

    table = IdentityTable(tile_count=tile_count)
    for bid in range(tile_count):
        recs = ok_by_id.get(bid, [])
        if len(recs) > 1:
            if len({r.payload for r in recs}) == 1:
                table.notes.append(f"块 {bid} 存在内容相同的重复副本, 已去重")
                table.choices[bid] = IdentityChoice(bid, recs[0], OK)
            else:
                table.choices[bid] = IdentityChoice(bid, None, CONFLICT,
                                                   "同身份存在内容不同的有效副本")
        elif recs:
            table.choices[bid] = IdentityChoice(bid, recs[0], OK)
        else:
            seed = CORRUPT if bid in failed_ids else MISSING
            table.choices[bid] = IdentityChoice(
                bid, None, seed,
                "块校验失败但边界可定位" if seed == CORRUPT else "无任何可验证副本")
    return table
