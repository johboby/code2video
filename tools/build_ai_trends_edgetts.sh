#!/usr/bin/env bash
# 用 edge-tts 神经音色制作《人工智能技术趋势 2026》。
# 需要能访问 Edge 朗读服务；不可达时直接停止，绝不回退机械音。
set -euo pipefail
cd "$(dirname "$0")/.."

SPEC="${SPEC:-examples/spec_ai_trends_2026.edgetts.json}"
OUT="${OUT:-output/ai_trends_2026_edgetts.mp4}"
REPORT="${OUT%.mp4}_report.json"
CACHE="${CACHE:-/tmp/c2v_edgetts_cache}"
VOICE="${VOICE:-}"          # 覆盖音色，如 zh-CN-YunyangNeural
STYLE="${STYLE:-}"          # 覆盖风格，如 newscast / documentary
VOICE_ARGS=()
[ -n "$VOICE" ] && VOICE_ARGS+=(--voice-id "$VOICE")
[ -n "$STYLE" ] && VOICE_ARGS+=(--voice-style "$STYLE")
CHECKS="$(python -m code2video --capabilities | python3 -c \
  'import json,sys;print(json.load(sys.stdin)["quality_checks"])')"

echo "== 1/4 语音后端探测 =="
python -m code2video --voice-probe | python3 -c '
import json,sys
d=json.load(sys.stdin)
b=d["backends"]
print("  edge-tts 包:", b["edge-tts"], " 神经音源就绪:", b["neural_ready"])
if not b["neural_ready"]:
    print("  [stop] Edge 朗读服务不可达。请检查网络/代理（EDGE_TTS_PROXY），"
          "或改用逐句音轨目录：--voice-backend segments --voice-segments-dir DIR")
    sys.exit(2)
'

echo "== 2/4 出片前预检 =="
python -m code2video --spec "$SPEC" --voice-backend edge --require-natural-voice \
  "${VOICE_ARGS[@]}" --theme-tokens examples/theme_ocean.json \
  --strict-preflight --out "$OUT" > "${OUT%.mp4}_preflight.json" || {
  python3 -c '
import json,sys
d=json.load(open(sys.argv[1],encoding="utf-8"))
print("  [preflight]",d["verdict"],d["passed"],"/",d["total"],"项通过")
for c in d["checks"]:
    if not c["pass"]: print("   -",c["check"],":",c["detail"],"\n     fix:",c["fix"])
' "${OUT%.mp4}_preflight.json"
  exit 2
}
echo "  预检 PASS；预计失败验收项 []"

echo "== 3/4 出片（edge-tts 神经音色 + 硬性要求） =="
python -m code2video --spec "$SPEC" \
  --theme-tokens examples/theme_ocean.json \
  --voice-backend edge --require-natural-voice \
  "${VOICE_ARGS[@]}" \
  --out "$OUT" --report "$REPORT" --cache-dir "$CACHE" --workers 4

echo "== 4/4 ${CHECKS} 项验收 =="
python -m code2video --verify "$OUT" --report "$REPORT" --verify-out "${OUT%.mp4}_verify.json"

echo "[done] $OUT"
