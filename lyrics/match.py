"""歌词/曲目匹配打分引擎。

移植自 WXRIW/Lyricify-Lyrics-Helper（Apache-2.0）的 `CompareHelper` / `NameMatch`
/ `ArtistMatch` / `DurationMatch` / `StringHelper.ComputeTextSame`，用 Python 重写
并做了本地化（简繁、全角、中文版本后缀）。不是复制源码，是按其公开的算法结构
与阈值重新实现；许可证要求保留出处声明，故在此注明。

为什么需要它
------------
现有 `score_lyrics` 主要按「逐字/翻译/行数/时长覆盖」给候选排序，但对
「同名不同版本」判得粗：录音室版 vs Live vs 翻唱 vs Explicit，光靠时长和行数
分不清，导致取错版本。这套引擎把「标题 / 歌手 / 时长 / 专辑」分维度归到 6 档，
再加权，并专门处理版本后缀剥离 —— 正是区分同名不同版本的判据。

设计要点（都来自 Lyricify）
--------------------------
* 每个维度归 6 档：Perfect7 / VeryHigh6 / High5 / Medium4 / Low2 / NoMatch0；
  拿不到的维度记 None。
* **缺失字段重归一**：只对「双方都拿得到」的维度加权求和，再除以这些维度的权重和，
  保证不会因为某平台没给专辑字段就被冤枉低分。
* 时长权重不否决：时长只作为一个维度参与，绝不单独毙掉候选（试听片段时长 ≠ 错曲）。
"""
import re

PERFECT, VERY_HIGH, HIGH, MEDIUM, LOW, NO_MATCH = 7, 6, 5, 4, 2, 0

# 版本/剪辑后缀关键词：主标题相同、只差这些 → 视为同一曲的不同版本
_VERSION_WORDS = (
    "live", "acoustic", "remix", "cover", "deluxe", "explicit", "clean",
    "version", "ver", "special edition", "bonus track", "inst", "instrumental",
    "karaoke", "dj", "mv", "radio", "single", "album", "concert", "tour",
    "remaster", "edit", "take", "demo", "rnb", "a cappella",
    "现场", "演唱会", "伴奏", "翻唱", "重制", "remix版", "live版", "试听",
    "taylor's version", "taylor version",
)
_VERSION_RE = re.compile(
    r"(" + "|".join(re.escape(w) for w in _VERSION_WORDS) + r")", re.I)

# 「变速版本」单独一组：这类版本不是换个录音，而是**整条时间轴被按比例压缩**，
# 靠 ±offset 永远对不上（1.2x 版每一行都会越走越早）。2026-12-02 实测：
# 播《你要的全拿走》(QQ 报 252s)，酷狗返回的却是「水手怕水1.2x版」的逐字——
# 93 行、末行 234.9s，和 252s 只差 17s，落进「正常长尾奏」的容差里被放行，
# 结果整首歌词比人声快一截。判据只有标题里的变速标记本身最可靠。
_SPEED_TAG_RE = re.compile(
    r"(\d\.\d\s*x|\d+\s*倍速|倍速版|加速版|减速版|变速版|变速|"
    r"女声版|男声版|升调版|降调版|dj版|抖音)", re.I)


def speed_tags(s: str) -> set:
    """标题里的变速/变调标记集合，如 ``{"1.2x"}``。没有则空集。"""
    return {m.group(1).lower().replace(" ", "") for m in _SPEED_TAG_RE.finditer(s or "")}


def speed_conflict(lyric_title: str, play_title: str) -> bool:
    """歌词标题带的变速标记，播放标题里没有 → 是另一个变速版本。

    只判「歌词多出来的标记」这一个方向：播放标题自己是 1.2x 版时，普通版
    歌词同样对不上，但那种情况由时长/行距判据兜住，这里不重复否决。
    """
    extra = speed_tags(lyric_title) - speed_tags(play_title)
    return bool(extra)

# 全角 → 半角（只处理影响比较的标点）
_FW = {"（": "(", "）": ")", "［": "[", "］": "]", "【": "(", "】": ")",
       "「": "(", "」": ")", "－": "-", "ー": "-", "，": ",", "．": ".",
       "：": ":", "；": ";", "！": "!", "？": "?", "　": " ", "’": "'",
       "‘": "'", "“": '"', "”": '"'}


def normalize(s: str) -> str:
    """比较前归一：小写、全角转半角、方括号转圆括号、压缩空白。"""
    if not s:
        return ""
    out = []
    for ch in str(s):
        out.append(_FW.get(ch, ch))
    t = "".join(out).lower()
    t = t.replace("[", "(").replace("]", ")")
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _split_versions(s: str):
    """返回 (主标题, 版本标签集合)。反复剥离结尾的 (…) / - xxx 版本标记。"""
    tags = set()
    main = s
    changed = True
    while changed:
        changed = False
        m = re.search(r"\(([^()]*)\)\s*$", main)
        if m and _VERSION_RE.search(m.group(1)):
            tags.add(m.group(1).strip())
            main = main[:m.start()].strip()
            changed = True
            continue
        m = re.search(r"[\-\u2013]\s*([^\-\u2013]+)$", main)
        if m and _VERSION_RE.search(m.group(1)):
            tags.add(m.group(1).strip())
            main = main[:m.start()].strip()
            changed = True
    return main, tags


