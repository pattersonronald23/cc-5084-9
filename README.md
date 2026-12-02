# RIC — 可局部恢复的图像压缩容器

在局部数据损伤后仍能继续读取的图像压缩容器。图像被切分为**独立可重启的块**，
块间依赖显式声明；读取器逐块校验边界、长度与完整性，按依赖图隔离无法验证的
部分，从较新的重启块继续，重建仍然可靠的图像区域。

## 损伤重建图形入口

窗口启动是独立步骤(终端命令只辅助损伤重建):

```bash
bash scripts/launch_damage_window.sh [容器.ric]   # 推荐: 自动检测 tkinter
python3 -m ric.tools.window [容器.ric]             # Python 原生启动步骤(缺 tk 时给指引)
python3 -m ric.tools.view [容器.ric]               # 直接启动(需要 python3-tk)
```

`scripts/launch_damage_window.sh` 在缺少 tkinter 时给出各平台安装指引并以
非零码退出; 无图形环境时请用下文的终端流程。

打开「RIC 损伤重建对照窗口」(实现见 `ric/tools/view.py`, 核心走
`ric.pipeline` 分层管线):

- 左侧**块状态图**:点击选择块（绿=有效，红=损坏，灰=缺失，黄=身份冲突，
  橙=依赖受牵连，紫=超限拒绝，青=覆盖冲突），附图例；
- 中部**损伤注入**：污染/丢弃/重复选中块、从选中块截断、损坏索引、损坏重启块
  （作用于内存副本，不改原文件）；
- 「执行局部恢复」后，右侧**对照区**并排显示参考图与恢复结果，无效区域以
  品红/深灰棋盘格标记，下方给出有效覆盖率与仅针对有效像素的 PSNR；
- 右侧**运行状态灯 + 分层诊断面板**常驻显示解析/坏块政策/依赖检查/重建/
  装配各层结果，每条异常标注影响「有效图像」还是「损坏标记」；运行失败
  （如文件头损坏）会明确进入面板并弹窗，不再只靠一闪而过的对话框；
- 所有异常（容器无法解析、未选择块、尺寸不符等）由界面弹窗与诊断面板提示。

有效图像与损坏标记均来自对容器的实际解码运算，不是在普通图片上画黑框模拟。
选择坏块并执行局部恢复后，窗口仍同时显示有效图像与损坏标记。

## 命令行（仅辅助损伤重建）

```bash
python3 -m ric.tools.sample  样例.ppm                    # 生成测试图
python3 -m ric.tools.encode  样例.ppm 容器.ric --tile 32 --restart 4
python3 -m ric.tools.corrupt 容器.ric 受损.ric --op trash --block 17
python3 -m ric.tools.info    受损.ric                    # 扫描与信任报告
python3 -m ric.tools.recover 受损.ric 恢复.ppm --mask 掩膜.pgm --report 报告.json
```

注入操作：`trash`(污染负载) `drop`(整块删除) `duplicate`(冲突副本)
`dup-identical`(相同副本) `truncate`(截断) `index`(损坏索引)
`restart`(损坏重启块) `flip`/`zero`(字节级)。

## 容器格式

```
[文件头 52B] magic RICBOX01 | 版本 | 宽高 | 块边长 | 块网格 | 重启间隔 |
             索引偏移/长度 | 头 CRC32
[数据块...]  每块: magic BLK1 | 块 id | 类型 | 编码 | 块坐标 | 依赖 id |
             负载长度 | 负载 CRC32 | 头 CRC32 | 负载
[索引块]     普通块, 负载为 (id, 类型, 偏移, 长度) 条目表
```

- 块类型：**anchor**(重启块，zlib 独立压缩) 与 **delta**(以前一块的解码
  字节为 zlib 字典，依赖 id 显式记录在块头)。每行每 `restart` 块一个锚块。
- 边缘块用边缘像素补齐为整块，故每块解压输出恒为 `tile²·3` 字节，
  解码器按此精确上限拒绝异常输出。

## 信任模型

1. 每块检查 magic、头 CRC、长度边界、负载 CRC——全部通过才接受；
2. 顺序扫描是权威来源，索引仅作交叉校验的提示；索引损坏或与扫描不一致时
   告警并回退到扫描结果，**不在任意相似字节处猜测重同步**——缺口内的候选
   块必须通过全部校验才会被接受，未通过校验的数据绝不发布为像素；
3. 同身份块：内容相同的副本去重；内容不同的有效副本 → **身份冲突**，
   该身份不可信；
