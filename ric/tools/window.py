"""损伤重建窗口的独立启动步骤。

    python3 -m ric.tools.window [容器.ric]

终端工具(ric.tools.recover / info / corrupt / sample / encode)只辅助
损伤重建; 图形对照窗口由本入口或 scripts/launch_damage_window.sh 启动。
与直接 ``python3 -m ric.tools.view`` 相比, 本入口在缺少 tkinter 时给出
明确的安装指引并以退出码 2 结束, 而不是暴露 ModuleNotFoundError。
"""
import sys

TK_INSTALL_HINT = (
    "[RIC] 当前 Python 缺少 tkinter, 无法启动损伤重建对照窗口。\n"
    "  Debian/Ubuntu: sudo apt-get update && sudo apt-get install -y python3-tk\n"
    "  Fedora/RHEL:   sudo dnf install -y python3-tkinter\n"
    "  macOS (brew):  brew install python-tk\n"
    "  Windows 官方 Python 安装包默认包含 tcl/tk。\n"
    "无图形环境时可使用终端辅助流程:\n"
    "  python3 -m ric.tools.info    demo/intact.ric\n"
    "  python3 -m ric.tools.recover demo/damaged_block_trashed.ric out.ppm \\\n"
    "      --mask out.pgm --report report.json"
)


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        from .view import main as view_main
    except ModuleNotFoundError as exc:
        if exc.name == "tkinter":
            print(TK_INSTALL_HINT, file=sys.stderr)
            return 2
        raise
    return view_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
