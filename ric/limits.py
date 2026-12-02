"""解码资源限制: 防止异常输入造成无限消耗。"""
from dataclasses import dataclass


class ResourceExceeded(Exception):
    """输入触发了资源上限, 该块被拒绝但不影响其他块。"""


@dataclass(frozen=True)
class Limits:
    max_blocks: int = 65536          # 扫描接受的最大块数
    max_payload: int = 1 << 24       # 单块压缩负载上限(16 MiB)
    max_block_output: int = 1 << 22  # 单块解压输出上限(4 MiB)
    max_total_output: int = 1 << 28  # 全文件解压输出上限(256 MiB)
    max_resync_attempts: int = 4096  # 一次缺口内重同步候选尝试上限
    max_dep_depth: int = 4096        # 依赖链深度上限(防循环/过深递归)


DEFAULT_LIMITS = Limits()
