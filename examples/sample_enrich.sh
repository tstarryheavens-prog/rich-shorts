#!/usr/bin/env bash
# 既存のレンダー済みショートをリッチ化するサンプル
set -euo pipefail
rich-shorts enhance \
  --input /path/to/rendered_short.mp4 \
  --script /path/to/script.json \
  --out sample_rich.mp4 \
  --source-url https://example.com/articles/foo \
  --source-label "出典ラボ名"