def _lcs_ratio(a: str, b: str) -> float:
    """最长公共子序列占较长串百分比（0~100）。"""
    if not a or not b:
        return 0.0
    la, lb = len(a), len(b)
    prev = [0] * (lb + 1)
    for i in range(1, la + 1):
        cur = [0] * (lb + 1)
        ai = a[i - 1]
        for j in range(1, lb + 1):
            cur[j] = (prev[j - 1] + 1 if ai == b[j - 1]
                      else max(prev[j], cur[j - 1]))
        prev = cur
    return 100.0 * prev[lb] / max(la, lb)


def name_match(a, b):
    """标题匹配档位；任一方为空返回 None（不参与）。"""
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return None
    if na == nb:
        return PERFECT
    # " - " 与 "()" 结构互换后相等
    if re.sub(r"\(([^()]*)\)", r" - \1", na) == re.sub(r"\(([^()]*)\)", r" - \1", nb):
        return VERY_HIGH
    ma, ta = _split_versions(na)
    mb, tb = _split_versions(nb)
    if ma and ma == mb and (ta or tb):
        if ta and tb and ta != tb:
            return HIGH          # 都带版本标记且不同（如 Live vs Acoustic）
        return VERY_HIGH         # 主标题同、仅一方标了版本（录音室 vs Live）
    if len(na) == len(nb) and na:
        same = sum(1 for x, y in zip(na, nb) if x == y) / len(na)
        if same >= (0.5 if len(na) <= 3 else 0.8):
            return HIGH          # 等长异体字容忍
    r = _lcs_ratio(na, nb)
    if r > 90:
        return VERY_HIGH
    if r > 80:
        return HIGH
    if r > 68:
        return MEDIUM
    if r > 55:
        return LOW
    return NO_MATCH


def _split_artists(s):
    if not s:
        return []
    parts = re.split(r"[,，/&、]|\s+\be\b\s+|\s+\bfeat\.?\s+", str(s), flags=re.I)
    return [normalize(p) for p in parts if p and p.strip()]


def artist_match(a, b):
    """歌手匹配档位；任一方为空返回 None。"""
    la, lb = _split_artists(a), _split_artists(b)
    if not la or not lb:
        return None
    sa, sb = set(la), set(lb)
    if sa == sb:
        return PERFECT
    inter = sa & sb
    if len(la) > 5 and ("various" in la[0] or "群星" in la[0] or " Various Artists" in str(a)):
        return VERY_HIGH         # 歌单/群星特判
    if inter and (len(inter) >= len(sa) - 1 and len(inter) >= len(sb) - 1):
        return VERY_HIGH         # 只差一个艺人
    if inter:
        return HIGH if len(inter) >= 2 else MEDIUM
    r = _lcs_ratio(" ".join(sorted(sa)), " ".join(sorted(sb)))
    return LOW if r > 60 else NO_MATCH


def duration_match(ms_a, ms_b):
    """时长匹配档位（毫秒）；任一无效返回 None。"""
    try:
        a, b = float(ms_a), float(ms_b)
    except (TypeError, ValueError):
        return None
    if a <= 0 or b <= 0:
        return None
    d = abs(a - b)
    if d < 1:
        return PERFECT
    if d < 300:
        return VERY_HIGH
    if d < 700:
        return HIGH
    if d < 1500:
        return MEDIUM
    if d < 3500:
        return LOW
    return NO_MATCH


_WEIGHTS = {"title": 1.0, "artist": 1.0, "duration": 1.0, "album": 0.4}


def compare(title_a, artist_a, dur_ms_a, title_b, artist_b, dur_ms_b,
            album_a=None, album_b=None):
    """加权归一分（0~7）：只对双方都拿得到的维度求平均。全 None 返回 None。"""
    dims = {
        "title": name_match(title_a, title_b),
        "artist": artist_match(artist_a, artist_b),
        "duration": duration_match(dur_ms_a, dur_ms_b),
    }
    if album_a and album_b:
        dims["album"] = name_match(album_a, album_b)
    avail = [(w, lv) for k, w in _WEIGHTS.items()
             if k in dims and dims[k] is not None for lv in [dims[k]]]
    if not avail:
        return None
    num = sum(w * lv for w, lv in avail)
    den = sum(w for w, _ in avail)
    return num / den if den else None


def word_line_match_rate(lines, words) -> float:
    """逐字文本拼回去 vs 该行文本 的匹配率（0~1）。无逐字返回 1.0（不判）。

    借鉴 EasyDesktopLyrics：逐字数据若和行文本对不上（匹配率<0.6），多半是
    串了别的版本的逐字，不该当「有逐字」加分、也不该拿它做逐字高亮。
    """
    if not words:
        return 1.0
    items = words.items() if isinstance(words, dict) else enumerate(words)
    checked = ok = 0
    for idx, chunks in items:
        try:
            line_text = normalize(lines[idx][1])
        except (IndexError, TypeError, KeyError):
            continue
        try:
            wtext = normalize("".join(str(c[2]) for c in chunks if len(c) > 2))
        except (TypeError, IndexError):
            continue
        if not line_text and not wtext:
            continue
        checked += 1
        if line_text == wtext or _lcs_ratio(line_text, wtext) >= 80:
            ok += 1
    return (ok / checked) if checked else 1.0


def verdict(score):
    """归一分 → 档位标签，便于排序与日志。"""
    if score is None:
        return "unknown"
    if score > 6.5:
        return "same"           # 基本同一版本
    if score > 5.5:
        return "same_work"      # 同一作品、可能不同版本
    if score > 4.0:
        return "likely"
    if score > 2.5:
        return "weak"
    return "different"
