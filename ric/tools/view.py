"""损伤重建对照窗口(图形入口)。

    python3 -m ric.tools.view [容器.ric]

左侧为块状态图(点击选择块, 按钮注入真实损伤), 右侧为对照区:
参考图与局部恢复结果并排, 无效区域以品红/深灰棋盘格标记。
有效图像与损坏标记均来自实际解码运算; 异常由本界面弹窗提示。
"""
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from ..recovery import CORRUPT, CONFLICT, MISSING, OK, RESOURCE, UNTRUSTED
from ..session import DamageSession, SessionError

STATUS_COLORS = {
    OK: "#3d9948",        # 有效
    CORRUPT: "#c0392b",   # 损坏
    MISSING: "#7f8c8d",   # 缺失
    CONFLICT: "#f1c40f",  # 身份冲突
    UNTRUSTED: "#e67e22", # 依赖受牵连
    RESOURCE: "#8e44ad",  # 超限拒绝
}

OPS = [
    ("trash", "污染选中块"),
    ("drop", "丢弃选中块"),
    ("duplicate", "重复选中块(冲突)"),
    ("duplicate_identical", "重复选中块(相同)"),
    ("truncate", "从选中块截断"),
    ("corrupt_index", "损坏索引"),
    ("damage_restart", "损坏首个重启块"),
]


