"""损伤重建会话: GUI 的无界面核心, 也可被测试直接驱动。

流程: 打开容器 → (可选)加载参考图 → 选择块并注入损伤 → 执行局部恢复
→ 查看有效图像与损坏标记 → 统计只覆盖有效像素。
"""
from dataclasses import dataclass

from . import format as fmt
from .container import scan
from .corrupt import Injector
from .imaging import apply_placeholder, write_ppm
from .limits import DEFAULT_LIMITS, Limits
from .quality import coverage, psnr
from .recovery import STATUS_NAMES, recover


class SessionError(Exception):
    pass


@dataclass
class SessionStats:
    coverage: float
    psnr: float | None      # None: 无有效像素或无参考; inf: 有效区完全一致
    counts: dict
    total_tiles: int
    reference: bool


class DamageSession:
    def __init__(self, original: bytes, limits: Limits = DEFAULT_LIMITS):
        self._original = original
        self._damaged = original
        self._limits = limits
        self._ref_pixels = None
        self._ref_size = None
        self.selected: int | None = None
        self.result = None
        self.dirty = False
        # 打开即做一次完整恢复; 完全无损时其解码结果可作为参考
        base = recover(original, limits)
        if base.counts.get("ok", 0) == base.tiles_x * base.tiles_y:
            self._ref_pixels = bytes(base.pixels)
            self._ref_size = (base.width, base.height)
        self._scan = scan(original, limits)

    @classmethod
    def open(cls, path: str, limits: Limits = DEFAULT_LIMITS) -> "DamageSession":
        with open(path, "rb") as fh:
            return cls(fh.read(), limits)

    # ---- 信息 ----
    @property
    def header(self) -> fmt.FileHeader:
        return self._scan.header

    def block_rows(self):
        """供界面列表展示: (id, 类型, tx, ty, dep, 通过校验)。"""
        rows = []
        for b in self._scan.blocks:
            h = b.hdr
            rows.append((h.block_id, fmt.TYPE_NAMES.get(h.btype, "?"),
                         h.tile_x, h.tile_y,
                         None if h.dep_id == fmt.DEP_NONE else h.dep_id, b.ok))
        return rows

    def load_reference_ppm(self, path: str) -> None:
        from .imaging import read_ppm
        with open(path, "rb") as fh:
            w, h, rgb = read_ppm(fh.read())
        hdr = self.header
        if (w, h) != (hdr.width, hdr.height):
            raise SessionError(f"参考图尺寸 {w}x{h} 与容器 {hdr.width}x{hdr.height} 不符")
        self._ref_pixels = bytes(rgb)
        self._ref_size = (w, h)

    # ---- 损伤注入(作用于内存副本, 不改原文件) ----
    def select(self, block_id: int | None) -> None:
        self.selected = block_id

    def _need_selection(self) -> int:
        if self.selected is None:
            raise SessionError("请先在块状态图中选择一个块")
        return self.selected

    def inject(self, op: str) -> dict:
        inj = Injector(self._damaged)
        if op == "trash":
            rep = inj.trash_block(self._need_selection())
        elif op == "drop":
            rep = inj.drop_block(self._need_selection())
        elif op == "duplicate":
            rep = inj.duplicate_block(self._need_selection(), mutate=True)
        elif op == "duplicate_identical":
            rep = inj.duplicate_block(self._need_selection(), mutate=False)
        elif op == "truncate":
            rep = inj.truncate_at_block(self._need_selection())
        elif op == "corrupt_index":
            rep = inj.corrupt_index()
        elif op == "damage_restart":
            rep = inj.damage_restart(0)
        else:
            raise SessionError(f"未知损伤操作: {op}")
        self._damaged = inj.bytes()
        self.dirty = True
        return rep

    def reset(self) -> None:
        self._damaged = self._original
        self.dirty = False
        self.result = None

    # ---- 局部恢复 ----
    def recover(self):
        self.result = recover(self._damaged, self._limits)
        return self.result

    def status_name(self, code: str) -> str:
        return STATUS_NAMES.get(code, code)

    # ---- 显示与统计 ----
    def reference_ppm(self) -> bytes | None:
        if self._ref_pixels is None:
            return None
        w, h = self._ref_size
        return write_ppm(w, h, self._ref_pixels)

    def recovered_ppm(self, placeholder: bool = True) -> bytes:
        if self.result is None:
            raise SessionError("尚未执行局部恢复")
        r = self.result
        pix = apply_placeholder(r.width, r.height, r.pixels, r.valid) \
            if placeholder else r.pixels
        return write_ppm(r.width, r.height, pix)

    def stats(self) -> SessionStats:
        if self.result is None:
            raise SessionError("尚未执行局部恢复")
        r = self.result
        p = None
        if self._ref_pixels is not None:
            p = psnr(self._ref_pixels, r.pixels, r.valid)
        return SessionStats(coverage(r.valid), p, dict(r.counts),
                            r.tiles_x * r.tiles_y, self._ref_pixels is not None)
