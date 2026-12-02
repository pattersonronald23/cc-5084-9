# RIC 分层恢复管线 · 接口契约

重构目标: 把原 `ric/recovery.py` 中字节解析、依赖检查、坏块政策与图像
装配揉在一起的单体 `recover()` 拆成独立层, 使**每层的输入与失败结果都
有明确类型**; 可信传播与重建分开, 先装配依赖图再选择恢复路径。重构不
改变可恢复范围与占位规则, 不扩大对损坏数据的猜测接受范围。

## 1. 层与数据流

```
bytes + Limits
   │  parse_layer.parse_container / parse_segments
   ▼
ParsedContainer            # 头几何 + BlockEvidence[] + Gap[] + 索引交叉校验
   │  policy_layer.resolve_identities
   ▼
IdentityTable              # 每个 bid 一个 IdentityChoice(候选副本 + 种子状态)
   │  trust_layer.build_graph → propagate_trust
   ▼
DependencyGraph + TrustReport   # 显式边、每个 bid 的 TrustVerdict(trusted/reason)
   │  decode_layer.decode_trusted (TileDecoder, 缓存 + 累计输出账)
   ▼
DecodeReport               # DecodedTile{bid,raw,声明坐标} 与 TileRejection{}
   │  assemble_layer.assemble_image
   ▼
Assembly                   # pixels / valid / placed / AssemblyIssue / 覆盖拒绝
   │  engine.run_pipeline
   ▼
PipelineReport             # 全部层输出 + result: RecoveryResult(兼容形状)
```

`ric.pipeline` 包 (`ric/pipeline/`) 是新实现; `ric/recovery.py` 是保留的
兼容门面, `recover(data, limits) -> RecoveryResult` 与全部状态常量、
`STATUS_NAMES`、`RecoveryResult` 仍可从 `ric.recovery` 导入。

## 2. 各层契约

### 2.1 字节解析层 `ric/pipeline/parse_layer.py`

