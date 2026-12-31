"""文本正规化（Text Normalization）：把字幕/说明文字转成能自然念出来的中文。

共振峰合成器只能处理汉字；数字、百分号、单位、版本号若不转换会被前端
直接丢弃或变成停顿，导致「命中率 90%」念成「命中率」——数字根本没出声。
本模块在韵律规划前统一展开，且保持确定性、无依赖、可单测。
"""

from __future__ import annotations

import re

_DIG = {"0": "零", "1": "一", "2": "二", "3": "三", "4": "四",
        "5": "五", "6": "六", "7": "七", "8": "八", "9": "九"}
_UNIT = {
    "%": "百分之", "％": "百分之",
    "倍": "倍", "个": "个", "种": "种", "项": "项", "帧": "帧",
    "秒": "秒", "分钟": "分钟", "分": "分", "小时": "小时",
    "万": "万", "亿": "亿", "千": "千", "百": "百",
}
# 常见技术缩写：按中文口语习惯读，避免逐字母拼读的机械感
_ABBR = {
    "API": "接口", "CPU": "处理器", "GPU": "显卡", "RAM": "内存",
    "TTS": "语音合成", "JSON": "杰森", "YAML": "亚姆尔",
    "BPM": "节拍", "LUFS": "响度单位", "MP4": "视频文件",
    "SRT": "字幕文件", "WAV": "音频文件", "CLI": "命令行",
    "DSL": "描述语言", "CI": "持续集成", "FFmpeg": "编解码工具",
    "MD5": "校验值", "Hz": "赫兹", "dB": "分贝",
}
_SYMBOL = {
    "+": "加", "×": "乘", "x": "乘", "→": "到", "->": "到",
    "&": "和", "/": "或", "~": "约", "≈": "约",
    "=": "等于", ">": "大于", "<": "小于",
}


def _int_to_zh(s: str) -> str:
    """整数 -> 中文读法（支持到万亿，覆盖指标/帧数/年份量级）。"""
    n = int(s)
    if n == 0:
        return "零"
    if n < 10:
        return _DIG[s]
    if n < 20:
        return "十" if n == 10 else "十" + _DIG[str(n % 10)]
    if n < 100:
        return _DIG[str(n // 10)] + "十" + (_DIG[str(n % 10)] if n % 10 else "")
    if n < 1000:
        r = _DIG[str(n // 100)] + "百"
        t = n % 100
        if t == 0:
            return r
        if t < 10:
            return r + "零" + _DIG[str(t)]
        return r + _int_to_zh(str(t))
    if n < 10000:
        r = _int_to_zh(str(n // 1000)) + "千"
        t = n % 1000
        if t == 0:
            return r
        if t < 100:
            return r + "零" + ("一" if 10 <= t < 20 else "") + _int_to_zh(str(t))
        return r + _int_to_zh(str(t))
    # 四位以上按「万 / 亿 / 万亿」分组
    for div, name in ((10 ** 12, "万亿"), (10 ** 8, "亿"), (10 ** 4, "万")):
        if n >= div:
            hi, lo = n // div, n % div
            out = _int_to_zh(str(hi)) + name
            if lo:
                if lo < div // 10:
                    out += "零"
                out += _int_to_zh(str(lo))
            return out
    return "".join(_DIG[c] for c in s)


def _num_to_zh(s: str) -> str:
    if "." in s:
        a, b = s.split(".", 1)
        return _int_to_zh(a) + "点" + "".join(_DIG[c] for c in b)
    return _int_to_zh(s)


def _percent(m: re.Match) -> str:
    return "百分之" + _num_to_zh(m.group(1))


def normalize_for_speech(text: str) -> str:
    """字幕/说明文字 -> 适合中文韵律前端的口语文本。幂等、确定性。"""
    if not text:
        return ""
    s = str(text).strip()

    # 版本号：v0.5 / V2.0 -> 版本零点五
    s = re.sub(r"\b[Vv](\d+(?:\.\d+)*)\b",
               lambda m: "版本" + _num_to_zh(m.group(1)), s)
    # 百分号（先于普通数字与单位）
    s = re.sub(r"(\d+(?:\.\d+)?)\s*[%％]", _percent, s)
    # 英文缩写（最长匹配）
    if _ABBR:
        pat = "|".join(re.escape(k) for k in sorted(_ABBR, key=len, reverse=True))
        s = re.sub(rf"\b({pat})\b", lambda m: _ABBR[m.group(1)], s)
    # 阿拉伯数字（含小数、逗号千分位）
    s = re.sub(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?![\w])",
               lambda m: _num_to_zh(m.group(1).replace(",", "")), s)
    # 常见符号（只替换未被中文包围的独立符号）
    for k, v in _SYMBOL.items():
        s = s.replace(k, v)
    # 单位前的空格、多余空白与重复标点
    s = re.sub(r"\s+", "", s)
    # 版本号/百分号展开后可能与用户原文里的引导词重复（在空白清理之后处理）
    s = s.replace("版本版本", "版本").replace("百分之百分之", "百分之")
    s = re.sub(r"([，。！？、；：]){2,}", lambda m: m.group(1)[0], s)
    return s


def speech_chars(text: str) -> set:
    """提取可比对的中文字符集合，用于字幕/旁白内容一致性检查。"""
    return {c for c in str(text) if "\u4e00" <= c <= "\u9fff"}


def bigrams(text: str) -> set:
    cs = [c for c in str(text) if "\u4e00" <= c <= "\u9fff"]
    return {tuple(cs[i:i + 2]) for i in range(len(cs) - 1)}


def alignment_score(caption: str, narration: str) -> float:
    """字幕中文字符在旁白中的覆盖率（口语化改写会删词，方向取单向覆盖）。"""
    a, b = speech_chars(caption), speech_chars(narration)
    if not a:
        return 1.0
    return len(a & b) / len(a)
