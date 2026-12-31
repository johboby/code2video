#!/usr/bin/env bash
# 产品一键构建：从需求/spec 到可发布交付目录
# 用法: bash product/build_demo.sh [spec.json] [交付目录] [标准口径]
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
cd "$HERE"
SPEC="${1:-examples/spec.json}"
DELIVERY="${2:-output/product_delivery}"
STANDARD="${3:-streaming}"
echo "[product] spec=$SPEC delivery=$DELIVERY standard=$STANDARD" >&2
python -m code2video --spec "$SPEC" --product-build "$DELIVERY" \
  --standard "$STANDARD" --workers 4
python -m code2video --verify "$DELIVERY/video.mp4" \
  --report "$DELIVERY/report.json" --verify-out "$DELIVERY/verify_final.json"
echo "[product] 交付目录：$DELIVERY/DELIVERY.md" >&2
