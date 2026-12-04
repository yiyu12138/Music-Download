#!/bin/bash
# 在飞牛 NAS 上构建 fpk 安装包。
#
# 前置：
#   - 应用中心已安装 Python 3.12（/var/apps/python312/target/bin/python3）
#   - /usr/local/bin/fnpack 可用
#   - 构建机可访问 PyPI（或已在 vendor/ 预置依赖）
#
# 用法：
#   ./fpk/build.sh            # 构建并签名（需已导入 fnpack 证书）
#   SIGN=--nosign ./fpk/build.sh   # 本地调试，不签名
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
FPK="$ROOT/fpk"
STAGE="$FPK/.build"
PY="${PYTHON312:-/var/apps/python312/target/bin/python3}"
SIGN="${SIGN:-}"

if ! command -v fnpack >/dev/null 2>&1; then
  echo "缺少 fnpack，请先在 NAS 安装 fnpack。" >&2
  exit 1
fi
if [ ! -x "$PY" ]; then
  echo "缺少飞牛 Python 3.12：$PY" >&2
  exit 1
fi

echo "==> 清理构建目录"
rm -rf "$STAGE"
mkdir -p "$STAGE/app"

echo "==> 复制应用代码"
cp "$FPK/manifest" "$STAGE/manifest"
cp -r "$FPK/cmd" "$STAGE/cmd"
cp -r "$FPK/config" "$STAGE/config"
cp "$FPK/ICON.PNG" "$FPK/ICON_256.PNG" "$STAGE/" 2>/dev/null || true
mkdir -p "$STAGE/app"
cp -r "$ROOT/app" "$STAGE/app/app"
cp -r "$FPK/app/ui" "$STAGE/app/ui"
cp "$ROOT/pyproject.toml" "$ROOT/README.md" "$STAGE/app/"

echo "==> 安装依赖到 vendor（含 app 包，运行期以源码为准）"
"$PY" -m pip install --no-cache-dir --no-compile --no-warn-script-location \
  --target "$STAGE/app/vendor" --upgrade "$ROOT"

echo "==> 打包"
cd "$STAGE"
if [ -n "$SIGN" ]; then
  fnpack build $SIGN
else
  fnpack build
fi

echo "==> 完成"
ls -lh "$STAGE"/*.fpk 2>/dev/null || true
echo "产物：$STAGE/*.fpk"
echo "安装：应用中心 → 手动安装，或 appcenter-cli install-fpk <file>（已安装应用升级请走 GUI）"
