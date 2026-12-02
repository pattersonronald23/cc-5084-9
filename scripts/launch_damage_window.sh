#!/usr/bin/env bash
# RIC 损伤重建对照窗口的独立启动步骤。
#
# 终端命令(python3 -m ric.tools.recover / info / corrupt)只辅助损伤重建;
# 图形对照窗口统一由本脚本启动, 以便在缺少 tkinter 时给出明确的安装指引,
# 而不是让解析/恢复层依赖图形环境。
#
# 用法:
#   bash scripts/launch_damage_window.sh [容器.ric]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${ROOT_DIR}"

if ! python3 -c "import tkinter" >/dev/null 2>&1; then
  cat >&2 <<'EOF'
[RIC] 当前 Python 缺少 tkinter, 无法启动损伤重建对照窗口。
  Debian/Ubuntu: sudo apt-get update && sudo apt-get install -y python3-tk
  Fedora/RHEL:   sudo dnf install -y python3-tkinter
  macOS (brew):  brew install python-tk
  Windows 官方 Python 安装包默认包含 tcl/tk。
无图形环境时可使用终端辅助流程:
  python3 -m ric.tools.info     demo/intact.ric
  python3 -m ric.tools.recover  demo/damaged_block_trashed.ric out.ppm \
      --mask out.pgm --report report.json
EOF
  exit 2
fi

exec python3 -m ric.tools.window "$@"