4. 增量块即使自身可解，只要其字典来源（依赖）不可信，**也不可信**；
   隔离范围 = 受损点 + 依赖图中的传递闭包，较新的重启块不受影响；
5. 无效区域有显式标记（每像素有效掩膜 + 每块状态），显示端用说明过的
   占位方式（8×8 品红/深灰棋盘格），**占位值不参与质量统计**——PSNR 与
   覆盖率只计算有效像素。

## 分层架构与接口契约

恢复读取器已拆为五个独立层(`ric/pipeline/`, 每层输入/输出/失败均为
显式类型, 详见 [`docs/pipeline_contract.md`](docs/pipeline_contract.md)):

1. **字节解析** `parse_layer.parse_container / parse_segments`:
   字节(或分段输入) → `ParsedContainer`(`BlockEvidence` 携带 magic/头 CRC/
   长度边界/负载 CRC 证据与依赖声明、缺口、索引交叉校验); 头部损坏抛
   `ContainerError` 属整体失败; 解析层无窗口依赖;
2. **坏块政策** `policy_layer.resolve_identities`: 证据 → `IdentityTable`,
   按身份归并出 `ok/corrupt/missing/conflict` 种子(相同副本去重、异内容冲突);
3. **依赖检查** `trust_layer.build_graph / propagate_trust`: 先装配依赖图
   再在图上做带环/深度保护的可信传播, 输出每个 `TrustVerdict`; 间接污染
   沿传递闭包隔离;
4. **重建** `decode_layer.decode_trusted`: 只解可信块, 逐块返回
   `DecodedTile` 或显式 `TileRejection`(resource/dependency/codec),
   资源账与字典缓存都是单次运行内对象, 无不可见全局游标;
5. **图像装配** `assemble_layer.assemble_image`: 用已验证块写像素与逐像素
   掩膜, 并检查块头声明坐标/覆盖矩形冲突(`coverage_conflict` 拒绝, 不覆盖)。

`engine.run_pipeline` 串联五层并产出 `PipelineReport`(含分层诊断);
`ric.recovery.recover` 与 `RecoveryResult` 是保留的兼容入口(门面委托引擎),
`ric.container.scan` 是解析层的兼容适配器; 查看器与全部批处理调用均已迁到
新模块。重构前后在固定损伤集合上逐字段一致(见下)。

## 资源限制（防异常输入无限消耗）

`ric.limits.Limits`：块数上限、单块负载上限、单块/累计解压输出上限、
重同步尝试上限、依赖链深度上限。触发上限的块被单独拒绝（状态「超限拒绝」），
不影响其他块；依赖环判定必然终止。

## 测试、差分材料与演示

```bash
python3 -m unittest discover -s tests -v   # 37 项测试
python3 scripts/make_demo.py demo          # 生成真实压缩数据与部分重建
python3 scripts/parity_suite.py verify materials/parity/before_snapshot.json \
    --after materials/parity/after_snapshot.json \
    --report materials/parity/parity_report.md
```

固定损伤集合(`scripts/parity_suite.py`, 22 用例)比较三个维度: 有效像素
(掩膜/像素 SHA-256 与对参考图逐点核对)、每块状态与拒绝位置、资源上限
用例; 另含逐块装配区域哈希以保证正常文件逐块解码不变。
`materials/parity/before_snapshot.json` 是重构前单体读取器的基线,
`after_snapshot.json` 与 `parity_report.md` 是重构后的差分结果(22/22 PASS);
`tests/test_parity_contract.py` 把该基线断言纳入测试套件。

测试覆盖：坏块紧邻正常块、重启信息受损、重复块身份（相同/冲突）、缺块、
截断（块边界/块中间）、索引损坏、伪 magic 重同步诱导、解压炸弹、超长声明、
块数上限、依赖环、占位值与统计隔离、会话端到端，以及分层契约（分段输入
等价、覆盖冲突拒绝、CRC 有效但流损坏的显式 codec 拒绝、兼容入口一致性）。

`demo/` 为已生成的演示产物：`intact.ric` 是真实压缩数据（480×360，
518400 → 309812 字节，59.8%），`damaged_*.ric` 五种损伤变体，
`recovered_*.ppm` 为对应的实际局部重建（有效区与原始逐位一致，
无效区为占位棋盘格），`report_*.json` 为恢复报告。

注意：文件头（含块网格参数）损坏属于整体失败，无法局部恢复；这与
「局部可恢复区域被正确重建」不矛盾——头部有独立 CRC，可明确区分两种情况。
