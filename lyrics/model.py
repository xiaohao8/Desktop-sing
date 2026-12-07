"""统一歌词数据模型（方案 B：只在解析边界归一，渲染层不动）。

结构借鉴 amll-dev/applemusic-like-lyrics（AGPL-3.0）的 LyricLine/LyricWord，
但**独立重写、不复制其代码**；AGPL 只可参考思路。

设计边界（重要）
----------------
* 这是「承载 + 归一」的容器，**不改变任何现有行为**：解析出口可以先构造 `Lyric`，
  再 `to_legacy()` 原样喂给现有渲染（lines/words/trans/roma 四元组）。
* `from_legacy` / `to_legacy` 是**唯一**一对新旧形态转换点，别处不再手工解包四元组。
* 时间统一为**绝对毫秒**；`end_ms = start_ms + dur_ms`。legacy 用秒，转换处 ×1000。
* 预留 `is_bg`/`is_duet`/`agent`/`roman`（每字音译）字段，但**当前不实现**其来源，
  避免半成品——将来解锁背景人声/对唱时再填。
"""
from dataclasses import dataclass, field


@dataclass
class LyricWord:
    start_ms: int
    end_ms: int
    text: str
    roman: str = ""          # 每字音译（预留，暂不产出）


@dataclass
class LyricLine:
    text: str
    start_ms: int
    end_ms: int
    words: list = field(default_factory=list)     # list[LyricWord]
    translate: str = ""       # 行级译文（预留扩展为独立时间轴）
    roman: str = ""           # 行级音译
    is_bg: bool = False       # 背景人声（预留）
    is_duet: bool = False     # 对唱（预留）
    agent: str = ""           # 演唱者标识（预留）


@dataclass
class Lyric:
    lines: list = field(default_factory=list)     # list[LyricLine]
    trans: list = field(default_factory=list)     # [[start_ms, 文本]] 独立行级译文时间轴
    roma: list = field(default_factory=list)      # [[start_ms, 文本]] 独立行级音译
    meta: dict = field(default_factory=dict)


def _ms(sec) -> int:
    try:
        return int(round(float(sec) * 1000))
    except (TypeError, ValueError):
        return 0


def _sec(ms: int) -> float:
    return round(ms / 1000.0, 3)


def from_legacy(lines, words=None, trans=None, roma=None, duration: float = 0.0) -> Lyric:
    """四元组 → Lyric。

    lines: [[t_秒, 文本]]；words: {行号: [[t_秒, 时长_秒, 词]]}；
    trans/roma: [[t_秒, 文本]]。duration 秒，用于给末行补 end_ms。
    """
    lines = lines or []
    words = words or {}
    out_lines = []
    n = len(lines)
    dur_ms = _ms(duration)
    for i, row in enumerate(lines):
        try:
            start = _ms(row[0])
            text = str(row[1] if len(row) > 1 else "")
        except (TypeError, IndexError):
            continue
        # 行结束 = 下一行开始；末行用曲目时长，缺时长给 8s 尾
        if i + 1 < n:
            end = _ms(lines[i + 1][0])
        else:
            end = dur_ms if dur_ms > start else start + 8000
        wl = []
        for w in (words.get(i) or []):
            try:
                ws = _ms(w[0])
                wdur = _ms(w[1]) if len(w) > 1 else 0
                wtext = str(w[2] if len(w) > 2 else "")
            except (TypeError, IndexError):
                continue
            wl.append(LyricWord(start_ms=ws, end_ms=ws + wdur, text=wtext))
        out_lines.append(LyricLine(text=text, start_ms=start, end_ms=end, words=wl))
    return Lyric(
        lines=out_lines,
        trans=[[_ms(t), str(x)] for t, x in (trans or []) if t is not None],
        roma=[[_ms(t), str(x)] for t, x in (roma or []) if t is not None],
    )


def to_legacy(lyric: Lyric):
    """Lyric → (lines, words, trans, roma)，交还给现有渲染。"""
    lines, words = [], {}
    for i, ln in enumerate(lyric.lines):
        lines.append([_sec(ln.start_ms), ln.text])
        if ln.words:
            words[i] = [[_sec(w.start_ms), _sec(w.end_ms - w.start_ms), w.text]
                        for w in ln.words]
    trans = [[_sec(t), x] for t, x in lyric.trans]
    roma = [[_sec(t), x] for t, x in lyric.roma]
    return lines, words, trans, roma
