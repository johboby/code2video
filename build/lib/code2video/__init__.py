"""code2video: 本地、离线、确定性的「Video as Code」编排引擎。"""

__version__ = "1.9.1"

from .orchestrate import Composition, define_scene, load_plugins
from .brief import expand_brief, load_brief
from .studio import init_project, plan_from_brief, run_batch
from .textnorm import normalize_for_speech, alignment_score
from .mix import prosody_metrics
from .contact_sheet import render_contact_sheet
from .selftest import run_selftest
from .word_timing import segment_timing, highlight_at
from .timing_export import export_word_timings
from .remotion_export import export_remotion, validate_project, timeline_data
from .reverse import reverse_video, inspect_video, spec_from_report, brief_from_report
from .theme_tokens import parse_tokens, inspect_tokens, theme_to_tokens
from .diff import diff_specs, diff_chart
from .audio_forensics import voice_forensics, speaker_timbre, spectral_envelope
from .voice_plan import voice_plan, write_voice_plan, doctor_track
from .preflight import preflight, write_preflight
from .autofix import autofix, write_autofix
from .snapshot import make_snapshot, read_snapshot, sha_of, enrich_snapshot
from .remix import remix, load_manifest
from .provenance import lineage_tree, verify_provenance, build_provenance
from .paradigm import paradigm_map, markdown_table
from .standards import gate_report, STANDARDS
from .buildgraph import build_key, build_manifest, verify_manifest
from .alignment import feature_table, evaluate as evaluate_alignment
from .ir import ir_from_spec, ir_to_spec, verify_ir
from .timeline import check_laws, seq, par, repeat
from .constraints import solve as solve_constraints
from .product_build import deliver as product_deliver, pack_delivery
from .product_batch import run as run_product_batch, plan as plan_product_batch
from .review_deck import render_review, verify_review, srt_to_vtt
# 工程工具模块用惰性属性导出：它们彼此有函数内延迟导入，若进 __init__ 顶层
# 导入链，一旦有人把延迟导入提到模块级就会形成 import 期环，连 CLI 都起不来。
_LAZY_EXPORTS = {
    "truth": "metadata", "check_names": "metadata",
    "selftest_names": "metadata", "commands": "metadata",
    "export_capabilities": "metadata",
    "audit": "tech_audit", "verify_audit": "tech_audit",
    "write_audit": "tech_audit",
    "graph": "architecture", "health": "architecture",
    "verify_health": "architecture", "levels": "architecture",
    "run_contracts": "contracts", "verify_contracts": "contracts",
    "capture": "baseline", "compare": "baseline", "verify_baseline": "baseline",
    "analyze": "impact", "verify_impact": "impact",
    "api_snapshot": "api_contract", "verify_snapshot": "api_contract",
    "run_health": "healthcheck", "verify_health_check": "healthcheck",
    "markdown_health": "healthcheck",
}


def __getattr__(name: str):
    mod = _LAZY_EXPORTS.get(name)
    if mod is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module
    value = getattr(import_module(f".{mod}", __name__), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(_LAZY_EXPORTS))
from .voice import (NEURAL_BACKENDS, NeuralVoiceUnavailable, voice_backends_ready,
                     edge_ssml, EDGE_STYLE_MAP,
                     auto_assign_edge_voices, EDGE_ZH_VOICES)

__all__ = [
    "Composition", "define_scene", "load_plugins",
    "expand_brief", "load_brief", "normalize_for_speech", "alignment_score",
    "init_project", "plan_from_brief", "run_batch", "prosody_metrics",
    "render_contact_sheet", "run_selftest", "segment_timing",
    "highlight_at", "export_word_timings", "export_remotion",
    "validate_project", "timeline_data", "reverse_video",
    "inspect_video", "spec_from_report", "brief_from_report",
    "parse_tokens", "inspect_tokens", "theme_to_tokens", "diff_specs",
    "diff_chart", "NEURAL_BACKENDS", "NeuralVoiceUnavailable",
    "voice_backends_ready", "edge_ssml", "EDGE_STYLE_MAP",
    "auto_assign_edge_voices", "EDGE_ZH_VOICES",
    "voice_forensics", "speaker_timbre", "spectral_envelope",
    "voice_plan", "write_voice_plan", "doctor_track",
    "preflight", "write_preflight", "autofix", "write_autofix",
    "make_snapshot", "read_snapshot", "sha_of", "enrich_snapshot",
    "remix", "load_manifest",
    "lineage_tree", "verify_provenance", "build_provenance",
    "paradigm_map", "markdown_table", "gate_report", "STANDARDS",
    "build_key", "build_manifest", "verify_manifest",
    "feature_table", "evaluate_alignment",
    "ir_from_spec", "ir_to_spec", "verify_ir",
    "check_laws", "seq", "par", "repeat", "solve_constraints",
    "product_deliver", "pack_delivery",
    "run_product_batch", "plan_product_batch",
    "render_review", "verify_review", "srt_to_vtt",
    "truth", "check_names", "selftest_names", "commands",
    "export_capabilities", "audit", "verify_audit", "write_audit",
    "graph", "health", "verify_health", "levels",
    "run_contracts", "verify_contracts",
    "capture", "compare", "verify_baseline",
    "analyze", "verify_impact",
    "api_snapshot", "verify_snapshot",
    "run_health", "verify_health_check", "markdown_health",
]
