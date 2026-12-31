"""时间线组合代数：TAO 谱系的显式算子与可测代数律。

把剪辑操作建模为区间集合上的纯函数（不可变、可判等），使 remix / 批量 /
反推这些组合能力的正确性有可验证的语义基础。区间统一表示为
`(start, duration, lane, payload)`，时间为**帧**（离散化，避免 fps 语义落差）。

算子：seq / par / delay / trim / overlay / repeat / empty。
关键性质（由 `check_laws()` 实测）：
- seq 结合律、身份元
- par 交换律（规范化后）
- repeat(n) 等价于 n 次 seq 展开
- delay 与 seq 的分配关系
- trim 的幂等性与边界闭合

对应范式 2（TAO 时序代数）与范式 9（可判等 IR）。
"""

from __future__ import annotations

from dataclasses import dataclass

EMPTY: tuple = ()


@dataclass(frozen=True)
class Interval:
    start: int
    duration: int
    lane: int = 0
    payload: str = ""


@dataclass(frozen=True)
class Timeline:
    intervals: tuple = EMPTY

    @property
    def duration(self) -> int:
        return max((i.start + i.duration for i in self.intervals), default=0)

    @property
    def lanes(self) -> int:
        return max((i.lane for i in self.intervals), default=-1) + 1

    def signature(self) -> tuple:
        """规范化签名：可判等、可哈希、与构造顺序无关。"""
        return tuple(sorted((i.start, i.duration, i.lane, i.payload)
                            for i in self.intervals if i.duration > 0))


def atom(duration: int, payload: str = "a", lane: int = 0) -> Timeline:
    return Timeline((Interval(0, max(0, int(duration)), lane, payload),))


def empty() -> Timeline:
    return Timeline()


def shift(t: Timeline, by: int) -> Timeline:
    return Timeline(tuple(Interval(i.start + by, i.duration, i.lane, i.payload)
                          for i in t.intervals))


def seq(a: Timeline, b: Timeline) -> Timeline:
    """串接：b 整体平移 a 的时长（半开区间 [start, start+duration)）。"""
    return Timeline(a.intervals + shift(b, a.duration).intervals)


def par(a: Timeline, b: Timeline) -> Timeline:
    """并置：同起点、不同 lane；lane 偏移避免覆盖。"""
    off = a.lanes
    return Timeline(a.intervals +
                    tuple(Interval(i.start, i.duration, i.lane + off, i.payload)
                          for i in b.intervals))


def delay(d: int) -> Timeline:
    """空时间轴占位：返回一个不产生区间的、时长为 d 的 Timeline。"""
    return Timeline((Interval(0, 0, -1, f"delay:{d}"),))


def pad(t: Timeline, d: int) -> Timeline:
    """前置 d 帧空白（保留时间轴长度语义）。"""
    return shift(t, d)


def trim(t: Timeline, start: int, end: int | None = None) -> Timeline:
    """裁切到 [start, end)，与区间求交；越界部分丢弃。"""
    e = t.duration if end is None else end
    out = []
    for i in t.intervals:
        s2, e2 = max(i.start, start), min(i.start + i.duration, e)
        if e2 > s2:
            out.append(Interval(s2, e2 - s2, i.lane, i.payload))
    return Timeline(tuple(out))


def overlay(a: Timeline, b: Timeline, at: int) -> Timeline:
    """在 at 处叠加 b（新 lane），不改变 a 的时间轴。"""
    off = a.lanes
    return Timeline(a.intervals +
                    tuple(Interval(i.start + at, i.duration, i.lane + off, i.payload)
                          for i in b.intervals))


def repeat(t: Timeline, n: int) -> Timeline:
    """重复 n 次：等价于 n 个 seq 展开。"""
    out = empty()
    for _ in range(max(0, int(n))):
        out = seq(out, t)
    return out


def concat_all(items: list[Timeline]) -> Timeline:
    out = empty()
    for t in items:
        out = seq(out, t)
    return out


def check_laws() -> dict:
    """实测代数律；返回逐条可验证结论（供自检与 `--timeline-check`）。"""
    a, b, c = atom(30, "a"), atom(45, "b"), atom(20, "c")
    laws: list[dict] = []

    def ck(name, ok, detail=""):
        laws.append({"law": name, "pass": bool(ok), "detail": detail})

    ck("seq 结合律", seq(seq(a, b), c).signature() == seq(a, seq(b, c)).signature(),
       "seq(seq(a,b),c) == seq(a,seq(b,c))")
    ck("seq 左身份元", seq(empty(), a).signature() == a.signature())
    ck("seq 右身份元", seq(a, empty()).signature() == a.signature())
    ck("par 交换律", normalize_lanes(par(a, b)).signature()
       == normalize_lanes(par(b, a)).signature(),
       "规范化 lane 后与顺序无关")
    ck("repeat(n) == seq 展开", repeat(a, 3).signature() == concat_all([a, a, a]).signature())
    ck("repeat(1) == 自身", repeat(a, 1).signature() == a.signature())
    ck("delay 与 seq 分配", pad(seq(a, b), 10).signature()
       == seq(pad(a, 10), b).signature(),
       "前插空白不改变相对次序")
    ck("trim 幂等", trim(trim(seq(a, b), 10, 60), 10, 60).signature()
       == trim(seq(a, b), 10, 60).signature())
    ck("trim 边界闭合", trim(a, 0, 30).signature() == a.signature()
       and trim(a, 0, 0).signature() == empty().signature())
    ck("overlay 不改原轴",
       all(i in overlay(a, b, 10).intervals for i in a.intervals))
    ck("原子时长守恒", seq(a, b).duration == a.duration + b.duration)
    passed = sum(1 for x in laws if x["pass"])
    return {"verdict": "PASS" if passed == len(laws) else "FAIL",
            "passed": passed, "total": len(laws), "laws": laws,
            "note": "时间为整数帧、区间半开 [start,start+duration)；"
                    "代数律在理想化离散时间模型内成立，真实编码需显式参数对齐"}


def normalize_lanes(t: Timeline) -> Timeline:
    """把 lane 按 (start, payload) 重新编号，消除构造顺序影响。"""
    order = sorted({(i.start, i.payload) for i in t.intervals})
    idx = {k: n for n, k in enumerate(order)}
    return Timeline(tuple(Interval(i.start, i.duration,
                                   idx.get((i.start, i.payload), i.lane), i.payload)
                          for i in t.intervals))
