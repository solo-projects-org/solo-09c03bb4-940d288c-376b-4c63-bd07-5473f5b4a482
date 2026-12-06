#!/usr/bin/env bash
# 运行全部单元/API 测试（仅依赖标准库 + Flask；可行性优先使用 PuLP/CBC，缺失时自动回退纯标准库引擎）。
set -euo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python3 -m unittest discover -s tests -v "$@"