class CompareWindow(tk.Tk):
    def __init__(self, path: str | None = None):
        super().__init__()
        self.title("RIC 损伤重建对照窗口")
        self.session: DamageSession | None = None
        self._ref_img = None
        self._out_img = None
        self._cells: dict = {}
        self._sel_cell = None

        bar = ttk.Frame(self)
        bar.pack(side=tk.TOP, fill=tk.X, padx=4, pady=4)
        ttk.Button(bar, text="打开容器…", command=self.on_open).pack(side=tk.LEFT)
        ttk.Button(bar, text="打开参考PPM…", command=self.on_open_ref).pack(side=tk.LEFT, padx=2)
        ttk.Button(bar, text="执行局部恢复", command=self.on_recover).pack(side=tk.LEFT, padx=8)
        ttk.Button(bar, text="重置损伤", command=self.on_reset).pack(side=tk.LEFT)
        ttk.Button(bar, text="保存恢复结果…", command=self.on_save).pack(side=tk.LEFT, padx=2)

        main = ttk.Frame(self)
        main.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        left = ttk.LabelFrame(main, text="块状态图(点击选择)")
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=4, pady=4)
        self.map_canvas = tk.Canvas(left, width=460, height=420, bg="#222222")
        self.map_canvas.pack(padx=4, pady=4)
        self.map_canvas.bind("<Button-1>", self.on_map_click)
        self.sel_label = ttk.Label(left, text="未选择块")
        self.sel_label.pack()

        ops = ttk.LabelFrame(main, text="损伤注入(作用于内存副本)")
        ops.pack(side=tk.LEFT, fill=tk.Y, padx=4, pady=4)
        for op, label in OPS:
            ttk.Button(ops, text=label,
                       command=lambda o=op: self.on_inject(o)).pack(fill=tk.X, padx=4, pady=2)

        right = ttk.LabelFrame(main, text="压缩对照: 参考 | 局部恢复结果")
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=4, pady=4)
        imgs = ttk.Frame(right)
        imgs.pack(side=tk.TOP)
        self.ref_label = ttk.Label(imgs, text="参考", compound=tk.TOP)
        self.ref_label.pack(side=tk.LEFT, padx=4, pady=4)
        self.out_label = ttk.Label(imgs, text="恢复结果", compound=tk.TOP)
        self.out_label.pack(side=tk.LEFT, padx=4, pady=4)
        self.stats_label = ttk.Label(right, text="尚未加载容器", justify=tk.LEFT)
        self.stats_label.pack(side=tk.TOP, anchor=tk.W, padx=4)
        self.warn_text = tk.Text(right, width=64, height=8, state=tk.DISABLED)
        self.warn_text.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=4, pady=4)

        self.status = ttk.Label(self, text="就绪", relief=tk.SUNKEN, anchor=tk.W)
        self.status.pack(side=tk.BOTTOM, fill=tk.X)

        if path:
            self._load(path)

    # ---- 工具 ----
    def _guard(self, fn):
        try:
            fn()
        except (SessionError, OSError, ValueError) as exc:
            messagebox.showerror("损伤重建", str(exc))
        except Exception as exc:  # 容器解析等未分类异常也须提示
            messagebox.showerror("损伤重建", f"{type(exc).__name__}: {exc}")

    def _set_photo(self, label: tk.Widget, ppm: bytes | None, prefix: str,
                   holder: str):
        if ppm is None:
            label.configure(image="", text=prefix + "\n(无)")
            setattr(self, holder, None)
            return
        img = tk.PhotoImage(data=ppm)
        factor = max(1, -(-max(img.width(), img.height()) // 360))
        if factor > 1:
            img = img.subsample(factor, factor)
        setattr(self, holder, img)  # 必须持引用, 否则被回收
        label.configure(image=img, text=prefix)

    def _load(self, path: str):
        self.session = DamageSession.open(path)
        self._sel_cell = None
        self.sel_label.configure(text="未选择块")
        self.session.recover()  # 打开即恢复, 状态图与对照区立即反映真实状态
        self._refresh_view()
        hdr = self.session.header
        self.status.configure(
            text=f"已加载 {path}: {hdr.width}x{hdr.height}, "
                 f"块 {hdr.tiles_x}x{hdr.tiles_y}, 重启间隔 {hdr.restart}")

    def _draw_map(self):
        c = self.map_canvas
        c.delete("all")
        self._cells.clear()
        if not self.session:
            return
        hdr = self.session.header
        cell = max(10, min(28, 440 // max(hdr.tiles_x, 1), 400 // max(hdr.tiles_y, 1)))
        res = self.session.result
        for ty in range(hdr.tiles_y):
            for tx in range(hdr.tiles_x):
                bid = ty * hdr.tiles_x + tx
                code = res.status[bid] if res else OK
                x0, y0 = 8 + tx * cell, 8 + ty * cell
                rect = c.create_rectangle(x0, y0, x0 + cell - 1, y0 + cell - 1,
                                          fill=STATUS_COLORS.get(code, "#ffffff"),
                                          outline="#111111")
                self._cells[rect] = bid

    def _refresh_view(self, recovered: bool = True):
        if not self.session:
            return
        self._set_photo(self.ref_label, self.session.reference_ppm(),
                        "参考", "_ref_img")
        if recovered and self.session.result is not None:
            self._set_photo(self.out_label, self.session.recovered_ppm(),
                            "恢复结果", "_out_img")
            st = self.session.stats()
            psnr_txt = "无参考" if not st.reference else (
                "∞(有效区完全一致)" if st.psnr == float("inf")
                else ("无有效像素" if st.psnr is None else f"{st.psnr:.2f} dB"))
            counts = ", ".join(f"{self.session.status_name(k)}={v}"
                               for k, v in sorted(st.counts.items()))
            self.stats_label.configure(
                text=f"有效覆盖率 {st.coverage:.1%}  PSNR(仅有效区) {psnr_txt}\n{counts}")
            self.warn_text.configure(state=tk.NORMAL)
            self.warn_text.delete("1.0", tk.END)
            self.warn_text.insert(tk.END, "\n".join(self.session.result.warnings)
                                  or "(无警告)")
            self.warn_text.configure(state=tk.DISABLED)
        else:
            self._set_photo(self.out_label, None, "恢复结果", "_out_img")
        if self.session.result is not None:
            self._draw_map()

    # ---- 事件 ----
    def on_open(self):
        path = filedialog.askopenfilename(
            title="打开 RIC 容器", filetypes=[("RIC 容器", "*.ric"), ("全部", "*")])
        if path:
            self._guard(lambda: self._load(path))

    def on_open_ref(self):
        if not self.session:
            messagebox.showinfo("损伤重建", "请先打开容器")
            return
        path = filedialog.askopenfilename(
            title="打开参考 PPM", filetypes=[("PPM 图像", "*.ppm"), ("全部", "*")])
        if path:
            def go():
                self.session.load_reference_ppm(path)
                self._refresh_view(recovered=self.session.result is not None)
            self._guard(go)

    def on_map_click(self, event):
        if not self.session:
            return
        item = self.map_canvas.find_closest(event.x, event.y)
        bid = self._cells.get(item[0]) if item else None
        if bid is None:
            return
        if self._sel_cell is not None:
            self.map_canvas.itemconfigure(self._sel_cell, width=1, outline="#111111")
        self._sel_cell = item[0]
        self.map_canvas.itemconfigure(item[0], width=3, outline="#ffffff")
        self.session.select(bid)
        hdr = self.session.header
        self.sel_label.configure(
            text=f"已选择块 {bid} (行 {bid // hdr.tiles_x}, 列 {bid % hdr.tiles_x})")

    def on_inject(self, op: str):
        if not self.session:
            messagebox.showinfo("损伤重建", "请先打开容器")
            return
        def go():
            rep = self.session.inject(op)
            self.session.result = None
            self._refresh_view(recovered=False)
            self.status.configure(text=f"已注入损伤: {rep}; 请执行局部恢复查看影响")
        self._guard(go)

    def on_recover(self):
        if not self.session:
            messagebox.showinfo("损伤重建", "请先打开容器")
            return
        def go():
            self.session.recover()
            self._refresh_view()
            self.status.configure(text="局部恢复完成")
        self._guard(go)

    def on_reset(self):
        if not self.session:
            return
        def go():
            self.session.reset()
            self.session.recover()
            self._refresh_view()
            self.status.configure(text="已还原为原始容器")
        self._guard(go)

    def on_save(self):
        if not self.session or self.session.result is None:
            messagebox.showinfo("损伤重建", "请先执行局部恢复")
            return
        path = filedialog.asksaveasfilename(
            title="保存恢复结果", defaultextension=".ppm",
            filetypes=[("PPM 图像", "*.ppm")])
        if path:
            def go():
                with open(path, "wb") as fh:
                    fh.write(self.session.recovered_ppm())
                self.status.configure(text=f"已保存 {path}")
            self._guard(go)


def main(argv=None) -> int:
    import sys
    args = sys.argv[1:] if argv is None else argv
    app = CompareWindow(args[0] if args else None)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