- 输入: `data: bytes`(或 `parse_segments(segments: Iterable[bytes])`
  分段到达的字节块序列, 函数内一次性拼接后走同一解析路径; 解析层不持有
  跨调用游标, 不依赖 tkinter/图像窗口, 可在无窗口环境独立运行。
- 输出 `ParsedContainer`:
  - `header: format.FileHeader`;
  - `evidence: list[BlockEvidence]`, 每个块段一条:
    `hdr: BlockHeader`、`verified: bool`(magic + 头 CRC + 长度边界 +
    负载 CRC 全过)、`error: str | None`、`payload: bytes | None`,
    以及派生属性 `block_id / dep_id(DEP_NONE→None) / is_index / payload_off`;
  - `gaps: list[format.Gap]` 无法验证字节区域;
  - `index_entries` 或 `None`; `warnings: list[str]`; `truncated: bool`。
- 失败: 文件头 magic/CRC/网格非法抛 `format.ContainerError`(整体失败,
  与局部损坏明确区分, 兼容入口保持同一异常); 块级问题不抛异常, 落为
  `verified=False` 证据或 `Gap`。重同步候选必须通过全部校验才被接受,
  尝试次数受 `Limits.max_resync_attempts` 约束。

### 2.2 坏块政策层 `ric/pipeline/policy_layer.py`

- 输入: `ParsedContainer`, `tile_count`。
- 输出 `IdentityTable`, 每个网格身份 `bid` 对应一个 `IdentityChoice`:
  - 多份有效副本且负载相同 → 选 `recs[0]`, 种子 `ok`, 追加去重备注;
  - 多份有效副本但负载不同 → 无候选, 种子 `conflict`;
  - 唯一有效副本 → 候选, 种子 `ok`;
  - 无有效副本但存在校验失败可定位记录 → 种子 `corrupt`;
  - 否则种子 `missing`。
- 索引块与 `block_id >= tile_count` 的证据不参与身份归并。

### 2.3 依赖检查层 `ric/pipeline/trust_layer.py`

- `build_graph(table) -> DependencyGraph`: 从候选块头装配
  `bid -> dep_id | None` 与 `DependencyEdge(src,dst)`(anchor/DEP_NONE 无边)。
- `propagate_trust(table, graph, limits) -> TrustReport`: 在图上做带
  环保护(状态 0/1/2)与 `max_dep_depth` 边界的 DFS, 产出每个 bid 的
  `TrustVerdict(trusted, seed, reason)` 与升序 `trusted_bids`。
  规则: 种子必须 `ok`; 依赖 id 越界、依赖种子 `conflict`、依赖本身
  不可信(含环/过深)都使当前身份不可信; 间接污染沿传递闭包隔离,
  新重启块不受影响。本层不解压。

### 2.4 重建层 `ric/pipeline/decode_layer.py`

- 输入: `IdentityTable`、`TrustReport`、`FileHeader`、`Limits`。
- 输出 `DecodeReport`:
  - `tiles: dict[bid, DecodedTile]`, `DecodedTile` 含恰好
    `tile²·3` 字节的 `raw` 与块头声明坐标 `declared_tx/ty`;
  - `rejections: dict[bid, TileRejection]`, 每个失败是**显式数据**:
    `bid, status, category, detail, source`;
  - `total_output` 累计解压输出账。
- `TileDecoder` 为单次运行内的有缓存解码器(无全局/跨运行状态),
  依赖字节以递归链重建并作为 zlib 字典; 单块输出受
  `max_block_output`、累计受 `max_total_output`、链深受 `max_dep_depth`
  约束。失败分类(与旧控制流对应):
  - 本块 `ResourceExceeded` → `status=resource, category=resource`;
  - 依赖重建失败(依赖侧超限包装/链过深) → `status=untrusted,
    category=dependency`;
  - 压缩流错误(`ValueError`/`KeyError`/`zlib.error`) →
    `status=untrusted, category=codec`。
- 重构前被恢复循环 `except (ValueError, KeyError)` 隐式吞掉的解码
  失败, 现在以 `TileRejection` 沿管线显式传播, 并由引擎生成同文警告;
  未验证字节绝不进入 `Assembly.valid`。

### 2.5 图像装配层 `ric/pipeline/assemble_layer.py`

- 输入: `FileHeader` 几何 + `DecodeReport`。
- 输出 `Assembly`: `pixels(bytearray W·H·3)`、`valid(bytearray W·H)`、
  `placed: list[bid]`、`issues: list[AssemblyIssue]`、
  `coverage_rejections: dict[bid -> 原因]`。
- 覆盖冲突检查(用已验证块): 块头声明 `(tile_x,tile_y)` 必须与
  `bid` 推导的网格单元一致; 像素矩形不得与已装配块重叠; 网格越界
  同样拒绝。冲突块不写任何像素, 引擎把其最终状态置为新状态码
  `coverage_conflict`(中文名「覆盖冲突」, 窗口青色标记)。
- 拷贝/裁剪规则与重构前逐行一致(边缘块按实际边界 `tw/th`,
  源行步长 `tile*3`); 无效像素保持 0 且 `valid=0`, 显示端
  8×8 品红/深灰棋盘占位仍由 `ric.imaging.apply_placeholder` 负责,
  占位值不进入 `ric.quality` 统计。

### 2.6 引擎 `ric/pipeline/engine.py`

`run_pipeline(data, limits=DEFAULT_LIMITS) -> PipelineReport` 串联五层,
合并最终 `status` 与 `counts`, 警告顺序固定为:
解析警告 → 政策备注 → 逐块解码警告(bid 升序) → 装配冲突警告。
`PipelineReport.diagnostics()` 返回 `(层, 影响面, 消息)` 行, 供窗口
诊断面板与批处理展示, 明确区分影响「有效图像」与「损坏标记」的异常。

`recover(...) -> RecoveryResult` 只是 `run_pipeline(...).result`;
`RecoveryResult` 字段与重构前完全相同
(`width/height/tile/tiles_x/tiles_y/pixels/valid/status/warnings/counts`,
`tile_status(tx,ty)`)。

## 3. 状态码契约(JSON/报告/界面颜色依赖这些字符串)

| 码 | 中文 | 来源层 |
|---|---|---|
| `ok` | 有效 | 政策/装配 |
| `corrupt` | 损坏 | 解析证据 → 政策种子 |
| `missing` | 缺失 | 政策种子 |
| `conflict` | 身份冲突 | 政策归并 |
| `untrusted` | 依赖受牵连 | 信任传播 / 解码拒绝 |
| `resource` | 超限拒绝 | 重建层 |
| `coverage_conflict` | 覆盖冲突 | 装配层(新增, 仅在声明坐标/覆盖矛盾时触发) |

## 4. 兼容入口与迁移面

- `ric.recovery.recover / RecoveryResult / STATUS_NAMES / OK/...`
  全部保留(门面再导出), 既有 28 项测试与外部脚本无需修改。
- `ric.container.scan / ScanReport / BlockRec / Gap / build_file`
  保留: `scan` 是解析层之上的适配器; `build_file` 仍是编码器。
- `ric.corrupt.Injector`、`ric.session.DamageSession` 改为直接驱动
  `parse_container` / `run_pipeline`, 并暴露 `report` 与
  `diagnostics()`; 会话在注入/重置时失效上一轮结果。
- 批处理 `ric.tools.recover`、`ric.tools.info`、`scripts/make_demo.py`
  迁移到 `ric.pipeline` 导入; 窗口 `ric.tools.view` 经 `DamageSession`
  接到新管线, 新增运行状态灯、分层异常诊断面板(标注影响面)、
  状态图例与覆盖冲突颜色。
- 窗口启动是独立步骤: `bash scripts/launch_damage_window.sh [容器.ric]`
  或 `python3 -m ric.tools.window [容器.ric]`(检测 tkinter, 缺失时给出
  各平台安装指引并以退出码 2 结束); 终端工具只辅助损伤重建。

## 5. 前后差分材料与不变量验证

- 固定损伤集合: `scripts/parity_suite.py`(22 用例 = 16 个确定性小夹具/
  手工资源用例 + 6 个 `demo/` 固定 480×360 产物)。
- 基线: `materials/parity/before_snapshot.json`(重构前单体读取器快照);
  重构后: `materials/parity/after_snapshot.json`;
  人读报告: `materials/parity/parity_report.md`(22/22 PASS)。
- 比较维度: 每块状态序列、按状态分组的拒绝位置、`counts`、覆盖率、
  有效掩膜 SHA-256、整像素/仅有效像素 SHA-256、与参考图逐点核对、
  逐块装配区域哈希(保证正常文件逐块解码不变)、警告文本、资源上限用例。
- 回归: `python3 -m unittest discover -s tests`(37 项, 含
  `tests/test_parity_contract.py` 把基线差分纳入 CI 式断言, 以及
  `tests/test_pipeline_layers.py` 覆盖分层契约/分段输入/覆盖冲突/
  显式失败)。
- 演示产物 `demo/` 经 `scripts/make_demo.py` 重新生成后与入库文件
  逐字节一致(5 个受损变体的 PPM/JSON 与全部 .ric)。
