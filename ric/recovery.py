"""恢复引擎兼容入口。

重构后实际实现位于 ``ric.pipeline`` 分层管线:
解析(parse_layer) -> 坏块政策(policy_layer) -> 依赖图与信任传播
(trust_layer) -> 受限重建(decode_layer) -> 图像装配(assemble_layer),
由 pipeline.engine.run_pipeline 串联。

本模块保留历史公共名称(``recover``、``RecoveryResult``、状态常量、
``STATUS_NAMES``), 既有调用方与测试无需改动; 新代码应直接使用
``ric.pipeline`` 的分层接口与类型化报告。

信任规则(不变):
  * 块自身须通过完整性校验;
  * 同一身份出现内容不同的多个有效副本 -> 冲突, 不可信;
  * 增量块即使自身可解, 只要其字典来源(依赖)不可信, 也不可信;
  * 隔离范围按依赖图传递闭包确定, 较新的重启块不受影响。
"""
from .limits import DEFAULT_LIMITS, Limits  # noqa: F401
from .pipeline.contracts import (COVERAGE, CONFLICT, CORRUPT, MISSING, OK,
                                RESOURCE, STATUS_NAMES, UNTRUSTED,
                                RecoveryResult)
from .pipeline.engine import recover, run_pipeline

__all__ = [
    "recover", "run_pipeline", "RecoveryResult", "STATUS_NAMES",
    "OK", "CORRUPT", "MISSING", "CONFLICT", "UNTRUSTED", "RESOURCE",
    "COVERAGE", "DEFAULT_LIMITS", "Limits",
]
