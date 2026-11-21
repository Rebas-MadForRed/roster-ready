#!/bin/sh
# One-time setup after cloning: enable the repo's git hooks and install the locked environment.
set -eu
cd "$(git rev-parse --show-toplevel)"
git config core.hooksPath .githooks
chmod +x .githooks/* .claude/hooks/* 2>/dev/null || true
uv sync --locked --dev
echo "完成：git hooks 已啟用（core.hooksPath=.githooks），環境已依 uv.lock 安裝。"
