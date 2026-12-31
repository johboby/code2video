#!/usr/bin/env bash
# 逐句音轨工作流：配音清单 -> 逐句生成（可续跑）-> 出片前体检 -> 出片 -> 验收。
# 服务可达时 make_neural_track 直接产出 Edge 神经音色；不可达时可把真人录音
# 按 <镜头 id>.wav 放进 TRACK 目录后重跑本脚本（--skip-existing 会跳过已有段）。
set -euo pipefail
cd "$(dirname "$0")/.."

SPEC="${SPEC:-examples/spec_ai_trends_2026.edgetts.json}"
TRACK="${TRACK:-./voice_zh}"
OUT="${OUT:-output/ai_trends_2026_from_track.mp4}"
REPORT="${OUT%.mp4}_report.json"
CACHE="${CACHE:-/tmp/c2v_track_cache}"
PLAN="${PLAN:-${TRACK}/voice_plan.json}"
mkdir -p "$(dirname "$TRACK")" "$(dirname "$OUT")"

echo "== 1/6 导出逐句配音清单 =="
python -m code2video --spec "$SPEC" --voice-plan "$PLAN" --voice-plan-format json \
  | python3 -c 'import json,sys;d=json.load(sys.stdin);print("  ",d["segments"],"句 /累计可用朗读",d["total_target_speech_sec"],"s")'
python -m code2video --spec "$SPEC" --voice-plan "${PLAN%.json}.md" --voice-plan-format md >/dev/null
echo "  人可读清单: ${PLAN%.json}.md"

echo "== 2/6 逐句生成音轨（可中断续跑） =="
python tools/make_neural_track.py --spec "$SPEC" --backend edge \
  --out-dir "$TRACK" --spec-style --roles --skip-existing || {
    echo "  [note] 逐句生成未完成；可把真人录音按 <镜头 id>.wav 放进 $TRACK 后续跑" >&2
  }

echo "== 3/6 出片前体检 =="
python -m code2video --spec "$SPEC" --voice-doctor "$TRACK" > "${OUT%.mp4}_doctor.json" || {
  python3 -c '
import json,sys
d=json.load(open(sys.argv[1],encoding="utf-8"))
print("  [fail]",d["passed"],"/",d["total"],"项通过")
for c in d["checks"]:
    if not c["pass"]: print("   -",c["check"],":",c["detail"])
a=d.get("advisory",{})
if a.get("will_be_blocked_by_check_34"): print("  [warn]",a["warning"])
' "${OUT%.mp4}_doctor.json"
  exit 2
}
python3 -c '
import json,sys
d=json.load(open(sys.argv[1],encoding="utf-8"))
a=d.get("advisory",{})
print("  体检 PASS",d["passed"],"/",d["total"])
if a.get("will_be_blocked_by_check_34"): print("  [warn]",a["warning"])
' "${OUT%.mp4}_doctor.json"

echo "== 4/6 出片前预检（与出片配置一致） =="
python -m code2video --spec "$SPEC" --voice-backend segments \
  --voice-segments-dir "$TRACK" --strict-preflight --out "$OUT" > "${OUT%.mp4}_preflight.json" || {
  python3 -c '
import json,sys
d=json.load(open(sys.argv[1],encoding="utf-8"))
print("  [preflight]",d["verdict"],d["passed"],"/",d["total"],"项通过")
for c in d["checks"]:
    if not c["pass"]: print("   -",c["check"],":",c["detail"],"\n     fix:",c["fix"])
' "${OUT%.mp4}_preflight.json"
  exit 2
}
python3 -c '
import json,sys
d=json.load(open(sys.argv[1],encoding="utf-8"))
print("  预检",d["verdict"],d["passed"],"/",d["total"],"预计失败验收项",d["predicted_verify_failures"])
' "${OUT%.mp4}_preflight.json"

echo "== 5/6 出片 =="
python -m code2video --spec "$SPEC" --theme-tokens examples/theme_ocean.json \
  --voice-backend segments --voice-segments-dir "$TRACK" --require-natural-voice \
  --out "$OUT" --report "$REPORT" --cache-dir "$CACHE" --workers 4

echo "== 6/6 验收 =="
python -m code2video --verify "$OUT" --report "$REPORT" --verify-out "${OUT%.mp4}_verify.json"
echo "[done] $OUT"
