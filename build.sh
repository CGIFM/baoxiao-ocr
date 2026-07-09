#!/bin/bash
# 打包成 macOS .app（双击运行）
set -e
cd "$(dirname "$0")/.."

echo "📦 安装 PyInstaller..."
.venv/bin/pip install -q pyinstaller

echo "🏗 打包中（需要几分钟，PyMuPDF/reportlab 较大）..."
.venv/bin/pyinstaller \
  --windowed --noconfirm \
  --name "报销凭证归集" \
  --add-data "web/templates:web/templates" \
  --add-data "web/static:web/static" \
  --collect-all fitz \
  --collect-all reportlab \
  --collect-submodules pywebview \
  desktop.py

echo ""
echo "✅ 打包完成："
ls -d dist/*.app 2>/dev/null
du -sh dist/*.app 2>/dev/null
echo ""
echo "双击运行：open \"dist/报销凭证归集.app\""
