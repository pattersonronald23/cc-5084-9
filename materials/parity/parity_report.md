# RIC 重构前后差分报告

- 用例数: 22
- 结论: **全部一致 (PARITY PASS)**

| 用例 | 结果 | 说明 |
|---|---|---|
| `small_pristine` | PASS | 一致 |
| `small_edge_100x60` | PASS | 一致 |
| `trash_block_1` | PASS | 一致 |
| `dup_conflict_block_0` | PASS | 一致 |
| `dup_identical_block_0` | PASS | 一致 |
| `drop_block_4` | PASS | 一致 |
| `truncate_at_row2` | PASS | 一致 |
| `truncate_mid_block_12` | PASS | 一致 |
| `index_corrupt` | PASS | 一致 |
| `restart_damaged_k1` | PASS | 一致 |
| `fake_magic_resync_block1` | PASS | 一致 |
| `resource_bomb` | PASS | 一致 |
| `oversize_declared_length` | PASS | 一致 |
| `block_count_cap` | PASS | 一致 |
| `dependency_cycle` | PASS | 一致 |
| `resync_attempts_cap` | PASS | 一致 |
| `demo_intact` | PASS | 一致 |
| `demo_missing_block` | PASS | 一致 |
| `demo_truncated` | PASS | 一致 |
| `demo_index_corrupt` | PASS | 一致 |
| `demo_restart_damaged` | PASS | 一致 |
| `demo_block_trashed` | PASS | 一致 |

比较维度: 有效像素哈希/逐点核对、每块状态与拒绝位置、资源上限用例计数、逐块装配区域哈希、警告文本。
