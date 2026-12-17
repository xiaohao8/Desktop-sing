# -*- coding: utf-8 -*-
"""歌词获取与解析：QQ音乐 / 网易云（含逐字 YRC）-> LRCLIB 兜底。

从 lyrics_overlay 抽出：多源竞速、评分、清洗、翻译/罗马音、封面取色。
"""
import base64
import hashlib
import json
import os
import random
import re
import socket
import string
import threading
import time
import traceback
import urllib.parse
import urllib.request
import weakref
import zlib

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor

import ui_theme
from lyrics import match as _lyric_match

from app.cache import prune_cache
from app.env import BROWSER_UA, CACHE_DIR, CFG_DIR, log

_LRCLIB_UA_DEFAULT = "Desktop-sing"


def _lrclib_ua() -> str:
    try:
        from lyrics_overlay import APP_VERSION
        return "Desktop-sing/%s" % APP_VERSION
    except Exception:
        return _LRCLIB_UA_DEFAULT


# pycryptodome 只服务网易云 weapi 加密接口；import 它要 ~80ms。这里同样延迟：
# _HAS_CRYPTO=None 表示「还没探过」，第一次真要用网易云接口时才 import。
_HAS_CRYPTO = None


def _crypto_ready() -> bool:
    """pycryptodome 是否可用：先用 find_spec 廉价探测（不执行包体），真用上才 import AES"""
    global _HAS_CRYPTO
    if _HAS_CRYPTO is None:
        try:
            import importlib.util as _ilu
            _HAS_CRYPTO = _ilu.find_spec("Crypto") is not None
        except Exception:
            _HAS_CRYPTO = False
    return _HAS_CRYPTO

# ======================================================================
# 歌词获取：QQ音乐 / 网易云（含逐字 YRC）-> LRCLIB 兜底
# ======================================================================

# ---- 网络出口：直连优先，失败再退回系统代理 ----
# 背景：不少用户开着 Clash 之类的本地代理（注册表 ProxyEnable=1），urllib 会自动走它；
# 而这类代理常把歌词接口的 HTTPS 连接掐断（RemoteDisconnected / 握手超时），
# 结果一个字都出不来。歌词接口都是短小的公开 HTTPS，直连最稳；直连不通时再借代理救一次。
_DIRECT_OPENER = None
_PROXY_OPENER = None
_HAS_PROXY = None
_HAS_PROXY_TS = 0.0
# 出口记忆按「目标域名」分别保存，而不是全局一份：否则只要有一个请求（典型是
# 境外的 lrclib）走了代理成功，全局就切成「代理优先」，接下来国内的 QQ / 网易
# 歌词接口和封面（y.gtimg.cn 等）也会被先塞进代理；代理一旦慢过国内源 1.8s 的
# 预算就全源空手而归——用户看到的就是「一开代理：封面出不来、歌词还不同步」。
# 按域名各记各的，国内域名始终直连优先，互不污染。
_NET_MODE_BY_HOST = {}
_net_lock = threading.Lock()


def _host_of(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower()
    except Exception:
        return ""


def _net_mode_for(url: str) -> str:
    host = _host_of(url)
    with _net_lock:
        return _NET_MODE_BY_HOST.get(host, "direct")


def _remember_net_mode(url: str, mode: str):
    host = _host_of(url)
    with _net_lock:
        _NET_MODE_BY_HOST[host] = mode


def _opener(use_proxy: bool):
    global _DIRECT_OPENER, _PROXY_OPENER
    if use_proxy:
        if _PROXY_OPENER is None:
            _PROXY_OPENER = urllib.request.build_opener()
        return _PROXY_OPENER
    if _DIRECT_OPENER is None:
        _DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return _DIRECT_OPENER


def _system_proxy_set() -> bool:
    """本机是否配置了系统代理（环境变量 or 注册表）。

    不永久缓存：用户可能在程序运行过程中开 / 关 Clash，永久缓存会让「开着代理
    启动、中途又关掉」或反之的场景一直用错出口。这里按 30s 刷新一次，既能感知
    代理状态变化，又不会每个请求都去读一遍注册表。
    """
    global _HAS_PROXY, _HAS_PROXY_TS
    now = time.monotonic()
    if _HAS_PROXY is None or now - _HAS_PROXY_TS > 30.0:
        try:
            _HAS_PROXY = bool(urllib.request.getproxies())
        except Exception:
            _HAS_PROXY = False
        _HAS_PROXY_TS = now
    return _HAS_PROXY


def http_get(url: str, headers=None, timeout: float = 8.0) -> bytes:
    """取回响应字节。默认直连；直连失败且本机有系统代理时，自动退回代理再试一次。

    出口顺序按「目标域名」各自记忆（见 _NET_MODE_BY_HOST），不会被别的主机的
    成功 / 失败带偏。
    """
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, **(headers or {})})
    order = ("direct", "proxy") if _net_mode_for(url) == "direct" else ("proxy", "direct")
    first_err = None
    for mode in order:
        if mode == "proxy" and not _system_proxy_set():
            continue
        try:
            with _opener(mode == "proxy").open(req, timeout=timeout) as resp:
                data = resp.read()
            _remember_net_mode(url, mode)
            return data
        except Exception as e:
            if first_err is None:
                first_err = e
    raise first_err


def http_post(url: str, data: bytes, headers=None, timeout: float = 8.0) -> bytes:
    """POST 取回响应字节。与 http_get 同一套出口策略（直连优先，失败退系统代理）。

    之前 QQ/网易的加密 POST 是裸调 urlopen，永远吃系统代理——用户开着 Clash 时
    这三个口全被塞进代理，代理一慢（实测 9~10s/请求）就直接爆掉 1.8s 的国内源
    预算，全源空手而归且一行日志都没有。收编到这里统一走直连优先。
    """
    req = urllib.request.Request(url, data=data,
                                 headers={"User-Agent": BROWSER_UA, **(headers or {})})
    order = ("direct", "proxy") if _net_mode_for(url) == "direct" else ("proxy", "direct")
    first_err = None
    for mode in order:
        if mode == "proxy" and not _system_proxy_set():
            continue
        try:
            with _opener(mode == "proxy").open(req, timeout=timeout) as resp:
                body = resp.read()
            _remember_net_mode(url, mode)
            return body
        except Exception as e:
            if first_err is None:
                first_err = e
    raise first_err


COVER_CACHE_DIR = CACHE_DIR
_COVER_MAX_BYTES = 12 * 1024 * 1024
_COVER_MEMORY_MAX = 24
_COVER_MEMORY_CACHE = {}
_COVER_CACHE_LOCK = threading.Lock()
# 每 URL 一把下载锁。用弱值字典：下载完没有等待者时锁会被回收，
# 不再随着听过的歌无限累积（旧实现是一个普通 dict，只增不减）。
_COVER_DOWNLOAD_LOCKS = weakref.WeakValueDictionary()


def _cover_download_lock(url: str):
    """同一封面 URL 共用一把锁；调用方持有返回值期间锁不会被回收。"""
    with _COVER_CACHE_LOCK:
        lock = _COVER_DOWNLOAD_LOCKS.get(url)
        if lock is None:
            lock = threading.Lock()
            _COVER_DOWNLOAD_LOCKS[url] = lock
        return lock


def _cover_cache_path(url: str) -> str:
    digest = hashlib.sha256(url.encode("utf-8", "surrogatepass")).hexdigest()
    return os.path.join(COVER_CACHE_DIR, "cover-" + digest + ".bytes")


def _looks_like_image(data: bytes) -> bool:
    """字节是不是一张真正的图片（JPEG/PNG/WEBP/GIF/BMP）。

    开代理时，代理 / 网关很可能对图片域名返回一个 200 的 HTML 报错页或跳转页；
    若不校验，这种「假图片」会被当成封面写进磁盘缓存，之后每次命中缓存都还是
    坏的 —— 用户看到的就是「封面永远出不来」。这里按文件头魔数把关。
    """
    if not data or len(data) < 12:
        return False
    if data[:3] == b"\xff\xd8\xff":                     # JPEG
        return True
    if data[:8] == b"\x89PNG\r\n\x1a\n":               # PNG
        return True
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":  # WEBP
        return True
    if data[:6] in (b"GIF87a", b"GIF89a"):             # GIF
        return True
    if data[:2] == b"BM":                              # BMP
        return True
    return False


def _remember_cover(url: str, data: bytes):
    """把封面放进内存 LRU，命中时刷新顺序、超上限时淘汰最旧的一条。

    以前只有「现场下载」分支做了上限判断，磁盘命中分支是无条件 dict 写入：
    长时间运行 + 反复听老歌时，内存里的封面会超过 _COVER_MEMORY_MAX 且不再淘汰。
    """
    with _COVER_CACHE_LOCK:
        if url in _COVER_MEMORY_CACHE:
            _COVER_MEMORY_CACHE.pop(url, None)          # 命中即提到队尾
        elif len(_COVER_MEMORY_CACHE) >= _COVER_MEMORY_MAX:
            oldest = next(iter(_COVER_MEMORY_CACHE))
            _COVER_MEMORY_CACHE.pop(oldest, None)
        _COVER_MEMORY_CACHE[url] = data


def _cover_mirrors(url: str) -> list:
    """网易云图片域名的等价镜像。别的域名原样返回，不做任何猜测。

    p1~p4.music.126.net 是同一套图床的等价入口（实测同一张图四个 host
    都能取到）。单个 host 偶发 5xx / 超时时，换一个通常立刻就好。
    """
    host = ""
    try:
        from urllib.parse import urlsplit
        host = urlsplit(url).hostname or ""
    except Exception:
        return [url]
    if not host.endswith(".music.126.net"):
        return [url]
    out = [url]
    for prefix in ("p3", "p4", "p1", "p2"):
        alt_host = prefix + ".music.126.net"
        if alt_host == host:
            continue
        out.append(url.replace(host, alt_host, 1))
    return out


def _cover_download_with_mirrors(url: str, timeout: float):
    """取封面字节：主地址失败就换镜像重试，全失败才把最后一次异常抛出去。

    原来只请求一次，任何一次抖动（实测偶发 10s 超时 / 5xx）都会让这首歌
    **整首都看不到封面** —— 缓存里没写成功，下次进来还是同一个坏地址。
    换镜像重试后，成功的那份按**原始 URL** 落缓存，之后命中不再走网络。
    """
    last_exc = None
    for i, candidate in enumerate(_cover_mirrors(url)):
        # 镜像只是兜底，别把等待时间成倍放大：首个地址给足 timeout，
        # 后续镜像各给一半，最坏总耗时仍控制在 ~2 倍 timeout 内。
        wait = float(timeout) if i == 0 else max(1.5, float(timeout) * 0.5)
        try:
            data = http_get(candidate, timeout=wait)
        except Exception as exc:
            last_exc = exc
            continue
        if data and len(data) <= _COVER_MAX_BYTES and _looks_like_image(data):
            return data
        last_exc = ValueError("cover response is empty, too large or not an image")
    if last_exc is not None:
        raise last_exc
    return None


def fetch_cover_with_retry(url: str, still_needed=None, timeout: float = 5.0,
                           retries: int = 1, delay: float = 4.0):
    """取封面，失败就隔几秒再试一次；全失败返回 None（不抛给调用方）。

    以前一次失败就整首空白：换歌瞬间网络抖一下，这首歌从封面到结束都不会
    再发请求（_cover_needed 只在换歌/重取歌词时才重新判）。重试一次能把
    「偶发超时」和「真没图」区分开，又不至于对着死地址反复打。
    still_needed: 每轮重试前复查（换了歌就别再下旧封面）。
    """
    attempts = max(1, int(retries) + 1)
    for i in range(attempts):
        if i and still_needed is not None and not still_needed():
            return None
        if i:
            time.sleep(max(0.2, float(delay)))
        try:
            pix = fetch_cover_image(url, timeout=timeout)
        except Exception:
            pix = None
        if pix is not None:
            return pix
    return None


def fetch_cover_image(url: str, timeout: float = 5.0):
    """按 URL 读取封面字节；内存/磁盘命中时不重复发起网络请求。"""
    if not url:
        return None
    with _COVER_CACHE_LOCK:
        data = _COVER_MEMORY_CACHE.get(url)
    if data is not None and _looks_like_image(data):
        _remember_cover(url, data)          # 命中刷新 LRU 顺序
        return data

    cp = _cover_cache_path(url)
    try:
        if os.path.getsize(cp) <= _COVER_MAX_BYTES:
            with open(cp, "rb") as f:
                data = f.read()
            if data and _looks_like_image(data):
                _remember_cover(url, data)
                return data
            if data:                       # 命中坏缓存（旧版被代理返回的错误页）：删掉重下
                try:
                    os.remove(cp)
                except OSError:
                    pass
    except OSError:
        pass

    download_lock = _cover_download_lock(url)
    with download_lock:
        with _COVER_CACHE_LOCK:
            data = _COVER_MEMORY_CACHE.get(url)
        if data is not None and _looks_like_image(data):
            _remember_cover(url, data)
            return data
        try:
            if os.path.getsize(cp) <= _COVER_MAX_BYTES:
                with open(cp, "rb") as f:
                    data = f.read()
                if data and _looks_like_image(data):
                    _remember_cover(url, data)
                    return data
                if data:
                    try:
                        os.remove(cp)
                    except OSError:
                        pass
        except OSError:
            pass

        data = _cover_download_with_mirrors(url, timeout)
        if not data or len(data) > _COVER_MAX_BYTES or not _looks_like_image(data):
            raise ValueError("cover response is empty, too large or not an image")
        os.makedirs(COVER_CACHE_DIR, exist_ok=True)
        tmp = cp + (".tmp-%d-%d" % (os.getpid(), threading.get_ident()))
        try:
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, cp)
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
        _remember_cover(url, data)
    return data


# ======================================================================
# 版本号工具（构建/发布脚本共用；应用运行时不联网检查更新）
# ======================================================================

def parse_version(v: str):
    """把 'v1.2.3' / '1.2' / '1.2.3.4' 规整成可比较的整数元组。

    ⚠️ 段数不固定时**必须补零对齐，不能截断到 3 段**（2026-10-03 修）：
    截断会让 '2.0.0.1' 变成 (2,0,0)，与 '2.0.0' **完全相等** → 差一个修订号
    的新版被判成「已是最新」，用户**收不到更新提示**。商店版本号正是四段
    （1.0.0.0 / 2.0.1.0），这条路径真实会走到。
    统一补到 4 段：短的补 0，长的截到 4 段。
    """
    v = (v or "").strip().lstrip("vV")
    parts = []
    for p in re.split(r"[.\-_]", v):
        m = re.match(r"\d+", p)
        parts.append(int(m.group()) if m else 0)
    while len(parts) < 4:                     # 补零而非截断（见上）
        parts.append(0)
    return tuple(parts[:4])


def compare_version(a: str, b: str) -> int:
    """a<b → -1；a==b → 0；a>b → 1"""
    pa, pb = parse_version(a), parse_version(b)
    return (pa > pb) - (pa < pb)


def clean_query_text(s: str) -> str:
    s = re.sub(r"[\(\)（）\[\]【】].*?[\)\)）\]\]】]", "", s or "")
    s = re.sub(r"\b(feat|ft|live|mv|伴奏|instrumental)\b.*$", "", s, flags=re.I)
    return s.strip()


def norm_text(s: str) -> str:
    return re.sub(r"[\W_]+", "", (s or "").lower())


# ---------------- 版本标记（Live / 现场版 / 伴奏 / DJ …）----------------
# 同一首歌的「录音室版 / Live 版 / 伴奏版 / DJ 版」歌词**行序和时间轴完全不同**，
# 拿错版本不只是错位，还会**提前结束**：实测（2026-11-26）正在播《最后一页 (Live)》，
# 程序匹配到的是酷狗《最后一页 - 姚晓棠》（223s 录音室版），它的歌词 210.4s 就到头了，
# 而歌还在放 —— 画面停在最后一句不动，面板里只剩三行，看起来就是「歌词不全」。
# 根因有两层：① clean_query_text 把歌名里的 "(Live)" 抹掉了，版本信息直接丢失；
#            ② 候选排序只比「歌名完全相等」，录音室版因此排在 Live 版前面，
#               再叠加它带 KRC 逐字（score_lyrics +30）就稳稳赢过正确版本。
_VERSION_RULES = (
    # 「Live版」这种中文紧跟英文的写法 \b 不成立（live 与 版 之间没有词边界），
    # 所以用 (?<![a-z]) / (?![a-z]) 代替 \b：既能匹配「Live版」，又不会误伤 lively。
    ("live", r"(?<![a-z])live(?![a-z])|现场版?|直播版?|不插电|纯享版|演唱会|实况"),
    ("inst", r"伴奏|instrumental|消音版?|纯音乐|钢琴(?:版|曲|cover|ver)"
             r"|piano\s*(?:ver|version|cover|inst)|八音盒|music\s*box"
             r"|吉他版?|古筝版?|尤克里里版?"),
    ("mix", r"dj(?![a-z])|rmx(?![a-z])|remix|混音版|mix版|加速版|变速版"),
    ("remaster", r"remaster|重制版?|hi-?res|高解析"),
    # 换人重唱的版本：歌词文字一样、分段与节奏多半被重新演绎，时间轴对不上，
    # 和翻唱同等对待（排在录音室版之后）。
    ("cover", r"(?<![a-z])cover(?![a-z])|翻唱|女声版?|男声版?|童声版?|合唱版?"),
    ("karaoke", r"karaoke|卡拉\s*ok|卡拉OK|K歌版?"),
)


def version_tags(text: str) -> set:
    """取歌名里的版本标记集合（如 {"live"}）。取不到就是空集。"""
    t = (text or "").lower()
    return {tag for tag, pat in _VERSION_RULES if re.search(pat, t)}


def _version_group(target_tags, cand_name) -> int:
    """候选按版本标记分组（数字越小越优先）。

    目标带版本标记时：同类（Live 对 Live）= 0，一个标记都没有 = 1（多半是录音室版），
    明确另一种标记（伴奏 / DJ / 翻唱）= 2。
    目标没带标记时不做区分（= 0），老行为不变。
    """
    ct = version_tags(cand_name)
    if not target_tags:
        # 目标没有版本标记时，明确是伴奏/翻唱/K歌的候选必须排到最后；
        # Live/重制版次之，纯录音室版最优先。英文歌的 KRC 候选经常把
        # Live/Karaoke 版顶到前面，时间轴天然对不上。
        if ct & {"inst", "karaoke", "cover"}:
            return 2
        return 1 if ct else 0
    if not ct:
        return 1
    return 0 if (target_tags & ct) else 2


def version_fit(target_tags, target_dur, cand_name, cand_dur) -> int:
    """候选与目标在「版本 / 时长」上的一致度（正=像同一版本，负=多半是另一个版本）。

    目标有版本标记（Live/伴奏/DJ…）而候选是另一种标记 → 明确不是同一版；
    候选一个标记都没有 → 多半是录音室版（同名不同版本里最常见的那种）；
    候选时长与实际播放时长差太远 → 多半是另一个录音/剪辑版。
    两者都判不出来（候选没写标记、时长未知）时给 0，不奖不罚。

    ⚠️ 时长只作**辅助**：播放器上报的时长偶尔是脏值（QQ 音乐有过 end_time=34.5s
    的坑），也偶尔比平台标注的版本短一截（现场版常比录音室版长），所以时长差
    再大也不能盖过版本标记的判断——否则会出现「版本是对的、却被时长差拖下去」。
    """
    s = 0
    ct = version_tags(cand_name)
    if target_tags:
        if ct and not (target_tags & ct):
            s -= 60                      # 明确是另一种版本（伴奏 / DJ / 翻唱…）
        elif target_tags <= ct:
            s += 12                      # 版本标记完全对上
        elif not ct:
            s -= 25                      # 目标标了 Live，候选毫无标记：多半是录音室版
    elif ct:
        # 目标无版本标记时优先纯录音室版；K 歌/伴奏/翻唱直接重罚，
        # Live/重制版降权。英文歌实测常因 KRC 逐字把 K 歌版顶上来。
        s -= 60 if (ct & {"inst", "karaoke", "cover"}) else 15
    if (20.0 <= float(target_dur or 0) <= 14400.0
            and 20.0 <= float(cand_dur or 0) <= 14400.0):
        diff = abs(float(cand_dur) - float(target_dur))
        tol_tight = max(3.0, float(target_dur) * 0.02)
        tol_loose = max(20.0, float(target_dur) * 0.12)
        if diff <= tol_tight:
            s += 8                       # 时长几乎一致
        elif diff > tol_loose:
            s -= 25                      # 差太远：多半是另一个录音 / 剪辑版
        else:
            s -= 8                       # 差得有点多：可疑但不敢一棍子打死
    return s


def lyric_cache_key(title: str, artist: str) -> str:
    """歌词缓存键：**带版本标记**，避免 Live 版 / 录音室版共用一份缓存。

    没有版本标记的歌沿用旧键（"歌名|歌手"），已有缓存不作废；
    有版本标记的歌用 "歌名|版本|歌手"，不同版本各存各的。
    """
    base = clean_query_text(title or "")
    art = clean_query_text(artist or "")
    tags = version_tags(title or "")
    if tags:
        return ("%s|%s|%s" % (base, "+".join(sorted(tags)), art)).lower().strip()
    return ("%s|%s" % (base, art)).lower().strip()


# 制作名单行：角色 + 冒号（「作词：李荣浩」「小提琴：须磨和声」「编曲 Arrangement：xxx」）。
# 必须带冒号（或整行只有角色名），这样「鼓起勇气」这类正常歌词不会被当成「鼓」的名单。
_CREDIT_ROLE = (r"作?词|作曲|词曲|编曲|和声|合声|合唱|混音|缩混|录音|母带|制作人?|监制|出品人?|出品|版权|发行|推广|"
                r"策划|文案|原唱|翻唱|吉他|贝斯|鼓|键盘|钢琴|小提琴|大提琴|中提琴|弦乐|笛子?|箫|古筝|"
                r"二胡|琵琶|打击乐|配唱|和音|伴唱|人声|后期|统筹|企划|录音师|演唱|视觉|封面|设计|导演|"
                r"曲|OP|SP|Lyricist|Composer|Arranger|Producer|Mixing|Mastering|Guitar|Bass|Drums|"
                r"Piano|Strings|Violin|Cello|Produced|Written|Mixed|Mastered|Recorded|"
                r"戏腔|童声|美声|人声编辑|缩混师|"
                # 致谢 / 出品 / 宣发一类（「特别支持：中村光雄」）
                r"特别支持|特别鸣谢|特别感谢|鸣谢|致谢|感谢|特别出演|特别嘉宾|联合出品|出品公司|发行公司|"
                r"音乐总监|总策划|执行制作|制作助理|音乐制作|后期制作|录音室|录音棚|混音室|母带室|"
                r"制作统筹|企划统筹|企划营销|宣发|宣传|经纪|艺人|造型|摄影|化妆|发型|指挥|乐团|合唱团|演奏|"
                r"独奏|配乐|音效|平面|插画|总监|统筹|词曲鸣谢|录音出品|弦乐编写|项目统筹|戏腔指导|营销推广|发行文案")

_CREDIT_SUFFIX = r"(?:工程师|工程|师|助理|人|编写|编辑|制作|设计|文案|总监|指导|老师|后期|混音|缩混|录音|监制|棚|室|统筹|企划|营销|出品|公司|团队|鸣谢|指导老师)"

# v2.0.7：三处放宽（真实歌曲回归抓出的三类漏删，见 _monfull/track_0134）：
#  · 后缀可重复：「配唱制作人」= 配唱+制作+人（旧正则只允许一个后缀）
#  · 英文角色名可**紧贴**中文角色词：「人声编辑Vocal Editing:」「童声child's voice:」
#    （旧正则要求空格分隔，「人声编辑Vocal」无空格 → 整行漏删）
#  · 角色词补充：缩混 / 戏腔 / 童声 / Produced by / 词曲鸣谢 等（缓存实测高频漏网词）
#
# ⚠️ 2026-12-16 真机：原正则
#   `^\s*(?:ROLE)(?:SUFFIX)*(?:\s*[A-Za-z.&'\-() /|]+)*\s*[:：]`
# 第三段是**嵌套量词**（空格既归 \s* 又归字符类，每个空格都能拆给任意一段），
# 对「以英文角色词开头、有一串空格、却没有冒号」的名单行发生灾难回溯：
# 网易云《富士山下》返回的「Recorded at aroom studio & seewisehk,」单次
# `search` 实测 44.7 秒、「Strings Arranged & Conducted by 陈珀」5.6 秒——
# worker 霸占 GIL，主线程拿不到 GIL，整个程序假死 47~50 秒（10:01 那次更久），
# 日志里只剩「主线程停顿 47.7s」+ 一次「全部源均无结果」。
# 现在改为手写线性判定（角色前缀 + 后缀可达位置 DP + 尾部字符类），
# 语义与原正则一致、回溯为零。
_CREDIT_ROLE_ALTS = tuple(a for a in _CREDIT_ROLE.split("|") if a)
_CREDIT_SUFFIX_ALTS = tuple(s for s in _CREDIT_SUFFIX[3:-1].split("|") if s)
_CREDIT_ROLE_RES = tuple(
    re.compile(r"^\s*(?:%s)" % a, re.I) for a in _CREDIT_ROLE_ALTS)
_CREDIT_SUFFIX_LOW = tuple(s.lower() for s in _CREDIT_SUFFIX_ALTS)
_CREDIT_TAIL_ASCII = re.compile(r"^[A-Za-z.&'\-() /|\s]*[:：]")


def _credit_line_like(t: str) -> bool:
    """制作名单行（角色[+后缀...][+英文/空白] +冒号，或整行只有角色）。

    线性扫描，**不要改回重复量词正则**（见上方 2026-12-16 事故注释）。
    """
    if not t:
        return False
    starts = []
    for rx in _CREDIT_ROLE_RES:
        m = rx.match(t)
        if m:
            starts.append(m.end())
    if not starts:
        return False
    low = t.lower()
    seen = set()
    stack = list(starts)
    while stack:
        i = stack.pop()
        if i in seen:
            continue
        seen.add(i)
        rest = t[i:]
        # 原第一支：后面只接「英文/空格/符号」再接冒号
        if _CREDIT_TAIL_ASCII.match(rest):
            return True
        # 原第二支：后面只有空白（整行就是角色名）
        if not rest.strip():
            return True
        n = len(t)
        for suf, sl in zip(_CREDIT_SUFFIX_ALTS, _CREDIT_SUFFIX_LOW):
            if low.startswith(sl, i) and i + len(suf) <= n:
                stack.append(i + len(suf))
    return False


class _CreditLineMatcher:
    """兼容旧调用 `_CREDIT_PAT.search(t)`；线性判定，无正则回溯。"""

    @staticmethod
    def search(t):
        return True if _credit_line_like(t) else None


_CREDIT_PAT = _CreditLineMatcher()

# 宽松版（无冒号也认），只在歌曲开头十几秒内使用：
# "lyric / compos / written" 这些英文词本身可能出现在正常歌词里，不能全局启用。
_CREDIT_LOOSE = re.compile(
    r"^\s*(词|曲|作词|作曲|编曲|和声|合声|合唱|混音|录音|母带|制作|监制|OP|SP|"
    r"吉他|贝斯|鼓|键盘|出品|版权|发行|推广|策划|文案|原唱|翻唱)"
    r"|lyric|compos|written|arrang|copyright", re.I)

# 信息行：标题行「歌手 - 歌名」、版权/免责声明、歌词来源水印、制作名单。
# 借鉴 Lyricify-Lyrics-Helper 的「识别并处理信息行（标题行）」。
#
# ⚠️ 标题行识别必须**两侧都像人名/歌名**，不能只看「中间有个连字符」（2026-10-03 修）：
# 原规则 `^.{0,24}\s-\s.{0,32}$` 会把「我想 - 你想」「爱 - 恨」「聚散 - 离合」这类
# **正常歌词**整行删掉——用户会看到歌词凭空少一句。实测确认误伤。
#
# 判据（全部满足才删，宁可漏删不可误删）：
#   1. 整行形如「A - B」，两侧非空、不含句末标点；
#   2. 至少一侧 ≥3 字（专有名词通常 3 字以上；「我想 - 你想」两侧各 2 字 → 放过）；
#   3. 长度差 ≤12 且较短侧不短于较长侧的 1/3（排除「我 - 远远的太阳」这类不对称歌词）。
# 另：整行**含句末标点一律放过**——「我想 - 你想，」是歌词，「周杰伦 - 起风了」不是。
_SIDE = r"[^\s，。！？、,.!?；;：:](?:[^\s，。！？、,.!?；;：:]+[ ]?){0,22}[^\s，。！？、,.!?；;：:]"
# ⚠️ 上面这个 _SIDE 正则**已废弃、不再使用**（保留仅作历史注释）：
# 嵌套量词 `(?:S+[ ]?){0,22}` 的每段 S+ 都可任意伸缩，对超长无标点行
# （异常源返回的 HTML/base64/URL 片段）会发生正则灾难回溯——单次 match
# 永不返回，worker 线程霸占 GIL，主线程被饿死，整个 UI 冻结点不动
# （2026-11-11 py-spy 实锤：worker 卡在 match 上 3 次采样纹丝不动，
#  心跳日志停 9 分钟，用户「什么都点不动」）。标题行判断已改为
# is_info_line 里的手写线性解析（split + 逐侧检查），零回溯。

_INFO_PAT = re.compile(r"未经.{0,8}(许可|允许)|不得翻唱|不得用于|翻录|著作权|版权|本歌词由|歌词制作|"
                       r"酷狗音乐|QQ音乐|网易云音乐|纯音乐请欣赏")

# 标题行分隔：「A - B」两侧的连字符必须被空白包住（避免误伤「G弦上的咏叹调」这类）
_TITLE_DASH = re.compile(r"\s+-\s+")
# 侧内不允许出现的字符：句读/分隔标点、连续空白、以及「非空格的空白」
# （Tab/换行等）。原正则 _SIDE 只允许词间**单个空格**，若这里只查 `\s\s`，
# 「周杰\t伦 - 起风了」这类行会被误判成标题行删掉（2026-11-11 回归核对发现）。
_SIDE_BAD = re.compile(r"\s\s|[^\S ]|[，。！？、,.!?；;：:]")


# 标题行「歌名(别名)-歌手」的尾巴判定：连字符两侧**没有空格**，_TITLE_DASH 抓不到。
_TITLE_TAIL_SEP = ("-", "–", "—", "－")
# 名字样的尾巴里不该出现的东西：空白、句读、各类括号
# 名字里允许**单个**空格（英文歌名「Easy Come Easy Go」），但连续空白/制表符/括号
# /标点仍然不算名字。原来用 \s 一刀切，把带空格的英文歌名整类漏掉了（2026-11-14）。
_TITLE_NAME_BAD = re.compile(r'\s\s|[^\S ]|[，。！？、,.!?；;：:()（）\[\]【】<>/|~·]')
_TITLE_BRACKET = re.compile(r"[()（）\[\]【】]")
# 光秃秃的角色标记：「男：」「女声：」「合唱：」这种只有标签没有内容的行不是歌词。
# 真机歌词里常见（对唱版 QRC 会把它单独切成一行），删掉不影响任何有内容的行——
# 「女声：Sugar」这种后面有词的照样保留。
_ROLE_ONLY = re.compile(r"^(男声|女声|男|女|合唱|合声|童声|旁白|RAP|Rap)\s*[:：]\s*$")

# 对唱角色行：源里有的写成「女：」，有的只写「女」，同一屏上两种并存看着像漏字
# （2026-12-02 用户报《惊鸿一面》）。这里统一成「女：」，并且**不当作信息行丢掉**——
# 角色标记是这首歌的结构，不是免责声明/制作名单。
_ROLE_WORDS = ("男声", "女声", "合唱", "合声", "童声", "旁白", "RAP", "Rap",
               "男女", "男", "女", "合")


def role_line_text(text: str) -> str:
    """若是「女」「男」「合」「合唱」这类角色行，返回规范化的「女：」；否则返回 ""。"""
    t = (text or "").strip()
    if not t or len(t) > 5:
        return ""
    core = t.rstrip(":：").strip()
    if core and core in _ROLE_WORDS:
        return core + "："
    return ""


def _title_line_like(t: str, singer: str = "") -> bool:
    """是否为「歌名(别名)-歌手」形式的标题行。

    与 `_TITLE_DASH` 的「A - B」（连字符两侧带空格）区分：这类行两侧**没有空格**，
    原规则一条都抓不到。实测（2026-11-14）「我听人说思念像风一样(你看起风了)-顾叮当」
    占用了 0.00 那一行，播到开头两秒会把标题当歌词亮出来；更糟的是它让「首行时间」
    恒为 0，后面「首行太晚 = 错版本」的启发式也跟着失效。

    宁可漏删不可误删：除了形状，必须再来一条「确实是标题」的硬证据——
      E1. 一侧与歌手名对得上（两侧都看：既可能是「歌名 - 歌手」，也可能反过来；
          调用方能给出歌手时才有）；
      E2. 头部带括号（「歌名(别名)」这种写法，正常歌词几乎不会出现）。
    只按「中间有个连字符」判会删掉「聚散-离合」这类正常歌词（同 _INFO_PAT 注释的教训）。

    ⚠️ 句读检查**不能包含「、」和「：」**（2026-11-14 真机复测发现）：歌手名里
    「蔡健雅、MC HotDog 热狗 - Easy Come Easy Go」这种写法太常见，一旦把「、」
    算成「这是歌词」，整类标题行又漏回去了。去掉这两个字符不影响误删率——
    真正拦误删的是上面的 E1/E2 证据，不是标点。
    """
    n = len(t)
    if n < 4 or n > 60:
        return False
    if re.search(r"[，。！？,.!?；;]", t):
        return False                     # 带句末标点的是歌词，不是标题
    # 线性倒扫找最后一个连字符。**不能写正则**——老版本用嵌套量词做同类判断，
    # 对超长无标点行灾难回溯，主线程被 GIL 饿死（2026-11-11 事故）。
    cut = -1
    for i in range(n - 1, 2, -1):
        if t[i] in _TITLE_TAIL_SEP:
            cut = i
            break
    if cut < 2:
        return False                     # 连字符太靠左：多半是歌词里的破折号
    head, tail = t[:cut].strip(), t[cut + 1:].strip()
    if not head or not (2 <= len(tail) <= 24):   # 英文歌名可以长些（Easy Come Easy Go）
        return False
    # 「周杰伦 (Jay Chou)」这种歌手名后带英文别名的标题行：括号别名校验会
    # 把整行放走，导致 0.00 秒的标题当歌词唱出来。只拿括号前的主体对歌手。
    tail_name = re.split(r"[（(]", tail, maxsplit=1)[0].strip()
    if not tail_name or _TITLE_NAME_BAD.search(tail_name):
        return False                     # 尾巴主体不像名字（带空格/标点）
    ns = norm_text(singer)
    nt = norm_text(tail_name)
    if ns and nt and (nt == ns or nt in ns or ns in nt):
        return True                      # E1a：尾巴就是歌手名（歌名 - 歌手）
    nh = norm_text(head)
    if ns and nh and (nh == ns or ns in nh):
        return True                      # E1b：头就是歌手名（歌手 - 歌名，可带「、」多人）
    return bool(_TITLE_BRACKET.search(head))      # E2：头部带别名括号


def is_info_line(text: str, singer: str = "") -> bool:
    """是否为信息行（不是真正要唱的歌词）

    标题行「A - B」判断用手写线性解析，**绝不能改回嵌套量词正则**——
    灾难回溯会冻死整个程序（详见 _SIDE 注释处的 2026-11-11 事故）。
    手写版判定语义与原正则一致（整行形如 A - B、两侧非空不含句末标点、
    至少一侧 ≥3 字、长度差 ≤12 且短侧 ≥ 长侧 1/3），差异只在：
    行内出现**多个** " - " 时（如「A - B - C」），原正则可把「B - C」
    整体当右侧，手写版按"宁漏删不误删"原则直接放过，不当作标题行。
    """
    t = (text or "").strip()
    if not t:
        return False
    if _CREDIT_PAT.search(t) or _INFO_PAT.search(t):
        return True
    if _title_line_like(t, singer):
        return True
    if _ROLE_ONLY.match(t):
        return True
    # 含句末标点就放过——「我想 - 你想，」是歌词，「周杰伦 - 起风了」不是标题行
    if re.search(r"[，。！？、,.!?；;：:]", t):
        return False
    parts = _TITLE_DASH.split(t)
    if len(parts) != 2:
        return False
    left, right = parts[0].strip(), parts[1].strip()
    if not left or not right:
        return False
    # 原 _SIDE 要求侧内无连续空白、无分隔标点（词间单个空格是允许的）
    if _SIDE_BAD.search(left) or _SIDE_BAD.search(right):
        return False
    a, b = len(left), len(right)
    if max(a, b) < 3:                     # 两侧都 2 字 → 多半是对仗歌词
        return False
    if abs(a - b) > 12 or min(a, b) < max(a, b) / 3.0:
        return False
    return True



def fetch_qq_search(query: str, timeout: float = 8.0):
    """在QQ音乐搜索，返回 [{mid, albummid, name, singer}, ...]"""
    payload = json.dumps({
        "req": {
            "method": "DoSearchForQQMusicDesktop",
            "module": "music.search.SearchCgiService",
            "param": {"search_type": 0, "query": query, "page_num": 1, "num_per_page": 10},
        }
    }).encode("utf-8")
    data = json.loads(http_post(
        "https://u.y.qq.com/cgi-bin/musicu.fcg", payload,
        headers={"Referer": "https://y.qq.com/",
                 "Content-Type": "application/json"},
        timeout=timeout).decode("utf-8", "ignore"))
    items = (((data.get("req") or {}).get("data") or {}).get("body") or {}).get("song") or {}
    results = []
    for it in items.get("list") or []:
        album = it.get("album") or {}
        sg = it.get("singer") or []
        results.append({
            "mid": it.get("mid") or "",
            "albummid": album.get("mid") or "",
            "name": it.get("name") or "",
            "singer": (sg[0].get("name") if sg and isinstance(sg, list) else "") or "",
            # QQ 搜索结果带 interval（秒）——版本匹配要用它区分同名不同版本
            "duration": float(it.get("interval") or 0),
        })
    return results


def _b64_text(v):
    try:
        return base64.b64decode(v).decode("utf-8", "ignore") if v else ""
    except Exception:
        return ""


def fetch_qq_lyric(songmid: str, timeout: float = 8.0):
    """通过 songmid 拿 (原文 LRC, 翻译 LRC)（无登录态，绝大多数歌曲可取）"""
    url = ("https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg?"
           "pcachetime=%d&songmid=%s&g_tk=5381&loginUin=0&hostUin=0&format=json"
           "&inCharset=utf8&outCharset=utf-8&notice=0&platform=yqq.json&needNewCode=0"
           % (int(time.time() * 1000), urllib.parse.quote(songmid)))
    text = http_get(url, headers={"Referer": "https://y.qq.com/"},
                    timeout=timeout).decode("utf-8", "ignore")
    m = re.match(r"^\w+\((.*)\)\s*$", text, re.S)
    if m:
        text = m.group(1)
    data = json.loads(text)
    if data.get("retcode") not in (0, None) or not data.get("lyric"):
        return None, ""
    return _b64_text(data.get("lyric")), _b64_text(data.get("trans"))


# ---------------- 网易云 ----------------

_WEAPI_PUB_E = "010001"
_WEAPI_PUB_N = ("00e0b509f6259df8642dbc35662901477df22677ec152b5ff68ace615bb7b725152b3ab17a876a"
                "ea8a5aa76d2e417629ec4ee341f56135fccf695280104e0312ecbda92557c93870114af6c9d05"
                "c4f7f0c3685b7a46bee255932575cce10b424d813cfe4875d3e82047b97ddef52741d546b8e28"
                "9dc6935b3ece0462db0a22b8e7")
_WEAPI_IV = b"0102030405060708"
_WEAPI_PRESET_KEY = "0CoJUm6Qyw8W8jud"


def _weapi_post(path: str, payload: dict, timeout: float = 8.0):
    """网易云 weapi 加密 POST（AES-CBC x2 + RSA 无填充），返回 JSON"""
    from Crypto.Cipher import AES      # 延迟导入：只有真走网易云加密接口才付这 ~80ms

    def aes(text: str, key: str) -> str:
        pad = 16 - len(text) % 16
        data = (text + chr(pad) * pad).encode("utf-8")
        cipher = AES.new(key.encode("ascii"), AES.MODE_CBC, _WEAPI_IV)
        return base64.b64encode(cipher.encrypt(data)).decode("ascii")

    rnd = "".join(random.choice(string.ascii_letters + string.digits) for _ in range(16))
    params = aes(aes(json.dumps(payload, separators=(",", ":")), _WEAPI_PRESET_KEY), rnd)
    m = int.from_bytes(rnd[::-1].encode("ascii"), "big")
    enc_sec_key = ("%x" % pow(m, int(_WEAPI_PUB_E, 16), int(_WEAPI_PUB_N, 16))).zfill(256)
    body = urllib.parse.urlencode({"params": params, "encSecKey": enc_sec_key}).encode("ascii")
    return json.loads(http_post(
        "https://music.163.com" + path, body,
        headers={"Referer": "https://music.163.com/",
                 "Content-Type": "application/x-www-form-urlencoded",
                 "Cookie": "os=pc; appver=2.9.7"},
        timeout=timeout).decode("utf-8", "ignore"))


def netease_pic_id_to_url(pic_id) -> str:
    """网易云图片 id -> CDN URL（经典加密 id 算法，无需鉴权）"""
    if not pic_id:
        return ""
    try:
        magic = bytearray(b"3go8&$8*3*3h0k(2)2")
        sid = bytearray(str(pic_id).encode("ascii"))
        for i in range(len(sid)):
            sid[i] ^= magic[i % len(magic)]
        enc = base64.b64encode(hashlib.md5(bytes(sid)).digest())
        enc = enc.replace(b"/", b"_").replace(b"+", b"-").decode("ascii")
        return "https://p3.music.126.net/%s/%s.jpg?param=500y500" % (enc, pic_id)
    except Exception:
        return ""


def fetch_netease_search(query: str, timeout: float = 8.0):
    """网易云搜索，返回 [{id, name, singer, pic_url}, ...]"""
    songs = []
    if _crypto_ready():
        try:
            data = _weapi_post("/weapi/search/get",
                               {"s": query, "type": 1, "offset": 0, "limit": 20,
                                "csrf_token": ""}, timeout=timeout)
            songs = (data.get("result") or {}).get("songs") or []
        except Exception:
            log("netease weapi search failed, fallback:\n" + traceback.format_exc())
    if not songs:
        songs = fetch_netease_search_plain(query, timeout=timeout)
    results = []
    for it in songs:
        artists = it.get("artists") or []
        album = it.get("album") or {}
        pic = album.get("picUrl") or netease_pic_id_to_url(album.get("picId") or album.get("pic_str"))
        if pic:
            pic = pic.replace("http://", "https://")
            if "?" not in pic:
                pic += "?param=500y500"
        results.append({
            "id": str(it.get("id") or ""),
            "name": it.get("name") or "",
            "singer": (artists[0].get("name") if artists else "") or "",
            "pic_url": pic,
            # 搜索结果自带时长（毫秒）——版本匹配要用它区分同名不同版本
            "duration": float(it.get("duration") or 0) / 1000.0,
        })
    return results


def fetch_netease_search_plain(query: str, timeout: float = 8.0):
    """老版网易云搜索接口（未加密；未登录时排序差，仅作降级）"""
    body = urllib.parse.urlencode(
        {"s": query, "type": 1, "offset": 0, "limit": 20, "total": "true"}).encode("utf-8")
    data = json.loads(http_post(
        "https://music.163.com/api/search/get/web", body,
        headers={"Referer": "https://music.163.com/",
                 "Content-Type": "application/x-www-form-urlencoded",
                 "Cookie": "os=pc; appver=2.9.7"},
        timeout=timeout).decode("utf-8", "ignore"))
    return (data.get("result") or {}).get("songs") or []


def fetch_netease_lyric(song_id: str, timeout: float = 8.0):
    """网易云歌词老接口，返回 (原文 LRC, 翻译 LRC)"""
    url = "https://music.163.com/api/song/lyric?id=%s&lv=1&kv=1&tv=-1" % urllib.parse.quote(song_id)
    data = json.loads(http_get(url, headers={"Referer": "https://music.163.com/"},
                               timeout=timeout).decode("utf-8", "ignore"))
    return (((data.get("lrc") or {}).get("lyric")) or None,
            ((data.get("tlyric") or {}).get("lyric")) or "")


def fetch_netease_lyric_full(song_id: str, timeout: float = 8.0):
    """网易云歌词：优先逐字 YRC，返回 (lines, words, trans, roma)

    roma（2026-11-14 新增）：罗马音歌词（romalrc，LRC 格式），日文/韩文歌
    跟唱用。请求参数 yrv/yrv 早就在报了，响应却一直没读——补上。
    """
    if _crypto_ready():
        try:
            data = _weapi_post("/weapi/song/lyric/v1",
                               {"id": song_id, "cv": 4797911, "lv": 0, "kv": 0, "tv": 0,
                                "rv": 0, "yv": 0, "ytv": 0, "yrv": 0, "csrf_token": ""},
                               timeout=timeout)
            tlyric = (data.get("tlyric") or {}).get("lyric") or ""
            trans = parse_trans(tlyric) if tlyric else []
            # 罗马音：优先逐字 yromalrc 的行级投影，退回 romalrc（行级 LRC）
            roma_txt = ((data.get("yromalrc") or {}).get("lyric")
                        or (data.get("romalrc") or {}).get("lyric") or "")
            roma = parse_trans(roma_txt) if roma_txt else []
            yrc = (data.get("yrc") or {}).get("lyric") or ""
            if yrc:
                lines, words = parse_yrc(yrc)
                if lines:
                    return lines, words, trans, roma
            lrc = (data.get("lrc") or {}).get("lyric") or ""
            if lrc:
                pl, pw = parse_lrc(lrc)
                return pl, pw, trans, roma
        except Exception:
            log("netease lyric/v1 failed:\n" + traceback.format_exc())
    try:
        lrc, tlyric = fetch_netease_lyric(song_id, timeout=timeout)
        if lrc:
            pl, pw = parse_lrc(lrc)
            return pl, pw, (parse_trans(tlyric) if tlyric else []), []
    except Exception:
        pass
    return [], {}, [], []


# LRCLIB 请求头标识（社区礼仪：报上真实的应用名与版本）。
# 版本号跟随 APP_VERSION 动态生成，见 APP_VERSION 定义处的 _lrclib_ua()。


_LRCLIB_HOST = "lrclib.net"
_lrclib_ip_lock = threading.Lock()
_lrclib_good_ip = None      # 上次成功的 Cloudflare IP（进程内记忆，热路径直接用它）
_lrclib_tb_t = 0.0          # 上次打完整 traceback 的时刻（日志节流用）


def _lrclib_get_via_ips(url: str, timeout: float = 6.0) -> bytes:
    """lrclib 专用 GET：解析域名的全部 IP，逐个直连完整请求，命中即返回。

    背景（2026-11-11 实测）：lrclib.net 在 Cloudflare 后面，DNS 返回 2 个 IP，
    且好坏随时间互换——存在「TCP/TLS 握手都成功、但响应数据被黑洞」的坏路径。
    urllib 只在 TCP 连接层换 IP（create_connection 按序尝试），握手一旦成功，
    数据超时它就无能为力，表现为同一首歌反复 read timeout。这里逐 IP 发
    完整请求并读回响应，主动避开坏路径。
    串行锁保证并发切歌时不会嵌套替换 socket.getaddrinfo（否则 patch 会泄漏，
    全局解析被永久定向到某个 IP 上）。
    """
    global _lrclib_good_ip
    p = urllib.parse.urlparse(url)
    host = p.hostname or _LRCLIB_HOST
    ips = []
    try:
        for _af, _t, _pr, _c, sa in socket.getaddrinfo(host, 443, socket.AF_INET):
            if sa[0] not in ips:
                ips.append(sa[0])
    except Exception:
        pass
    if not ips:
        ips = [host]                      # 解析失败：交给系统默认路径
    # 好 IP 记忆：上次成功的 IP 排到首位（即使已不在本次 DNS 结果里也先试），
    # 热路径省掉「先踩坏 IP 等 6s 超时」的冤枉时间。
    if _lrclib_good_ip:
        if _lrclib_good_ip in ips:
            ips.remove(_lrclib_good_ip)
        ips.insert(0, _lrclib_good_ip)
    last = None
    orig = socket.getaddrinfo
    # 拿不到锁就立刻放弃这次 LRCLIB：那边已经有一条线程在慢慢试 IP，
    # 后面的排进来只会把 6s 超时乘起来。2026-12-14 23:18 实测同一次抓词里
    # 六条 worker 全卡在这把锁上，一首歌干等 46s，界面看起来像假死。
    if not _lrclib_ip_lock.acquire(timeout=1.5):
        raise TimeoutError("lrclib 逐 IP 通道正忙，跳过本次")
    try:
        def _make_patched(ip_addr):
            # 把逐 IP 的解析器在工厂里绑死：直接在循环体里 def 会闭包捕获循环变量
            def _patched(h, *a, **kw):
                if h == host:
                    h = ip_addr
                return orig(h, *a, **kw)
            return _patched

        for ip in ips:
            try:
                socket.getaddrinfo = _make_patched(ip)
                req = urllib.request.Request(url,
                                             headers={"User-Agent": _lrclib_ua()})
                with _opener(False).open(req, timeout=timeout) as r:
                    data = r.read()
                _lrclib_good_ip = ip
                return data
            except Exception as e:
                last = e
            finally:
                socket.getaddrinfo = orig
    finally:
        _lrclib_ip_lock.release()
    _lrclib_good_ip = None               # 全挂：清掉记忆，下轮重新试
    if last is None:
        raise RuntimeError("lrclib 逐 IP 直连没有可用地址")
    raise last


def _lrclib_fetch_json(url: str, timeout: float) -> bytes:
    """按「好 IP 记忆 → 常规两路（直连/代理）→ 逐 IP 兜底」顺序取回响应体。

    热路径（本进程已成功过一次）：直接打记住的好 IP，出词 ~3s；
    冷启动：先走通用 http_get（含系统代理，代理好时更快），失败再逐 IP。
    """
    global _lrclib_good_ip
    if _lrclib_good_ip:
        try:
            return _lrclib_get_via_ips(url, timeout=max(timeout, 6.0))
        except Exception:
            pass
    try:
        return http_get(url, headers={"User-Agent": _lrclib_ua()}, timeout=timeout)
    except Exception:
        return _lrclib_get_via_ips(url, timeout=max(timeout, 6.0))


def fetch_lrclib_candidates(title: str, artist: str, timeout: float = 8.0):
    """LRCLIB 候选（免费、无需鉴权）：返回 [{lines, words, trans, duration, raw, name, artist}]

    LRCLIB 是社区库，海外/独立音乐的覆盖率明显好于国内平台，放进来做候选更稳。
    timeout 由调用方按需收紧（它是常被墙/慢的那个源，不能让整条链路等它）。

    2026-11-14 兜底强化：歌名+歌手搜不到时，再按**纯歌名**搜一轮——
    播放器送来的歌手字段五花八门（大小写/别名/带后缀），LRCLIB 的 artist_name
    是精确过滤，改用 q= 全文搜纯歌名常常能救回一版。
    """
    out = []
    try:
        url = ("https://lrclib.net/api/search?track_name=%s&artist_name=%s"
               % (urllib.parse.quote(title), urllib.parse.quote(artist)))
        data = json.loads(_lrclib_fetch_json(url, timeout).decode("utf-8", "ignore"))
    except Exception as e:
        # 这个源长期「握手成功、读包超时」（Cloudflare 慢速滴流），每次都打完整
        # traceback 只会把用户日志刷成几百行、真问题反而被埋。改成一行摘要；
        # 完整栈每个进程只留一次（0.0 = 还没打过），第一次足以定位。
        global _lrclib_tb_t
        if _lrclib_tb_t == 0.0:
            _lrclib_tb_t = time.time()
            log("LRCLIB search failed: %s: %s\n%s"
                % (type(e).__name__, e, traceback.format_exc()))
        else:
            log("LRCLIB search failed: %s: %s" % (type(e).__name__, e))
        data = None
    for it in (data or [])[:5]:
        synced = it.get("syncedLyrics") or ""
        if not synced:
            continue                      # 纯文本（无时间轴）对本程序没用
        try:
            lines, words = parse_lrc(synced)
        except Exception:
            continue
        if not lines:
            continue
        out.append({"lines": lines, "words": words, "trans": [],
                    "duration": float(it.get("duration") or 0), "raw": synced,
                    "name": it.get("trackName") or title,
                    "artist": it.get("artistName") or artist})
    if not out and title:
        # 纯歌名兜底：q= 全文搜索（拿不到就放弃，不无限重试拖垮预算）
        try:
            url = "https://lrclib.net/api/search?q=%s" % urllib.parse.quote(title)
            data = json.loads(_lrclib_fetch_json(url, timeout).decode("utf-8", "ignore"))
        except Exception:
            return out
        for it in (data or [])[:5]:
            synced = it.get("syncedLyrics") or ""
            if not synced:
                continue
            try:
                lines, words = parse_lrc(synced)
            except Exception:
                continue
            if not lines:
                continue
            out.append({"lines": lines, "words": words, "trans": [],
                        "duration": float(it.get("duration") or 0), "raw": synced,
                        "name": it.get("trackName") or title,
                        "artist": it.get("artistName") or artist})
        if out:
            log("LRCLIB: 歌名+歌手未命中，纯歌名兜底命中 %d 条" % len(out))
    return out


def fetch_lrclib_lyric(title: str, artist: str):
    """LRCLIB 兜底（保留旧接口）：返回最优候选的原始文本，失败返回 None"""
    cands = fetch_lrclib_candidates(title, artist)
    if not cands:
        return None
    # 带逐字增强标签（<mm:ss.xx>）的版本优先
    for c in cands:
        if c["words"] and "<" in c["raw"]:
            return c["raw"]
    return max(cands, key=lambda c: score_lyrics(c["lines"], c["words"], c["trans"],
                                                 c["duration"]))["raw"]


# ---------------- 酷狗（KRC 逐字） ----------------
# 借鉴 Lyricify-Lyrics-Helper（Apache-2.0）的 Decrypter/Krc 与 Providers/Web/Kugou：
# 酷狗把逐字歌词放在 KRC 里，base64 后整体异或再 zlib 压缩。

_KRC_XOR_KEY = bytes([0x40, 0x47, 0x61, 0x77, 0x5E, 0x32, 0x74, 0x47,
                      0x51, 0x36, 0x31, 0x2D, 0xCE, 0xD2, 0x6E, 0x69])
_KRC_LINE = re.compile(r"^\[(\d+),(\d+)\](.*)$")
_KRC_SYL = re.compile(r"<(\d+),(\d+),\d+>([^<]*)")


def decrypt_krc(b64_text: str):
    """KRC 密文 -> 明文 KRC（base64 → 去 4 字节头 → 异或 → zlib → 去掉首字符）"""
    raw = base64.b64decode(b64_text)
    if raw[:4] not in (b"krc1", b"KRC1"):
        # 少数接口会把明文直接塞进来，头不符时按未加密处理
        if raw[:1] in (b"[", b"\xef"):
            return raw.decode("utf-8", "ignore")
        raw = raw[4:]
    else:
        raw = raw[4:]
    buf = bytearray(raw)
    for i in range(len(buf)):
        buf[i] ^= _KRC_XOR_KEY[i % len(_KRC_XOR_KEY)]
    text = zlib.decompress(bytes(buf)).decode("utf-8", "ignore")
    return text[1:] if text[:1] in ("\ufeff", "\x00") else text


def _krc_translation(text: str):
    """KRC 里的 [language:base64] 是翻译（每行一条，"//" 表示该行无翻译）"""
    m = re.search(r"\[language:([^\]]+)\]", text)
    if not m:
        return {}
    try:
        data = json.loads(base64.b64decode(m.group(1)).decode("utf-8", "ignore"))
        for content in data.get("content") or []:
            if content.get("type") == 1:            # type=1 为译文
                rows = [r[0] for r in (content.get("lyricContent") or [])]
                return {i: t for i, t in enumerate(rows) if t and t != "//"}
    except Exception:
        pass
    return {}


def parse_krc(text: str):
    """酷狗 KRC 逐字歌词 -> (lines, words, trans)

    KRC 行形如 `[行起点ms,行时长ms]<字相对起点ms,字时长ms,0>字<...>`，
    字的时间是**相对行首**的偏移；trans 来自 [language:] 里的逐行译文。
    """
    if not text:
        return [], {}, []
    offset_ms = 0.0
    m = re.search(r"^\[offset:\s*([+-]?\d+)\s*\]", text, re.M)
    if m:
        offset_ms = float(m.group(1))
    trans_map = _krc_translation(text)
    rows = []
    for raw in text.splitlines():
        raw = raw.strip()
        mm = _KRC_LINE.match(raw)
        if not mm:
            continue
        start = int(mm.group(1)) / 1000.0
        line_dur = int(mm.group(2)) / 1000.0
        body = mm.group(3)
        chunks = [[start + int(a) / 1000.0, max(0.05, int(b) / 1000.0), c]
                  for a, b, c in _KRC_SYL.findall(body)]
        chunks = _trim_word_chunks([[t, d, c] for t, d, c in chunks if c],
                                   line_end=start + line_dur)
        if not chunks:
            continue
        txt = "".join(c for _, _, c in chunks)
        if not txt.strip():
            continue
        rows.append((start, txt, chunks, raw))
    rows.sort(key=lambda r: r[0])
    rows = [r for r in rows
            if not is_info_line(r[1])
            and not (r[0] < 14.0 and (not r[1].strip() or _CREDIT_LOOSE.search(r[1])))]
    lines = [[max(0.0, t - offset_ms / 1000.0), txt] for t, txt, _c, _r in rows]
    words = {}
    for i, (_t, _txt, chunks, _r) in enumerate(rows):
        if len(chunks) >= 2:
            shift = offset_ms / 1000.0
            words[i] = [[max(0.0, a - shift), b, c] for a, b, c in chunks]
    trans = []
    for i, (t, _txt, _c, _r) in enumerate(rows):
        tt = trans_map.get(i)
        if tt:
            trans.append([max(0.0, t - offset_ms / 1000.0), tt])
    return lines, words, trans


def fetch_kugou_search(query: str, timeout: float = 8.0):
    """酷狗搜索：返回 [{hash, duration(秒), name, singer}]（歌词接口要用 hash+时长对齐）"""
    url = ("http://mobilecdn.kugou.com/api/v3/search/song?format=json&keyword=%s"
           "&page=1&pagesize=10&showtype=1" % urllib.parse.quote(query))
    data = json.loads(http_get(url, timeout=timeout).decode("utf-8", "ignore"))
    out = []
    for it in ((data.get("data") or {}).get("info") or []):
        out.append({
            "hash": it.get("hash") or "",
            "duration": int(it.get("duration") or 0),
            "name": it.get("songname") or "",
            "singer": it.get("singername") or "",
        })
    return out


def fetch_kugou_lyric(name: str, duration: int, file_hash: str, timeout: float = 8.0):
    """酷狗歌词：取候选里的 KRC 逐字 -> (lines, words, trans)；失败退回 LRC 文本"""
    url = ("https://lyrics.kugou.com/search?ver=1&man=yes&client=pc&keyword=%s&duration=%d&hash=%s"
           % (urllib.parse.quote(name), duration, file_hash))
    data = json.loads(http_get(url, timeout=timeout).decode("utf-8", "ignore"))
    for cand in (data.get("candidates") or [])[:3]:
        try:
            dl = json.loads(http_get(
                "https://lyrics.kugou.com/download?ver=1&client=pc&id=%s&accesskey=%s&fmt=krc&charset=utf8"
                % (cand.get("id"), cand.get("accesskey")), timeout=timeout).decode("utf-8", "ignore"))
            if dl.get("status") not in (200, 0, None) or not dl.get("content"):
                continue
            krc = decrypt_krc(dl["content"])
        except Exception:
            log("kugou krc failed:\n" + traceback.format_exc())
            continue
        lines, words, trans = parse_krc(krc)
        if lines:
            return lines, words, trans
    return [], {}, []


# ---------------- 歌词解析 ----------------

_LRC_TIME = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_LRC_WORD = re.compile(r"<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>")
_WORD_TAG = re.compile(r"<(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?>")
_LRC_META = re.compile(r"^\[(ti|ar|al|by|offset|re|ve|hash|total|kana?|tool|length)\s*:", re.I)
_YRC_LINE = re.compile(r"^\[(\d+),(\d+)\](.*)$")
_YRC_WORD = re.compile(r"\((\d+),(\d+),\d+\)([^(]*)")


def _tag_seconds(m) -> float:
    frac = m.group(3) or "0"
    return int(m.group(1)) * 60 + int(m.group(2)) + int(frac) / (10 ** len(frac))


def _split_word_tags(content: str):
    """增强 LRC 的 <mm:ss.xx>词 标签 -> [[t, dur, 词块]...]；无标签返回 None"""
    ms = list(_WORD_TAG.finditer(content))
    if not ms:
        return None
    chunks = []
    for i, m in enumerate(ms):
        t = _tag_seconds(m)
        end = ms[i + 1].start() if i + 1 < len(ms) else len(content)
        piece = content[m.end():end].strip()
        dur = (_tag_seconds(ms[i + 1]) - t) if i + 1 < len(ms) else 0.6
        if piece:
            chunks.append([max(0.0, t), max(0.15, dur), piece])
    return chunks or None


def _trim_word_chunks(chunks, line_end=None):
    """裁掉首尾空白词块 + 逐字时间轴越界清洗。

    2026-11-14 新增 dur 越界裁剪：个别源的词块 dur 会一路拖过下一行起点
    （卡拉OK波前卡住不前进）。行尾时间已知时，把每个词块的 dur 收敛到
    [t, min(t+dur, line_end)]；t 本身越界的词块整个丢弃。
    """
    while chunks and not chunks[0][2].strip():
        chunks.pop(0)
    while chunks and not chunks[-1][2].strip():
        chunks.pop()
    if line_end and line_end > 0:
        kept = []
        for t, d, txt in chunks:
            if t >= line_end:
                continue                    # 词块起点已在行尾之后：坏数据，丢弃
            kept.append([t, min(d, line_end - t), txt])
        chunks = kept
    return chunks


def _script_kind(text: str) -> str:
    """粗分文字系统，用于识别「同一时间戳下的原文 / 译文」双语 LRC。"""
    if not text:
        return ""
    if re.search(r"[\uac00-\ud7af]", text):
        return "hangul"
    if re.search(r"[\u3040-\u30ff]", text):
        return "kana"
    if re.search(r"[\u4e00-\u9fff]", text):
        return "cjk"
    if re.search(r"[A-Za-z]", text):
        return "latin"
    if re.search(r"[\u0400-\u04ff]", text):
        return "cyrillic"
    return ""


def _bilingual_pair(original: str, other: str) -> bool:
    """同一时间戳的下一行像不像译文：只认文字系统不同，不做语言猜测。

    中文原词 + 英文译词、英文原词 + 中文译词都会命中；两行都是中文
    （对唱 / 重复句）不合并，避免把正常歌词吃掉。
    """
    a, b = _script_kind(original), _script_kind(other)
    return bool(a and b and a != b)


def parse_lrc_ex(text: str):
    """LRC -> (lines, words, trans)，支持同时间戳双语合并。

    不少本地 LRC 用两条同时间戳记录分别写原文与译文。以前两条都塞进
    lines，界面按时间只能显示后一条，原文等于丢了。这里把第二条识别为
    译文放到 trans，字幕仍是一条原文 + 一条译文。
    """
    if not text:
        return [], {}, []
    offset_ms = 0.0
    m = re.search(r"^\[offset\s*:\s*([+-]?\d+)\s*\]", text, re.I | re.M)
    if m:
        offset_ms = float(m.group(1))
    rows = []
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw or _LRC_META.match(raw):
            continue
        stamps = [(int(mm) * 60 + int(ss) + (int(frac) / (10 ** len(frac)) if frac else 0))
                  for mm, ss, frac in _LRC_TIME.findall(raw)]
        if not stamps:
            continue
        rest = _LRC_TIME.sub("", raw).strip()
        chunks = _split_word_tags(rest)
        if chunks:
            txt = "".join(c for _, _, c in chunks)
        else:
            txt = _LRC_WORD.sub("", rest).strip()
        for t in stamps:
            rows.append((max(0.0, t - offset_ms / 1000.0), txt,
                         chunks if len(stamps) == 1 else None))
    rows.sort(key=lambda r: r[0])
    rows = [r for r in rows if not is_info_line(r[1])
            and not (r[0] < 14.0 and (not r[1].strip() or _CREDIT_LOOSE.search(r[1])))]
    merged = []
    trans = []
    for t, txt, chunks in rows:
        if merged and abs(t - merged[-1][0]) <= 0.05:
            if txt == merged[-1][1]:
                continue                    # 同时间戳重复同一句：只留一条
            if _bilingual_pair(merged[-1][1], txt):
                trans.append([t, txt])
                continue
        merged.append((t, txt, chunks))
    lines = [[t, txt] for t, txt, _c in merged]
    words = {}
    for i, (_t, _txt, c) in enumerate(merged):
        if c and len(c) >= 2:
            words[i] = c
    return lines, words, trans


def parse_lrc(text: str):
    """LRC -> (lines, words)；保留旧签名，双语译文请用 ``parse_lrc_ex``。"""
    lines, words, _trans = parse_lrc_ex(text)
    return lines, words


def parse_yrc(text: str):
    """网易云 YRC 逐字歌词 -> (lines, words)"""
    if not text:
        return [], {}
    rows = []
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw or raw.startswith("{"):
            continue
        m = _YRC_LINE.match(raw)
        if not m:
            continue
        start = int(m.group(1)) / 1000.0
        dur = int(m.group(2)) / 1000.0
        chunks = [[int(a) / 1000.0, max(0.05, int(b) / 1000.0), c]
                  for a, b, c in _YRC_WORD.findall(m.group(3))]
        chunks = _trim_word_chunks(chunks, line_end=start + dur)
        if not chunks:
            chunks = [[start, dur, ""]]
        txt = "".join(c for _, _, c in chunks)
        rows.append((start, txt, chunks))
    rows.sort(key=lambda r: r[0])
    rows = [r for r in rows if not is_info_line(r[1])
            and not (r[0] < 14.0 and (not r[1].strip() or _CREDIT_LOOSE.search(r[1])))]
    lines = [[t, txt] for t, txt, _c in rows]
    words = {i: c for i, (_t, _txt, c) in enumerate(rows) if len(c) >= 2}
    return lines, words


def parse_trans(text: str):
    """翻译 / 音译 LRC -> [[t, 文本]...]（与原文同时间轴，按行匹配）"""
    if not text:
        return []
    rows = []
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw or _LRC_META.match(raw):
            continue
        stamps = [(int(mm) * 60 + int(ss) + (int(frac) / (10 ** len(frac)) if frac else 0))
                  for mm, ss, frac in _LRC_TIME.findall(raw)]
        if not stamps:
            continue
        txt = _LRC_WORD.sub("", _LRC_TIME.sub("", raw)).strip()
        if not txt:
            continue
        for t in stamps:
            rows.append((max(0.0, t), txt))
    rows.sort(key=lambda r: r[0])
    return [[t, txt] for t, txt in rows]


def _cache_path(key: str) -> str:
    return os.path.join(CACHE_DIR, hashlib.md5(key.encode("utf-8")).hexdigest() + ".json")



# ---------------- 歌词格式识别 / 时间轴工具 ----------------
# 借鉴 Lyricify-Lyrics-Helper 的 TypeHelper（自动识别）与 OffsetHelper（整体偏移）。

LYRIC_FORMATS = {
    "lrc": "LRC 逐行",
    "yrc": "网易云 YRC 逐字",
    "krc": "酷狗 KRC 逐字",
    "unsynced": "未同步纯文本",
}

_LRC_STAMP = re.compile(r"^\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\]", re.M)
_YRC_STAMP = re.compile(r"^\[\d+,\d+\]\(\d+,\d+,\d+\)", re.M)
_KRC_STAMP = re.compile(r"^\[\d+,\d+\]<\d+,\d+,\d+>", re.M)


def detect_lyric_format(text: str) -> str:
    """按特征识别歌词格式（无需声明类型即可解析，对应 Lyricify 的 TypeHelper）"""
    if not text:
        return "unsynced"
    if _KRC_STAMP.search(text) or "[language:" in text:
        return "krc"
    if _YRC_STAMP.search(text):
        return "yrc"
    if _LRC_STAMP.search(text):
        return "lrc"
    return "unsynced"


def parse_lyrics_auto(text: str):
    """自动识别格式并解析，返回 (lines, words, trans)"""
    fmt = detect_lyric_format(text)
    if fmt == "krc":
        return parse_krc(text)
    if fmt == "yrc":
        lines, words = parse_yrc(text)
        return lines, words, []
    if fmt == "lrc":
        return parse_lrc_ex(text)
    return [], {}, []


def offset_lines(lines, words=None, trans=None, seconds: float = 0.0):
    """整条时间轴平移 seconds（正=歌词更晚出现），对应 Lyricify 的 OffsetHelper"""
    if not seconds:
        return lines, words or {}, trans or []
    new_lines = [[max(0.0, t + seconds), txt] for t, txt in lines]
    new_words = {i: [[max(0.0, a + seconds), d, c] for a, d, c in chunks]
                 for i, chunks in (words or {}).items()}
    new_trans = [[max(0.0, t + seconds), txt] for t, txt in (trans or [])]
    return new_lines, new_words, new_trans


def downgrade_to_lines(lines, trans=None):
    """逐字 -> 逐行（丢掉 word 层），用于不支持逐字的场景"""
    return [list(r) for r in lines], {}, [list(r) for r in (trans or [])]


def generate_lrc(lines, trans=None) -> str:
    """生成标准 LRC 文本（导出 / 与外部播放器互通）"""
    def stamp(t: float) -> str:
        t = max(0.0, float(t))
        return "[%02d:%05.2f]" % (int(t // 60), t % 60)

    out = []
    if trans:
        seen = {}
        for t, txt in trans:
            seen.setdefault(round(float(t), 2), txt)
        for t, txt in lines:
            out.append("%s%s" % (stamp(t), txt))
            tt = seen.get(round(float(t), 2))
            if tt:
                out.append("%s%s" % (stamp(t), tt))
    else:
        for t, txt in lines:
            out.append("%s%s" % (stamp(t), txt))
    return "\n".join(out)


# ---------------- 歌词质量评分 / 清洗 ----------------
# 借鉴 Lyricify 的「智能匹配引擎」：多源候选先打分再择优，而不是先到先得；
# 以及 Lyrics Optimization：去空行 / 去制作名单 / 同时间戳去重 / 繁简转换。

_EMPTY_RE = re.compile(r"^[\s\-–—~·.、,，!！?？…]*$")


def cache_timeline_broken(lines, duration) -> bool:
    """缓存的时间轴是否和曲目时长对不上（**两侧都判**：太短或太长）。

    只在**已知曲目时长**时判断：拿到时长说明播放器报了它，末行离结尾太远
    基本就是短版本（试听版 / 早期剪辑版），不是正常长尾奏。

    尾部空太多（实测触发：180度 / 孙燕姿 303s，缓存里是 194s 版本的词，
    末行停在 172s，播放到后半段歌词完全不动）。

    末行越过结尾（2026-12-02 新增，镜像问题）：拿的是**更长那一版**的词，
    最后几句永远播不到。实测触发：天黑黑 / 孙燕姿，播放器报 235s，QQ 源那份
    末行 253.3s（+18.3s），最后两句「天黑黑 欲落雨 / 天黑黑 黑黑」播不到；
    旧实现只算 `duration - last`，越过时间时是负数，永远 False —— 越界反而被
    当成「对得上」放行，缓存回读也照样放行，错版本被反复复用。
    """
    if not lines or not duration or float(duration) <= 0:
        return False
    try:
        last = max(float(r[0]) for r in lines)
    except (TypeError, ValueError, IndexError):
        return False
    dur = float(duration)
    # 尾部空太多 = 只覆盖了前半段（短版本 / 试听版）
    if dur - last > max(60.0, dur * 0.25):
        return True
    # 末行越过结尾 = 拿的是更长那一版的词。容差 max(6s, 3%)：235s → 7.05s，
    # 抓得住 18.3s；又放过 LRC 常见的「末行比时长多 1~3s」和版本间 ±5s 的
    # 时长差。**别放宽到 10s 以上**（会抓不住），也别取 0（尾部带占位行的
    # 正常歌词会被判坏，每次播放都重取）。
    if last - dur > max(6.0, dur * 0.03):
        return True
    return False


def cand_fingerprint(lines) -> tuple:
    """候选指纹：行数 + 首行时间 + 末行时间。

    同一录音版本这三个值稳定；换个版本（试听版/现场版）必然不同。
    用户选定某一份候选后把它存下来，下次按指纹精确取回，不再靠评分赌。
    """
    if not lines:
        return (0, 0.0, 0.0)
    ts = [float(r[0]) for r in lines if r and r[0] is not None]
    if not ts:
        return (len(lines), 0.0, 0.0)
    return (len(lines), round(min(ts), 1), round(max(ts), 1))


def build_candidates(by_src, duration: float = 0.0, artist_c: str = "") -> list:
    """把各源拿到的候选整理成一张表，供界面列给用户挑。

    以前输家候选在 ``_gather_sources`` 返回后就被丢掉，用户看到错版本
    只能挨个换源试。现在把每个源的「歌手 / 行数 / 首末行 / 有无逐字 /
    质量分」都带出来，选哪份由人定。
    """
    out = []
    for src in ("qq", "netease", "kugou", "lrclib"):
        c = (by_src or {}).get(src) or {}
        ls = c.get("lines") or []
        if not ls:
            continue
        n, first, last = cand_fingerprint(ls)
        out.append({
            "src": src,
            "singer": c.get("singer") or "",
            "n": n,
            "first": first,
            "last": last,
            "words": bool(c.get("words")),
            "trans": bool(c.get("trans")),
            "score": score_lyrics(ls, c.get("words"), c.get("trans"),
                                  duration, artist_c=artist_c,
                                  singer=c.get("singer") or ""),
            "fp": [n, first, last],
        })
    return out


def corresponds(lines, duration) -> bool:
    """候选的时间轴是否对得上实际播放时长。

    这是「自动切换」的判据：对不上的那份直接排到能对上的后面，用户不用点
    任何东西。**两个方向都算对不上**：末行停在时长一大截之前（短版本 /
    试听版 / 别的录音），以及末行越过结尾（拿的是更长那一版的词，最后几句
    永远播不到 —— 天黑黑实测 +18.3s）。时长未知时一律算「对得上」——没有
    参照就不拿它当排序依据，退回按质量分择优。
    """
    if not duration or float(duration) <= 0:
        return True
    return not cache_timeline_broken(lines, float(duration))


def header_title(lines) -> str:
    """歌词文件自带的首行标题（LRC/KRC 往往第一行就是「歌名 - 歌手」）。

    只认「时间≈0 且长度像标题」的那一行：网易云的行级 LRC 通常没有这行，
    那就返回空串，调用方据此跳过版本复核。
    """
    if not lines:
        return ""
    try:
        t, txt = float(lines[0][0]), str(lines[0][1]).strip()
    except (TypeError, ValueError, IndexError):
        return ""
    if t <= 2.0 and 0 < len(txt) <= 60:
        return txt
    return ""


def score_lyrics(lines, words=None, trans=None, duration: float = 0.0,
                 artist_c: str = "", singer: str = "",
                 title_c: str = "") -> int:
    """候选质量分：有逐字 +30、有翻译 +12、行数（封顶 25）、末行贴合歌曲时长 +15

    宁可多试一个源拿到带逐字时间轴的版本，也不要先用普通 LRC 顶上。

    ⚠️ `artist_c`/`singer` 是**错配否决项**（2026-10-03 加）：只要调用方能给出
    目标歌手，就对「候选歌手与之不符」的结果重罚。原因是错配结果往往**恰恰带逐字
    时间轴**，光看质量分反而会让「别人的歌词」击败「正确但只有行级的歌词」——
    实测「无所谓 / 杨千嬅」三个源都返回杨坤/蔡健雅/方大同的版本且带逐字。
    罚得比「逐字 +30」更重（-60），确保正确性永远优先于卡拉OK效果。
    """
    if not lines:
        return -1
    score = 0
    if words:
        # 逐字只有和行文本对得上才可信（借 EasyDesktopLyrics「匹配率≥60%」）。
        # 对不上多半是串了别的版本的逐字，加分反而会把错版本顶上来。
        try:
            _wr = _lyric_match.word_line_match_rate(lines, words)
        except Exception:
            _wr = 1.0
        if _wr >= 0.6:
            score += 30
        else:
            score -= 10
    if trans:
        score += 12
    score += min(len(lines), 25)
    if duration and duration > 0:
        last = max(float(r[0]) for r in lines)
        # 2026-12-02：奖励项改成**单向**。旧写法用 abs(last - duration)，对
        # 「末行越过结尾」和「末行偏早」一视同仁 —— 天黑黑 / 孙燕姿（235s）
        # 那份末行 253.3s 的错版本因为 |18.3| ≤ 28.2 反而白拿 +10，越界成了加分项。
        # 现在只有末行落在曲目内（留 8s 松弛，别让 5s 版本差不给分）才算「贴合」。
        if last <= duration + 8:                       # 末行远超时长 = 大概率串词
            score += 5
            if duration - last <= max(12.0, duration * 0.12):   # 单向差，不用 abs
                score += 10
        # 镜像下面那条「尾部空太多」：末行**越过结尾**太多 = 拿了更长那一版的词，
        # 后半段（其实是最后几句）永远播不到。门槛比 cache_timeline_broken 的
        # 否决线宽（30s / 15% vs 6s / 3%）——否决要灵敏，扣分只惩罚离谱的。
        if last - duration > max(30.0, duration * 0.15):
            score -= 25
        # 2026-11-14 新增两条**错版本否决线**：时间轴对不上，逐字再漂亮也必然不同步。
        # 末行拖到时长 1.5 倍以外（串了别的歌 / 加长混音版）；
        # 首行出现在时长 85% 之后（整首歌快放完了才开唱，必是别的版本）。
        if last > duration * 1.5 + 20:
            score -= 40
        first = min(float(r[0]) for r in lines)
        if first > duration * 0.85 + 5.0:
            score -= 40
        # 2026-11-26 新增：**尾部空太多** = 这份时间轴只覆盖了整首的前半段。
        # 实测触发：正在播《最后一页 (Live)》，误取了 223s 的录音室版，
        # 它的末行停在 210.4s —— 后面 40s 根本没有歌词，一眼就是另一个版本。
        # 门槛取 30s 和 15% 的较大者：短歌的「正常长尾奏」不至于被误伤。
        if duration - last > max(30.0, duration * 0.15):
            score -= 25
        # 严重截断（只覆盖前半段）再补一刀：这类版本往往是**同一首歌的短版本**
        # （试听版 / 早期剪辑版），歌词文字一模一样、时间轴整体压缩，看起来
        # 就是「越唱越不对」。实测：180度 / 孙燕姿 303s，酷狗那条 194s 的版本
        # 末行停在 172s，靠逐字 +30 硬是压过了网易云正确版本。
        # 只有尾部空到 1/4 以上才算，正常长尾奏（5 分钟歌留 60s 尾奏）不误伤。
        if duration - last > max(60.0, duration * 0.25):
            score -= 30
    # 2026-11-14 新增「空档判据」：最大行间隔离谱 = 这份时间轴断了一段。
    # 实测触发：我听人说思念像风一样 / 顾叮当，34 行逐字齐全，但 122.3s → 182.7s
    # 空了 60.4s（中位间隔才 5.7s），播到那一段画面会停在「等风来」上一分钟不动，
    # 用户报的就是「该换行没换」。既然补不出词，至少别让它挤掉时间轴连续的候选：
    # 扣 30 分正好抵消「有逐字」的 +30，同分下让连续的那份赢。
    # ⚠️ 幅度**刻意不加大**。实测同歌手有一首「借一阵自由晚风(我听人说思念像风一样)」
    #    ——同 hook、不同歌，57 行、最大间隔只有 19.4s，只要罚得再重一点它就会顶上来，
    #    用户会看到整首别人的歌词。空档只说明「这份词不全」，不能说明「别家更好」。
    if len(lines) >= 3:
        pts = sorted(float(r[0]) for r in lines)
        gs = sorted(b - a for a, b in zip(pts, pts[1:]))
        if gs and gs[-1] > max(30.0, gs[len(gs) // 2] * 6.0):
            score -= 30
    if artist_c and singer and not _singer_matches(artist_c, singer):
        score -= 60                                   # 错配重罚，压过逐字的 +30
    # 文种否决（2026-12-14 23:0x）：中文歌名配了一整篇英文词（或反过来），
    # 只可能是串了别人的词。实测真机出现「周杰伦的歌 + but i'm feeling that
    # i will…19 行英文」，标题兜底把某个英文版顶了上来 —— 用户眼里就是
    # 「播放和歌词完全对不上」。这条比错配更硬，因为连语言都不一样。
    if title_c and _looks_other_language(title_c, lines):
        score -= 70
    # 变速版本否决（2026-12-02）：1.2x / 女声版 / DJ 版这类「整条时间轴被按比例
    # 压缩」的歌词，末行离时长只差 17s，落进「正常长尾奏」容差被放行，播起来
    # 每一行都越走越早。只有歌词自带标题才判得出，所以放在最后、只在有标题时生效。
    if title_c:
        hdr = header_title(lines)
        try:
            if hdr and _lyric_match.speed_conflict(hdr, title_c):
                score -= 80
        except AttributeError:                        # 老版本 match 模块，忽略
            pass
    return score


_CJK_CH = re.compile(r"[\u3400-\u9fff]")


def _looks_other_language(title_c: str, lines) -> bool:
    """标题是中文、歌词却基本没有中文（或反过来）→ 多半是别人的词。

    只看「量」不看具体词：中文标题下英文歌名／英文版翻唱都可能正常出现，
    但整篇 40 个以上字母、中文字符占比不到 10%，就不可能是这首歌的中文词。
    """
    t = (title_c or "").strip()
    if not t or not lines:
        return False
    body = " ".join(str(r[1]) for r in lines[:60] if len(r) > 1)
    if not body.strip():
        return False
    cjk = len(_CJK_CH.findall(body))
    latin = len(re.findall(r"[A-Za-z]", body))
    total = cjk + latin
    if total <= 0:
        return False
    ratio_cjk = cjk / total
    t_cjk = bool(_CJK_CH.search(t))
    # 只判「中文标题 + 整篇拉丁字母」这一向。反过来（英文标题 + 中文词）在国内
    # 源里太常见了（外文歌的中文版 / 官方中文译词），罚它会误伤，不碰。
    if t_cjk and latin > 40 and ratio_cjk < 0.10:
        return True
    return False


def _credit_suspect(txt: str) -> bool:
    """结构化疑名单行（v2.0.7 集中区剔除用，**格式无关**的兜底防线）。

    形状判据（与词表无关，专防「角色词表覆盖不到的新形态」）：
    含冒号、无句末标点（。？！问叹号=歌词）、长度 4~60、冒号前的角色段
    2~24 字且不含引号/括号（引号多为对白）。
    单条不删——只有头/尾**连续 ≥2 条**才整段剔除（见 _credit_run_indexes）。
    """
    if (":" not in txt and "：" not in txt):
        return False
    if len(txt) > 60 or len(txt) < 4:
        return False
    if any(c in txt for c in "。？！?!"):
        return False
    m = re.match(r"^\s*([^:：]{2,24})[:：]", txt)
    if not m:
        return False
    role = m.group(1)
    if any(c in role for c in '“”"「」『』()（）'):
        return False
    return True


def _credit_run_indexes(texts) -> set:
    """头/尾「疑似名单行」连续段（≥2 条）的索引集合。

    制作名单几乎总集中在歌曲**开头**（演唱开始前）或**结尾**，以连续
    多条的形态出现；单条冒号行（对白/歌词）不动，正中段绝不动，
    剔除后行数为 0 时整体回滚（防误杀）。
    """
    drop = set()
    n = len(texts)
    if n == 0:
        return drop
    i = 0
    while i < n and _credit_suspect(texts[i]):
        i += 1
    if i >= 2:
        drop |= set(range(i))
    j = n - 1
    while j >= 0 and _credit_suspect(texts[j]):
        j -= 1
    if (n - 1 - j) >= 2:
        drop |= set(range(j + 1, n))
    if len(drop) >= n:
        return set()          # 全部命中：保守回滚，交由上层显示
    return drop


def clean_lyrics(lines, words=None, trans=None, keep_info: bool = False,
                 singer: str = ""):
    """清洗歌词，返回 (lines, words, trans)

    - 丢弃空行 / 纯符号行；
    - 丢弃信息行（版权声明、歌词水印、"歌手 - 歌名"标题行，以及
      "歌名(别名)-歌手"这种连字符不带空格的标题行）；
    singer 只用来识别「尾巴就是歌手名」的标题行，留空就只按形状判。
    - 同一时间戳的重复行只保留第一条（多歌手版本常见）；
    - 按时间重新排序；words 的行号随重建后的 lines 重新编号。
    - 头/尾「疑似名单集中区」整段剔除（≥2 条连续冒号名单行，v2.0.7）。
    """
    if not lines:
        return [], {}, []
    src_words = words or {}
    kept, seen = [], set()
    for i, row in enumerate(lines):
        t = float(row[0])
        txt = str(row[1] if len(row) > 1 else "").strip()
        if not txt or _EMPTY_RE.match(txt):
            continue
        role = role_line_text(txt)
        if role:
            txt = role               # 「女」→「女：」，并保留（不当信息行丢）
        elif not keep_info and is_info_line(txt, singer):
            continue
        k = round(t, 2)
        if k in seen:
            continue
        seen.add(k)
        kept.append((i, t, txt))
    kept.sort(key=lambda r: r[1])
    drop = _credit_run_indexes([txt for _i, _t, txt in kept])
    if drop:
        log("clean_lyrics: 剔除头/尾名单集中区 %d 行: %s"
            % (len(drop), "、".join(txt for j, (_i, _t, txt) in enumerate(kept)
                                    if j in drop)[:120]))
        kept = [k for j, k in enumerate(kept) if j not in drop]
    new_lines = [[t, txt] for _i, t, txt in kept]
    new_words = {}
    for n, (i, _t, _txt) in enumerate(kept):
        if i in src_words:
            new_words[n] = [list(c) for c in src_words[i]]
    new_trans = []
    for t, txt in (trans or []):
        s = str(txt or "").strip()
        if not s or _EMPTY_RE.match(s) or is_info_line(s):
            continue
        new_trans.append([float(t), s])
    return new_lines, new_words, new_trans


_log_gap_seen = {}   # (歌名, 歌手, 空档秒) -> 上次记录时刻，避免多源重复刷同一句


def _log_gap(title_c, artist_c, lines):
    """时间轴有大空档时落一行日志（用户报「卡住」时先看这里）。

    实测「我听人说思念像风一样 / 顾叮当」三个源都缺 122.3s→182.7s 这 60.4s，
    播到那一段画面会停在上一句不动。以前这种情况日志里一点痕迹都没有，
    只能靠翻缓存文件才看得出来，用户和排查者都以为是程序卡死。
    """
    if not lines or len(lines) < 3:
        return
    ts = sorted(float(r[0]) for r in lines)
    pairs = list(zip(ts, ts[1:]))
    gaps = sorted(b - a for a, b in pairs)
    med, worst = gaps[len(gaps) // 2], gaps[-1]
    if worst <= max(30.0, med * 6.0):
        return
    for a, b in pairs:
        if b - a >= worst - 0.01:
            # 同一次加载里多个源都会走到这里，同一首歌的空档会被记两三条。
            # 30 秒内同一 (歌, 空档) 只记一次。
            key = (title_c, artist_c, round(b - a, 1))
            now_t = time.time()
            if now_t - _log_gap_seen.get(key, 0.0) < 30.0:
                return
            if len(_log_gap_seen) > 200:
                _log_gap_seen.clear()
            _log_gap_seen[key] = now_t
            log("歌词：时间轴有空档 %.1fs（%.1f→%.1f，中位 %.1fs）%s - %s"
                " —— 这一段会停在上一句不动，不是卡死"
                % (b - a, a, b, med, title_c, artist_c))
            return


def clean_lyrics_trans_only(trans):
    """只清洗翻译 / 罗马音时间轴（[[t, 文本]...]），不动正文——
    罗马音（roma）单独走缓存时没有正文相伴，需要独立清洗。"""
    out = []
    for t, txt in (trans or []):
        s = str(txt or "").strip()
        if not s or _EMPTY_RE.match(s) or is_info_line(s):
            continue
        out.append([float(t), s])
    return out


# ---------------- 繁简转换（Lyricify Lyrics Optimization 的可选能力） ----------------
# 内置「高频字」表，覆盖歌词中最常见的繁体字；完整表可放在
# %APPDATA%\Desktop-sing\t2s.tsv（每行「繁体<TAB>简体」，支持一行多组），优先使用它。

T2S_TABLE_PATH = os.path.join(CFG_DIR, "t2s.tsv")

T2S_PARTIAL = """
這这 們们 說说 對对 時时 會会 個个 來来 為为 爲为 與与 國国 學学 產产 東东 車车 馬马 鳥鸟 魚鱼
龍龙 風风 雲云 電电 話话 語语 讀读 寫写 聽听 見见 覺觉 讓让 誰谁 麼么 麽么 樣样 過过 還还 進进 邊边
際际 現现 實实 無无 愛爱 夢梦 淚泪 傷伤 憶忆 記记 認认 識识 願愿 應应 該该 燈灯 陽阳 陰阴 間间 門门
問问 開开 關关 長长 張张 後后 從从 眾众 兒儿 頭头 發发 髮发 隻只 臺台 萬万 億亿 絲丝 兩两 嚴严 喪丧
樂乐 習习 書书 買买 亂乱 爭争 於于 虧亏 亞亚 僅仅 倉仓 儀仪 價价 優优 傳传 偉伟 體体 餘余 侶侣 俠侠
倆俩 債债 傾倾 儲储 黨党 蘭兰 興兴 養养 獸兽 內内 軍军 農农 沖冲 決决 況况 凍冻 淨净 涼凉 減减 鳳凤
憑凭 凱凯 擊击 創创 別别 剎刹 製制 則则 剛刚 劍剑 劉刘 動动 務务 勳勋 勢势 勵励 勸劝 辦办 協协 單单
賣卖 衛卫 卻却 廠厂 廳厅 歷历 曆历 壓压 厭厌 縣县 參参 雙双 變变 疊叠 號号 嘆叹 團团 園园 圍围 圖图
圓圆 聖圣 場场 壞坏 塊块 堅坚 壇坛 墳坟 墜坠 壘垒 聲声 殼壳 處处 備备 復复 複复 夾夹 奪夺 獎奖 奮奋
妝妆 婦妇 媽妈 嬌娇 娛娱 嬰婴 嬋婵 寧宁 寶宝 審审 宮宫 寬宽 賓宾 尋寻 導导 壽寿 將将 爾尔 塵尘 嘗尝
盡尽 儘尽 層层 屬属 歲岁 崗岗 島岛 嶺岭 峽峡 嶄崭 巔巅 幣币 師师 帳帐 幟帜 帶带 幫帮 廣广 莊庄 慶庆
廬庐 廟庙 廢废 棄弃 鬧闹 閣阁 異异 彎弯 彈弹 強强 歸归 當当 錄录 徹彻 徑径 禦御 懷怀 態态 憐怜 總总
戀恋 懇恳 惡恶 惱恼 悅悦 懸悬 驚惊 懼惧 慘惨 懲惩 憊惫 慚惭 慣惯 懾慑 懶懒 戲戏 戰战 戶户 撲扑 執执
擴扩 掃扫 揚扬 擾扰 撫抚 拋抛 護护 報报 擔担 擬拟 攏拢 擁拥 撥拨 擇择 掛挂 摯挚 損损 換换 據据 擄掳
摻掺 攬揽 撐撑 擻擞 敵敌 數数 斂敛 斬斩 斷断 舊旧 曠旷 曇昙 晝昼 顯显 曬晒 曉晓 暈晕 晉晋 機机 殺杀
雜杂 權权 條条 楊杨 極极 構构 槍枪 楓枫 櫃柜 標标 棧栈 棟栋 樹树 檔档 橋桥 檢检 樓楼 歡欢 歐欧 殘残
殞殒 毀毁 氣气 漢汉 湯汤 洶汹 溝沟 沒没 淪沦 濘泞 瀉泻 澤泽 潔洁 灑洒 淺浅 漿浆 澆浇 濁浊 測测 濟济
渾浑 濃浓 湧涌 塗涂 濤涛 澇涝 渦涡 潤润 澀涩 澱淀 濕湿 潰溃 滾滚 滿满 濾滤 濫滥 濱滨 灘滩 滯滞 潛潜
瀾澜 湊凑 滅灭 靈灵 災灾 燦灿 爐炉 點点 煉炼 爛烂 煙烟 煩烦 燒烧 燙烫 熱热 煥焕 爺爷 牘牍 牽牵 犧牺
猶犹 狽狈 獰狞 獨独 狹狭 獅狮 獄狱 獵猎 豬猪 貓猫 蝟猬 獻献 瑪玛 環环 瑣琐 瓊琼 甕瓮 畫画 暢畅 療疗
瘧疟 瘍疡 瘡疮 瘋疯 癰痈 痙痉 癢痒 瘓痪 癡痴 癱瘫 癮瘾 癲癫 皚皑 皺皱 盜盗 盤盘 監监 蓋盖 睜睁 瞞瞒
磯矶 礬矾 礦矿 碼码 磚砖 硯砚 礙碍 禮礼 禱祷 祿禄 離离 種种 積积 稱称 穢秽 穩稳 窮穷 竊窃 竅窍 窯窑
竄窜 窩窝 窺窥 豎竖 競竞 筍笋 筆笔 籠笼 築筑 篩筛 篳筚 籌筹 簽签 簡简 籮箩 糞粪 糧粮 緊紧 糾纠 紀纪
紉纫 緯纬 純纯 紗纱 綱纲 納纳 縱纵 紛纷 紙纸 紐纽 線线 練练 組组 細细 織织 終终 絆绊 紹绍 經经 綁绑
絨绒 結结 繞绕 繪绘 給给 絡络 絕绝 絞绞 統统 繼继 績绩 緒绪 續续 繩绳 維维 綿绵 繃绷 綜综 綠绿 綴缀
纜缆 緝缉 緞缎 緩缓 編编 緣缘 縛缚 縫缝 纏缠 縮缩 繳缴 網网 羅罗 罰罚 罷罢 羨羡 翹翘 恥耻 聶聂 聾聋
職职 聯联 聰聪 肅肃 腸肠 膚肤 腫肿 脹胀 脅胁 膽胆 勝胜 膠胶 脈脉 臟脏 髒脏 腦脑 膿脓 臉脸 臘腊 膩腻
騰腾 輿舆 艦舰 艙舱 艱艰 蘆芦 蘇苏 蘋苹 範范 莖茎 繭茧 薦荐 藥药 榮荣 萊莱 蓮莲 獲获 穫获 瑩莹 蘿萝
營营 蕭萧 薩萨 蔥葱 藍蓝 薊蓟 驀蓦 薔蔷 藹蔼 蘊蕴 藪薮 蘚藓 虜虏 慮虑 虛虚 蟲虫 虯虬 雖虽 蝕蚀 蟻蚁
蠶蚕 蠔蚝 蠻蛮 蠟蜡 蠅蝇 蟬蝉 蠍蝎 蠑蝾 銜衔 補补 襯衬 襖袄 裝装 襠裆 褲裤 觀观 規规 覓觅 視视 覽览
觴觞 觸触 訂订 計计 討讨 訓训 議议 訊讯 講讲 諱讳 訝讶 訥讷 許许 訛讹 論论 訟讼 諷讽 設设 訪访 訣诀
證证 評评 詛诅 訴诉 診诊 詞词 譯译 試试 詩诗 誠诚 誕诞 詢询 詳详 誡诫 誣诬 誤误 誘诱 誦诵 請请 諸诸
諾诺 課课 調调 諒谅 談谈 誼谊 謀谋 謊谎 諧谐 謂谓 諺谚 謎谜 謝谢 謠谣 謗谤 謙谦 謹谨 謬谬 譚谭 譜谱
譴谴 穀谷 貝贝 貞贞 負负 貢贡 財财 責责 賢贤 敗败 賬账 貨货 質质 販贩 貪贪 貧贫 貶贬 購购 貫贯 賤贱
貼贴 貴贵 貸贷 貿贸 費费 賀贺 貽贻 賊贼 賈贾 賄贿 賃赁 賂赂 贓赃 資资 賑赈 賒赊 賦赋 賭赌 贖赎 賞赏
賜赐 賠赔 賴赖 賺赚 賽赛 讚赞 贊赞 贈赠 贍赡 贏赢 贛赣 趙赵 趕赶 趨趋 躍跃 蹌跄 蹺跷 踐践 躋跻 踴踊
躊踌 蹤踪 躡蹑 蹣蹒 軋轧 軌轨 軒轩 轉转 輪轮 軟软 轟轰 軸轴 輕轻 載载 轎轿 較较 輻辐 輯辑 輸输 轄辖
輾辗 轆辘 轍辙 辮辫 達达 遷迁 邁迈 運运 這这 遠远 違违 連连 遲迟 跡迹 蹟迹 遞递 邏逻 遺遗 遙遥 鄧邓
郵邮 鄰邻 鬱郁 鄭郑 醞酝 醬酱 釀酿 釋释 裏里 裡里 鑒鉴 鑑鉴 針针 釘钉 釣钓 鈣钙 鈍钝 鈔钞 鐘钟 鍾钟
鈉钠 鋼钢 鑰钥 欽钦 鉤钩 錢钱 鉗钳 鑽钻 鐵铁 鈴铃 鉛铅 鉚铆 銅铜 鋁铝 鎧铠 銘铭 銀银 鋪铺 鏈链 銷销
鎖锁 鍋锅 鏽锈 鋒锋 銳锐 錯错 錫锡 鑼锣 錘锤 錦锦 鍵键 鋸锯 鍍镀 鎮镇 鎬镐 鏡镜 閉闭 闖闯 閒闲 悶闷
閘闸 聞闻 閥阀 閱阅 隊队 陣阵 階阶 陸陆 陳陈 陝陕 險险 隨随 隱隐 難难 雛雏 黴霉 霧雾 頁页 頂顶 項项
順顺 須须 頑顽 顧顾 頓顿 頒颁 預预 顱颅 領领 頰颊 頸颈 頻频 顆颗 題题 顏颜 額额 顛颠 顫颤 飄飘 飛飞
飢饥 飯饭 飲饮 飾饰 飽饱 飼饲 饒饶 館馆 饋馈 饞馋 饅馒 馭驭 馳驰 驅驱 駁驳 驢驴 駛驶 駐驻 駝驼 駕驾
罵骂 驕骄 駱骆 駭骇 驗验 駿骏 騎骑 騙骗 騷骚 驟骤 髏髅 魯鲁 鮮鲜 鯉鲤 鯨鲸 鱷鳄 鳩鸠 雞鸡 鳴鸣 鴉鸦
鷗鸥 鴿鸽 齒齿 齡龄 龔龚 兇凶 綺绮 綻绽 綽绰 頹颓 飆飙 餓饿 鬍胡 龜龟 靦腼 乾干 幹干
"""

_T2S_CACHE = None


def _load_t2s() -> dict:
    """繁体 -> 简体映射：外部 t2s.tsv 优先，其次内置高频字表"""
    global _T2S_CACHE
    if _T2S_CACHE is not None:
        return _T2S_CACHE
    table = {}
    try:
        with open(T2S_TABLE_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split()
                if len(parts) >= 2 and len(parts[0]) == len(parts[1]):
                    for a, b in zip(parts[0], parts[1]):
                        table[a] = b
    except OSError:
        pass
    for tok in T2S_PARTIAL.split():
        if len(tok) == 2:
            table.setdefault(tok[0], tok[1])
    _T2S_CACHE = table
    return table


def to_simplified(text: str, table: dict = None) -> str:
    """繁体 -> 简体（只覆盖表内字符，未收录的原样保留）"""
    if not text:
        return text
    t = table if table is not None else _load_t2s()
    return "".join(t.get(c, c) for c in text)


_S2T_CACHE = None


def _load_s2t() -> dict:
    """简体 -> 繁体映射：内置表的**反向**（繁→简是单射的场合直接可逆）。
    多个繁体字映射到同一简体字时（如「里/裡→里」），反向取**第一个**出现的
    繁体（内置表顺序即常用度顺序，較常見者在前）。外部 t2s.tsv 优先于内置。"""
    global _S2T_CACHE
    if _S2T_CACHE is not None:
        return _S2T_CACHE
    table = {}
    # 外部 t2s.tsv 反向优先（与 _load_t2s 的优先级口径一致）
    try:
        with open(T2S_TABLE_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split()
                if len(parts) >= 2 and len(parts[0]) == len(parts[1]):
                    for a, b in zip(parts[0], parts[1]):
                        table.setdefault(b, a)
    except OSError:
        pass
    for tok in T2S_PARTIAL.split():
        if len(tok) == 2 and tok[1] not in table:
            table[tok[1]] = tok[0]
    _S2T_CACHE = table
    return table


def to_traditional(text: str, table: dict = None) -> str:
    """简体 -> 繁体（面向港台用户：国内平台歌词以简体为主，一键转繁显示）"""
    if not text:
        return text
    t = table if table is not None else _load_s2t()
    return "".join(t.get(c, c) for c in text)


_SINGER_SPLIT_RE = re.compile(
    r"[\(\)（）\[\]【】/、,，;；·&|]+"
    r"|(?<![a-z])(?:feat|ft|and)(?![a-z])"
    r"|与"
    # 只在两个汉字之间的空白处切（「周杰伦 杨瑞代」），英文名里的空格必须保留：
    # 拆成 taylor/swift 后 "taylor" 会误配 Taylor Lautner。
    r"|(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])")


def _singer_tokens(singer: str) -> set:
    """把歌手字段拆成可比对的词元。

    各源形态差异很大，要统一：
      「买辣椒也用券」              → {买辣椒也用券}
      「冯沁苑(买辣椒也用券)」      → {冯沁苑, 买辣椒也用券}   括号里常是原唱名
      「周杰伦 / 杨瑞代」           → {周杰伦, 杨瑞代}
      「BEYOND」vs「Beyond」        → 归一化后都是 beyond
      「周深」/「周杰伦」            → 各自独立，不做子串误判
    分隔符覆盖中英文括号、斜杠、逗号、连字符、&、feat. 等常见写法。

    ⚠️ 旧实现把分隔符替换成空格后**直接 norm_text**，而 norm_text 会把空白
    一起删掉，`.split()` 永远只得到一个词元 —— 「周杰伦 / 杨瑞代」变成
    「周杰伦杨瑞代」，多歌手字段一条都匹配不上。现在按分隔符**先切再归一**。
    """
    return {norm_text(t) for t in _SINGER_SPLIT_RE.split(singer or "")
            if norm_text(t)}


# 音源元数据里的「翻唱」标记。出现这些词时，singer 字段填的是**翻唱者**而不是
# 原唱，而平台给的歌词时轴通常仍来自原唱（实测网易云搜「流年 陈慧娴」，
# 最佳候选 singer='王菲'——王菲翻唱版——但歌词是陈慧娴原词「爱上一个天使的缺点」）。
# 这种情况下拿 singer 做否决会**误伤正确结果**，只能放行。
_COVER_MARK = re.compile(r"翻唱|cover|covers|covered|remix|live|伴奏|instrumental|cover\s*by",
                         re.I)


# 中英文艺名对照：LRCLIB 等海外源的 singer 字段常写英文名（Jay Chou / Eason
# Chan / G.E.M.），而播放器给的是中文名。只靠词元包含会判成「不是同一人」，
# 于是退化成纯歌名匹配，同名不同版本（Live/翻唱/伴奏）就会被错选，时间轴
# 跟着错。这张表只收录高频、且艺名唯一的名人，宁少勿滥；未收录的仍走原来的
# 词元匹配，不会因为「查不到别名」而误配。
_ARTIST_ALIASES = {
    "周杰伦": ("jay chou", "jay"),
    "陈奕迅": ("eason chan", "eason"),
    "林俊杰": ("jj lin", "jj"),
    "孙燕姿": ("stefanie sun", "sun yanzi"),
    "梁静茹": ("fish leong", "leong"),
    "邓紫棋": ("g.e.m.", "gem", "tang tsz kei"),
    "王力宏": ("leehom wang", "leehom"),
    "蔡依林": ("jolin tsai", "jolin"),
    "五月天": ("mayday",),
    "张学友": ("jacky cheung",),
    "刘若英": ("rene liu",),
    "莫文蔚": ("karen mok",),
    "许嵩": ("vae", "xu song"),
    "薛之谦": ("joker xue", "xue zhiqian"),
    "李荣浩": ("li ronghao",),
    "田馥甄": ("hebe tien", "hebe"),
    "张惠妹": ("a-mei", "amei", "chang hui-mei"),
    "陶喆": ("david tao",),
    "萧敬腾": ("jam hsiao",),
    "杨丞琳": ("rainie yang",),
    "光良": ("michael wong",),
    "张韶涵": ("angela chang",),
    "潘玮柏": ("wilber pan",),
    "汪峰": ("wang feng",),
    "毛不易": ("mao buyi",),
    "周深": ("zhou shen", "charlie zhou"),
    "华晨宇": ("hua chenyu",),
    "张杰": ("jason zhang",),
    "李宇春": ("chris lee",),
    "汪苏泷": ("silence wang",),
}

_match_log_key = (None, 0.0)   # 「歌手全都不匹配」日志节流：(歌手, 时刻)

# 候选标题里自带「原唱：周杰伦」这类归属说明。各源把翻唱条目的 singer 填成
# 翻唱者，歌名里却老老实实写着原唱；不把它算进来，正确那份就会被判成错配，
# 整首歌退回「只按歌名猜」，同名不同版的时间轴跟着错。
_ORIG_HINT_RE = re.compile(
    r"原唱者?[:：]\s*([^)）\]】,，/|]+)", re.I)


def _original_artist_hint(name: str) -> str:
    """从候选标题里取「原唱：X」的 X；没有则空串。"""
    m = _ORIG_HINT_RE.search(name or "")
    return (m.group(1).strip() if m else "")


def _alias_forms(name: str) -> set:
    """一个歌手名的等价写法集合（原名 + 表里的中/英艺名）。"""
    base = norm_text(name)
    out = {base} if base else set()
    if not base:
        return out
    for key, alts in _ARTIST_ALIASES.items():
        k = norm_text(key)
        if base == k or (len(k) >= 2 and (k in base or base in k)):
            out.add(k)
            out.update(norm_text(a) for a in alts if norm_text(a))
    return out


def _singer_matches(artist_c: str, singer: str) -> bool:
    """候选歌手与目标歌手是否算同一人（含艺名/原唱名/大小写差异）。

    判定用**双向词元命中**而不是单向 `in`：原实现是
    `norm_a in norm_text(singer)`，「杨千嬅」遇到「杨千嬅(电影《...》主题曲)」
    能过，但遇到歌手名恰好互为前缀（「周杰伦」vs「周深杰」）就会误判为同一人。
    整词命中 + 括号内别名覆盖，才是能站得住的相关性判定。

    ⚠️ 带「翻唱/cover/live/伴奏」标记的一律**直接放行**：这类条目的 singer 是
    翻唱者而非原唱，用它否决会把**正确的歌词**误判成错配（网易云「流年」实测）。
    宁可放过，不可错杀——否决机制的代价是砍掉本来正确的候选。
    """
    if not norm_text(artist_c) or not norm_text(singer):
        return False
    if _COVER_MARK.search(singer or ""):
        return True                      # 翻唱条目：歌手字段不可信，放行
    norm_a = norm_text(artist_c)
    norm_s = norm_text(singer)
    if norm_a == norm_s or norm_a in norm_s or norm_s in norm_a:
        return True
    # 任一歌手词元整词命中即算同一人（覆盖「冯沁苑(买辣椒也用券)」这类写法）
    a = norm_text(artist_c)
    if any(t == a or a in t or t in a for t in _singer_tokens(singer)):
        return True
    # 中英文艺名对照：「周杰伦」↔「Jay Chou」。海外源写英文名时，只靠词元
    # 包含永远判不出来，会退化成纯歌名匹配并可能选中同名 Live/翻唱版。
    return bool(_alias_forms(artist_c) & _alias_forms(singer))


def _match_candidates(cands, title_c, artist_c="", duration=0.0, vtags=None):
    """搜索结果**择优 + 否决**：只保留歌名匹配且歌手对得上的候选，最多 3 个。

    ⚠️ 旧实现只按 (歌名+歌手, 歌名) 排序后取前 3，**从不否决**明显不匹配的候选。
    于是同名歌场景下会稳定翻车——实测「无所谓 / 杨千嬅」三个源的前 3 名
    分别是杨坤、蔡健雅、方大同（没有一条是杨千嬅），程序照单全收；更糟的是
    错配结果往往带逐字时间轴，score_lyrics 给它 +30，反而会**击败正确的歌词**。
    用户听杨千嬅，屏幕滚的是杨坤的词。

    现在的策略：
      1. 歌手对不上 → 直接淘汰（除非**全都不对**，那退而求其次只按歌名挑，
         宁可拿同名歌的歌词也不要没有——这是权衡后的选择，会打日志）；
      2. 歌手对得上 → 按「都匹配 > 仅歌名」排序取前 3；
      3. 歌名带后缀（「童话 (温柔女声版)」）且目标里没有该后缀 → 降权但不淘汰。

    ⚠️ 版本一致度排在「歌名完全相等」**之前**（2026-11-26 新增）：
    「歌名完全相等」这条老规则会把**录音室版**顶到 Live 版前面——两者歌名都是
    《最后一页》，录音室版又带 KRC 逐字，于是稳稳赢过正确的 Live 版：
    整首走字错位，且歌词在 210.4s 就结束（歌还没放完），面板里只剩三行。
    现在先按版本分组（Live / 无标记 / 明确另一版），同组内再比时长接近度。
    """
    cands = cands or []
    norm_t, norm_a = norm_text(title_c), norm_text(artist_c)
    vtags = vtags or set()

    def name_ok(it):
        n = norm_text(it.get("name"))
        return bool(n) and (n == norm_t or norm_t in n or n in norm_t)

    def singer_ok(it):
        # 「原唱：周杰伦」写进歌名的翻唱条目也算对得上：词大概率就是原词，
        # 而它的 singer 字段只是翻唱者。不认这一条，正确候选会被整批淘汰。
        if _singer_matches(artist_c, it.get("singer") or ""):
            return True
        return _singer_matches(artist_c, _original_artist_hint(it.get("name") or ""))

    def rank(it):
        # 版本一致度优先：Live 版 / 录音室版同名时靠它区分。
        # group 越小越好，但外层是 reverse=True 排序，所以取负号；
        # pick() 已经先把「明确另一版」的过滤掉了，这里只兜住全组都是
        # 另一种版本时的相对次序（例如整批都是钢琴版）。
        return (-_version_group(vtags, it.get("name")),
                version_fit(vtags, duration, it.get("name"), it.get("duration")),
                norm_text(it.get("name")) == norm_t)

    def pick(pool):
        """按版本分组挑：明显是另一种版本的（伴奏 / DJ / 翻唱）先出局。"""
        if not pool:
            return []
        best_group = min(_version_group(vtags, it.get("name")) for it in pool)
        if best_group < 2:
            pool = [it for it in pool
                    if _version_group(vtags, it.get("name")) <= best_group]
        return sorted(pool, key=rank, reverse=True)[:3]

    # 歌手确实对得上的先留着
    keep = [it for it in cands if name_ok(it) and singer_ok(it)]
    rest = [it for it in cands if not (name_ok(it) and singer_ok(it))]

    if keep:
        return pick(keep)

    # 全都不匹配：只要有歌名能对上的就退而求其次（同名歌也算命中用户意图）
    loose = [it for it in rest if name_ok(it)]
    if loose and norm_a:
        # 同一次加载里 QQ / 网易云各算一遍候选，同一句会连打两条；30 秒内
        # 同一歌手只记一次，日志里保留证据但不重复刷屏。
        global _match_log_key
        now_t = time.time()
        if _match_log_key[0] != artist_c or now_t - _match_log_key[1] > 30.0:
            _match_log_key = (artist_c, now_t)
            _seen = ", ".join(
                repr(it.get("singer") or "") for it in loose[:4])
            log("match: no candidate singer matches %r (候选=%s), "
                "falling back to title-only" % (artist_c, _seen))
    return pick(loose)


# ======================================================================
# 多源并行抓取：把「顺序轮询」改成「同时竞速」
# ======================================================================
# 旧实现按 QQ -> 网易云 -> 酷狗 -> LRCLIB 一个个试，耗时是各源之和；实测 LRCLIB
# 最坏要 12s+（国内网络访问 lrclib.net 不稳），用户点开一首歌要干等十几秒。
# 现在四个源同时开跑，谁先到、分高就用谁：正常歌曲 ≈ 第一个满配源返回的时间
# （实测 250~400ms），最坏也不超过单源上限。
_FETCH_TIMEOUT = {"qq": 4.0, "netease": 4.0, "kugou": 4.0, "lrclib": 6.0}
_FETCH_DOMESTIC_BUDGET = 1.8   # 等国内三源的硬上限（实测它们都 <400ms 到齐）
_FETCH_BUDGET = 4.0            # 整条链路总预算（国内源满配路径）
_FETCH_LRCLIB_BUDGET = 18.0    # 等 LRCLIB 兜底的专用窗口。实测（2026-11-11）：
                               # lrclib 走 Cloudflare，存在「握手成功但数据被
                               # 黑洞/慢速滴流」的坏路径，好路径也要 3~14s 才
                               # 回完；旧的 4s 总预算让欧美歌整首「无歌词」。
_FETCH_FULLMATCH_GRACE = 0.3   # 拿到满配后再多宽限 0.3s：稍慢但更优的同级源还有机会翻盘

# ---- 源健康记忆（国内外网络自适应） ----
# 背景：用户在国外/换网时，国内三源可能慢到永远赶不上 1.8s 预算，甚至整个不可达；
# lrclib 在国内也可能整段不通。没有记忆的话，每首歌都照样白烧预算、白发请求。
# 连续失败 N 次的源进入冷却：超时减半（快速失败不拖竞速），且当国内源集体冷却时
# 把国内预算也收窄——让「真的还有源能出结果」成为主要路径，而不是每首都陪跑。
_SOURCE_HEALTH = {}                     # src -> {"fail": int, "cool_until": ts}
_SOURCE_HEALTH_LOCK = threading.Lock()
_SOURCE_COOL_STREAK = 3                 # 连续失败这么多次进入冷却
_SOURCE_COOL_TTL = 600.0                # 冷却有效期（秒），过后恢复全速试探
_SOURCE_COOL_TIMEOUT = 1.5              # 冷却期内的单请求超时（秒）
_DOMESTIC_BUDGET_FEW_COOL = 0.9         # 国内源只剩 1 个没冷却时的预算


def _source_in_cooldown(src: str) -> bool:
    with _SOURCE_HEALTH_LOCK:
        h = _SOURCE_HEALTH.get(src)
        return bool(h and h["fail"] >= _SOURCE_COOL_STREAK
                    and time.time() < h["cool_until"])


def _source_cooling_count(srcs) -> int:
    return sum(1 for s in srcs if _source_in_cooldown(s))


def _source_mark(src: str, ok: bool):
    with _SOURCE_HEALTH_LOCK:
        h = _SOURCE_HEALTH.setdefault(src, {"fail": 0, "cool_until": 0.0})
        if ok:
            h["fail"] = 0
            h["cool_until"] = 0.0
        else:
            h["fail"] += 1
            if h["fail"] >= _SOURCE_COOL_STREAK:
                now_t = time.time()
                # 只在「进入冷却」这一刻记一条。旧实现每次失败都记，lrclib
                # 不通时日志里 12 条一样的「连续失败 N 次，冷却 600 秒」，
                # 完全盖住了同期真正有用的信息。
                newly_cooling = now_t >= h["cool_until"]
                h["cool_until"] = now_t + _SOURCE_COOL_TTL
                if newly_cooling:
                    log("源健康: %s 连续失败 %d 次，冷却 %.0f 秒（超时减半、预算收窄）"
                        % (src, h["fail"], _SOURCE_COOL_TTL))


def _fetch_source(src: str, query: str, title_c: str, artist_c: str,
                  duration: float = 0.0, vtags=None):
    """单个来源的候选抓取（在并行线程里跑）；失败 / 无结果返回 None

    duration / vtags 传入后，候选排序会按「版本标记 + 时长」挑，
    避免同名不同版本（Live 版 vs 录音室版）抢到前面。
    """
    to = _FETCH_TIMEOUT.get(src, 6.0)
    if _source_in_cooldown(src):
        to = min(to, _SOURCE_COOL_TIMEOUT)
    cand = None
    if src == "qq":
        for it in _match_candidates(fetch_qq_search(query, timeout=to), title_c,
                                    artist_c, duration=duration, vtags=vtags):
            lyr, tr = fetch_qq_lyric(it["mid"], timeout=to) if it["mid"] else (None, "")
            pl, pw = parse_lrc(lyr) if lyr else ([], {})
            if pl:
                cover = None
                if it["albummid"]:
                    cover = ("https://y.gtimg.cn/music/photo_new/"
                             "T002R500x500M000%s.jpg" % it["albummid"])
                cand = {"lines": pl, "words": pw,
                        "trans": parse_trans(tr) if tr else [], "cover": cover,
                        "singer": it.get("singer") or "",
                        "name": it.get("name") or "",
                        "cand_duration": it.get("duration") or 0.0}
                break
    elif src == "kugou":
        # 酷狗 KRC 自带逐字时间轴（借鉴 Lyricify 的酷狗源）
        for it in _match_candidates(fetch_kugou_search(query, timeout=to), title_c,
                                    artist_c, duration=duration, vtags=vtags):
            pl, pw, pt = fetch_kugou_lyric(it["name"], it["duration"], it["hash"], timeout=to)
            if pl:
                cand = {"lines": pl, "words": pw, "trans": pt, "cover": None,
                        "singer": it.get("singer") or "",
                        "name": it.get("name") or "",
                        "cand_duration": it.get("duration") or 0.0}
                break
    elif src == "netease":
        for it in _match_candidates(fetch_netease_search(query, timeout=to), title_c,
                                    artist_c, duration=duration, vtags=vtags):
            pl, pw, pt, pr = (fetch_netease_lyric_full(it["id"], timeout=to) if it["id"]
                              else ([], {}, [], []))
            if pl:
                cand = {"lines": pl, "words": pw, "trans": pt, "roma": pr,
                        "cover": it["pic_url"] or None,
                        "singer": it.get("singer") or "",
                        "name": it.get("name") or "",
                        "cand_duration": it.get("duration") or 0.0}
                break
    else:                                   # lrclib：候选里挑质量分最高的一个
        best = None
        for c in fetch_lrclib_candidates(title_c, artist_c, timeout=to):
            # 与实际播放时长 / 版本对不上的条目直接出局（同名不同版本），其余按质量分比
            fit = version_fit(vtags, duration, c.get("name"), c.get("duration"))
            if fit < 0:
                continue
            sc = score_lyrics(c["lines"], c["words"], c["trans"],
                              duration or c["duration"])
            if best is None or sc > best[0]:
                best = (sc, c)
        if best is not None:
            cand = {"lines": best[1]["lines"], "words": best[1]["words"],
                    "trans": best[1]["trans"], "cover": None,
                    "duration": best[1]["duration"],
                    "cand_duration": best[1]["duration"],
                    "name": best[1].get("name") or "",
                    "singer": artist_c}          # lrclib 按歌名+歌手精确查，视为同一人
    return cand


def _gather_sources(query, title_c, artist_c, duration, prefer_netease=None, vtags=None):
    """并行询问所有来源，边到边择优，返回 (lines, words, trans, cover, used_src,
    by_src, singer_ok, network_down)

    - 谁先到不一定用谁：按 score_lyrics 打分择优，同分时按来源优先级（QQ 优先 /
      正在用网易云播放则网易云优先）。
    - 拿到「逐字 + 翻译」满配后只再宽限 _FETCH_FULLMATCH_GRACE 秒：既不像旧版那样
      傻等最慢的源，也不至于因为「谁先到」就丢掉稍慢但更优的同级结果。
    - LRCLIB 很慢，只在「没结果或缺逐字」时才等它，且卡死在 _FETCH_BUDGET 内。
    - network_down（2026-11-14 新增）：多源网络级失败（超时/DNS/连接被掐）且无任何
      源给出候选时置 True，UI 据此区分「没网」和「没词」，占位文案与重试节奏都不同。
      prefer_netease 参数已废弃（源优先级固定网易云第一），仅为兼容旧签名保留。
    - vtags / duration（2026-11-26 新增）：目标曲目的版本标记与实际时长，
      用来在多源竞速时认出「同名不同版本」，避免录音室版凭逐字加分反超 Live 版。
    """
    import queue as _queue

    # 源优先级固定网易云第一。实测基准（2026-11-11，本机，各 3 采样）：
    #   网易云  中文 0.20+0.09s / 欧美 0.22+0.09s，3/3 全命中；weapi 通道
    #           0.4s 内给「正文 + 逐字 YRC + 翻译」满配；
    #   酷狗    0.32 / 0.44s，3/3；
    #   QQ      中文 0.47s 可用，但欧美歌 0.12s 搜到却 0/3 拿不到歌词；
    #   lrclib  13~17s，仅 1/3 命中（本机到 Cloudflare 不稳定）。
    # rank 只用于「分数完全同分」时的排序，不改变并行竞速——所以固定网易云
    # 优先不会有副作用，只在同分时选质量更好的那份。
    order = ("netease", "qq", "kugou")
    srcs = order + ("lrclib",)
    rank = dict((s, i) for i, s in enumerate(order))
    rank["lrclib"] = len(order)
    t0 = time.time()
    q = _queue.Queue()
    # 源健康 → 预算自适应：国内源集体冷却（国外网络/运营商故障）时收窄等待窗口，
    # 别让每首歌都白等 1.8s 才进 lrclib 窗口；lrclib 冷却时同理缩短兜底窗口。
    domestic_budget = _FETCH_DOMESTIC_BUDGET
    if _source_cooling_count(order) >= len(order) - 1:
        domestic_budget = min(domestic_budget, _DOMESTIC_BUDGET_FEW_COOL)

    # 网络级失败计数：worker 把异常类别放进队列，收工时统计
    _NET_ERR_RE = re.compile(
        r"URLError|timed?\s?out|timeout|getaddrinfo|Temporary failure|"
        r"Name or service not known|Connection|RemoteDisconnected|"
        r"BadStatusLine|SSLError|EOFError|ConnectionReset|ConnectionAborted|"
        r"socket\.gaierror|OSError|IncompleteRead|ProtocolError", re.I)
    src_errors = {}                        # src -> 异常摘要（仅网络级失败才记）

    def worker(src):
        try:
            cand = _fetch_source(src, query, title_c, artist_c,
                                 duration=duration, vtags=vtags)
            _source_mark(src, cand is not None)
        except Exception as ex:
            log(src + " lyric failed: " + traceback.format_exc())
            _source_mark(src, False)
            cand = None
            src_errors[src] = "%s: %s" % (type(ex).__name__, ex)
        q.put((src, cand))

    for s in srcs:
        threading.Thread(target=worker, args=(s,), daemon=True).start()

    by_src = {}
    lines, words, trans, cover = [], {}, [], None
    roma = []                                 # 罗马音（网易云 romalrc），仅胜出候选有效
    best_key, used_src = None, None
    used_singer = ""                          # 胜出候选的歌手名（判断错配用）

    def take(src, cand):
        """按质量分择优；返回是否已拿到「逐字 + 翻译」满配

        同分时的备用比较（score_lyrics 对行数的加分封顶在 25，超过就分不出高下）：
        逐字覆盖的行数多 > 翻译条数多 > 正文行数多 > 来源优先级靠前。
        不这么排的话，一个「35 行但逐字齐全」的结果会被「45 行、逐字更全」的挤掉。

        artist_c/cand["singer"] 一起传进 score_lyrics：多源竞速时，即使某个源
        自己的 _match_candidates 放行了不匹配项，这一层也会把它重罚掉。
        """
        nonlocal lines, words, trans, cover, roma, best_key, used_src, used_singer
        if not cand or not cand.get("lines"):
            return False
        # 期望时长用「实际播放时长」；播放器没给时长时才退回候选自身的时长。
        # ⚠️ 不能用候选自己的 duration：那是**这条候选自己**的版本时长，
        # 拿它跟自己的末行比永远「严丝合缝」，错版本就永远发现不了。
        expect_dur = duration or cand.get("cand_duration") or 0.0
        sc = score_lyrics(cand["lines"], cand["words"], cand["trans"],
                          expect_dur,
                          artist_c, cand.get("singer") or "", title_c)
        # 版本一致度也计入分数：录音室版往往带逐字（+30），Live 版可能只有行级，
        # 光看质量分会选错版本（整首走字错位，歌词还提前结束）。
        sc += version_fit(vtags, duration, cand.get("name") or "",
                          cand.get("cand_duration") or 0.0)
        # 版本匹配引擎（移植自 Lyricify-Lyrics-Helper，Apache-2.0）：标题/歌手/时长
        # 多维加权归一分。做成**有界微调**（±9），只在质量分接近时把「更可能是同一
        # 版本」的候选推上去，不推翻上面的时长对应(corr)与逐字判据。
        try:
            import lyrics.match as _vm_mod
            _vm = _vm_mod.compare(title_c, artist_c, duration * 1000.0,
                                  cand.get("name") or "", cand.get("singer") or "",
                                  (cand.get("cand_duration") or 0.0) * 1000.0)
            if _vm is not None:
                sc += int(round((_vm - 4.0) * 3))
        except Exception:
            pass
        # 自动切换：能对上实际时长的候选，永远排在「对不上」的前面。
        # 这是无声的——用户看不到任何下拉，取错版本时它自己换到对的那份。
        corr = 1 if corresponds(cand["lines"], expect_dur) else 0
        # 变速版否决（2026-12-02）：歌词文件自带标题写着「1.2x版 / 女声版 / DJ版」
        # 而播放的是普通版 —— 时长只差 17s 会混过 corresponds，但每一行都按比例
        # 提前，±offset 救不回来。这类候选绝不能拿 corr=1 去压过正常版本。
        _hdr = header_title(cand["lines"])
        if corr and title_c and _hdr and _lyric_match.speed_conflict(_hdr, title_c):
            corr = 0
            log("歌词候选剔除：%s 的自带标题「%s」是变速/变调版，与《%s》不是同一版"
                % (src, _hdr, title_c))
        key = (corr, sc, len(cand["words"] or {}), len(cand["trans"] or []),
               len(cand["lines"]), -rank.get(src, len(order) + 1))
        if best_key is None or key > best_key:
            # 内部日志（不弹给用户）：记录「对不上 → 自动换成对得上」的发生。
            # 用户要求不明说，所以只在日志里留痕，方便事后核对确实切换过。
            if (corr == 1 and expect_dur > 0 and best_key is not None
                    and best_key[0] == 0):
                log("歌词自动切换：改用对得上时长(%.0fs)的 %s，弃用 %s"
                    % (expect_dur, src, used_src))
            best_key, used_src = key, src
            lines, words, trans = cand["lines"], cand["words"], cand["trans"]
            cover = cand.get("cover") or cover
            roma = cand.get("roma") or []
            used_singer = cand.get("singer") or ""
        # 提前收工的「逐字+翻译满配」宽限，只在**对得上时长**时才触发：
        # 对不上的短版本哪怕逐字+翻译齐全，也不能据此关掉等待、把稍慢到达
        # 的正确版本挤掉（否则自动切换形同虚设——正确版本还没到就收工了）。
        return bool(words and trans and corr == 1)

    try:
        # 第一轮：等国内三源。三源同时跑，正常 <700ms 到齐；_FETCH_DOMESTIC_BUDGET 只是防挂死。
        # 中途若已拿到「逐字 + 翻译」满配，就只再宽限一小会等更好的同级结果，然后收工。
        deadline = t0 + domestic_budget
        grace_until = 0.0
        domestic_got = 0
        while domestic_got < len(order):
            stop_at = min(deadline, grace_until) if grace_until else deadline
            left = stop_at - time.time()
            if left <= 0:
                if not grace_until:
                    log("fetch: domestic budget exhausted (%d/%d arrived)"
                        % (domestic_got, len(order)))
                break
            try:
                src, cand = q.get(timeout=left)
            except _queue.Empty:
                break
            by_src[src] = cand
            # 只数国内源：LRCLIB 有时回得比国内源还快，若把它也计进配额，
            # 就会提前停止等待某个国内源（实测会把更优结果漏掉）。
            if src in order:
                domestic_got += 1
            if take(src, cand) and not grace_until:
                grace_until = time.time() + _FETCH_FULLMATCH_GRACE

        # 第二轮：没结果 / 缺逐字时，才等 LRCLIB 兜底。循环收队列直到拿到
        # lrclib 或窗口关闭——窗口放宽（_FETCH_LRCLIB_BUDGET）后，国内源
        # 迟到的结果可能先插队，只 get 一次会把 lrclib 的结果永远丢掉。
        # ⚠️ 已有正文（只缺逐字）时必须沿用短窗口 _FETCH_BUDGET：否则网易云
        # 0.4s 就拿到正文+翻译的歌，也要等满 18s 才上屏（2026-11-11 实测：
        # Welcome to Wonderland 网易云行级歌词齐全，但老接口没有逐字）。
        if (not lines or not words) and "lrclib" not in by_src:
            wait_until = t0 + (_FETCH_BUDGET if lines else _FETCH_LRCLIB_BUDGET)
            while "lrclib" not in by_src:
                left = wait_until - time.time()
                if left <= 0:
                    break
                try:
                    src, cand = q.get(timeout=left)
                except _queue.Empty:
                    break
                by_src[src] = cand
                # 已有正文时，只接受能补上逐字的候选（含迟到的国内源结果）
                if cand and cand.get("lines") and (not lines or cand.get("words")):
                    take(src, cand)
    except Exception:
        log("parallel fetch failed: " + traceback.format_exc())
    # ---- 错配判定：宁可漏报也不误报 ----
    # 单看音源的 singer 字段**不可靠**：平台常把翻唱者填进 singer 却不带任何标记
    # （实测网易云搜「流年 陈慧娴」，netease/qq 两个源的最佳候选 singer 都是
    #  「王菲」——王菲翻唱版——可歌词是陈慧娴原词「爱上一个天使的缺点」，
    #  两个源返回同一份词，说明这是同一首歌的不同发行，不是匹配错）。
    # 因此加一道**歌词内容交叉验证**：多源歌词正文高度一致时，说明大家都在提供
    # 同一首歌（哪怕元数据歌手写得不同），此时不判错配。
    # 只有「多源判不匹配 **且** 各源歌词内容互不相同」时，才认定为真错配。
    singer_ok = (not lines) or (not artist_c)
    if lines and artist_c:
        votes_bad = votes_good = 0
        fingerprints = []
        for _s, _c in (by_src or {}).items():
            if not (_c and _c.get("lines") and _s != "lrclib"):
                continue
            sg = _c.get("singer") or ""
            # 歌名里写了「原唱：X」时也算一方证据（翻唱条目的 singer 不可信）
            if sg or _c.get("name"):
                if (_singer_matches(artist_c, sg)
                        or _singer_matches(artist_c,
                                           _original_artist_hint(_c.get("name") or ""))):
                    votes_good += 1
                else:
                    votes_bad += 1
            # 取开头若干字当指纹。**必须拼成整串再比**：不同源的断句粒度不一样
            # （QQ 会把「上帝在云端」「只眨了一眨眼」并成一行，网易云分开），
            # 逐行比对会把同一份词判成不同，得用拼接后的连续文本。
            fingerprints.append("".join(
                norm_text(txt) for _tt, txt in (_c["lines"][:8]))[:60])
        # 用「互为前缀」而非严格相等：各源收录的行数不同（同一首歌有的多一句导语），
        # 截断长度可能差几个字。取较短的前缀比较，能容下这种无害差异。
        same_lyrics = False
        if len(fingerprints) >= 2:
            shortest = min(fingerprints, key=len)
            same_lyrics = all(f.startswith(shortest[:40]) for f in fingerprints)
        singer_ok = same_lyrics or not (votes_bad >= 2 and votes_bad > votes_good)
        if not singer_ok:
            log("singer mismatch: %r vs %r (bad=%d good=%d same_lyrics=%s)"
                % (artist_c, used_singer, votes_bad, votes_good, same_lyrics))
    # ---- 网络不可用判定：区分「没网」和「没词」 ----
    # ≥2 个源因网络级异常失败、且没有任何源给出候选，才认定为网络不可用——
    # 只有一个源超时（lrclib 慢是常态）不算。UI 据此区分占位文案与重试节奏。
    net_fails = {s: e for s, e in src_errors.items() if _NET_ERR_RE.search(e or "")}
    network_down = (not lines) and len(net_fails) >= 2 \
        and not any(c and c.get("lines") for c in by_src.values())
    if network_down:
        log("网络不可用判定: %d 源网络级失败且无候选（%s）"
            % (len(net_fails), " | ".join("%s %s" % kv for kv in net_fails.items())))
    return lines, words, trans, cover, used_src, by_src, singer_ok, network_down, roma


def search_lyrics_candidates(title: str, artist: str, duration: float = 0.0,
                             prefer_netease: bool = False):
    """手动搜索：不读缓存，直接问各源，返回可预览的候选表。

    与 ``fetch_lyrics`` 的区别是它只负责「找」，不替用户做最终选择；
    候选里带前几行预览和来源/逐字/翻译标记，供对话框展示。
    """
    title_c, artist_c = clean_query_text(title), clean_query_text(artist)
    result = {"title": title_c, "artist": artist_c, "duration": float(duration or 0),
              "cands": [], "by_src": {}, "lines": [], "used_src": "",
              "network_down": False}
    if not title_c:
        return result
    query = "%s %s" % (title_c, artist_c) if artist_c else title_c
    vtags = version_tags(title or "")
    (lines, _words, _trans, _cover, used_src, by_src,
     _singer_ok, network_down, _roma) = _gather_sources(
        query, title_c, artist_c, duration, prefer_netease, vtags=vtags)
    cands = build_candidates(by_src, duration, artist_c)
    for c in cands:
        raw = (by_src or {}).get(c.get("src")) or {}
        # 预览也先清洗：酷狗等源的首行常是「歌名 - 歌手 (英文名)」，
        # 直接拿原始行会让人误以为候选第一句就是标题。
        pl, _pw, _pt = clean_lyrics(raw.get("lines") or [], raw.get("words"),
                                    raw.get("trans"), singer=artist_c)
        c["preview"] = [str(txt) for _t, txt in pl[:8]]
        c["preview_rows"] = [[float(t), str(txt)] for t, txt in pl[:12]]
        c["auto"] = bool(used_src and c.get("src") == used_src)
    cands.sort(key=lambda c: (not c.get("auto"), -float(c.get("score") or 0.0),
                              not c.get("words"), not c.get("trans")))
    result.update(cands=cands, by_src=by_src, lines=lines or [],
                  used_src=used_src or "", network_down=bool(network_down))
    return result


def fetch_lyrics(title: str, artist: str, prefer_netease: bool = False,
                 duration: float = 0.0, strict_artist: bool = False,
                 prefer_src: str = "", prefer_cand=None):
    """带缓存的歌词抓取，返回 (lines, words, cover_url, trans, singer_ok,
    network_down, roma, candidates)

    candidates（v3.0 新增）：各源候选表，见 :func:`build_candidates`。
    界面据此列出「这首歌有哪几个版本」，用户选定后通过 ``prefer_cand``
    按指纹精确取回。老调用方只解前 7 个值不受影响。

    lines=[[t, 文本]...]；words={行号: [[t, dur, 词块]...]}（逐字数据存在时）
    trans=[[t, 翻译/音译]...]（QQ trans / 网易云 tlyric / 酷狗 KRC [language:]）
    network_down（2026-11-14 新增）：True = 多源网络级失败且无候选（区别于真没词）。
    来源：QQ音乐 / 网易云 / 酷狗（正在用网易云播放时优先）+ LRCLIB 兜底

    singer_ok（2026-10-03 新增，**向后兼容**：老调用方只解前 4 个值不受影响）：
      True  = 歌词就是当前歌手这一版；
      False = 所有源都没找到该歌手的版本，退而求其次用了同名歌的歌词，
              界面应标注「歌手不符疑似」并允许用户强制重取。
    strict_artist=True 时不接受错配：宁可返回空（界面显示「暂无歌词」），
        供「强制只取该歌手版本」的手动重试使用。

    借鉴 Lyricify 的智能匹配引擎：每个源都先算质量分再择优（有逐字 > 有翻译 > 行数多），
    四个源并行竞速，拿到「逐字 + 翻译」的满配结果立即收工。
    """
    title_c, artist_c = clean_query_text(title), clean_query_text(artist)
    # 缓存键带版本标记：Live 版和录音室版各存各的，别互相顶替
    key = lyric_cache_key(title or "", artist or "")
    cp = _cache_path(key)
    # 版本标记取自**原始歌名**：clean_query_text 会把 "(Live)" 抹掉，
    # 版本信息必须在清洗前提取，否则同名不同版本会共用一份缓存。
    vtags = version_tags(title or "")
    stale = None    # 缓存被判「时长不符」时留一份兜底：联网也拿不到词时用它顶
    # strict_artist（用户手动「只要这一版」）必须绕过缓存：缓存里存的正是
    # 那个错配结果，不绕开的话重试多少次都是同一份错的。
    if os.path.exists(cp) and not strict_artist and not prefer_src \
            and not prefer_cand:
        try:
            with open(cp, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data.get("v") == 4:
                _cached = data.get("lines") or []
                _chdr = header_title(_cached)
                if cache_timeline_broken(_cached, duration):
                    # 缓存里的时间轴只覆盖了整首的片段 —— 这是别的版本留下的
                    # 坏结果，继续用会一直「越唱越不对」。丢掉，走网络重取。
                    # 但先把这份留下来：网络全挂时（实测 lrclib 直连/换 IP 全
                    # SSL 握手超时）宁可先显示这份，也别让整首歌停在占位文案。
                    try:
                        _sc, _sw, _st = clean_lyrics(
                            _cached,
                            {int(k): v for k, v in (data.get("words") or {}).items()},
                            data.get("trans") or [], singer=artist_c)
                        stale = {"lines": _sc, "words": _sw, "trans": _st,
                                 "cover": data.get("cover") or None,
                                 "sk": data.get("sk", True) is not False,
                                 "roma": clean_lyrics_trans_only(data.get("roma") or []),
                                 "cands": data.get("cands") or []}
                    except Exception:
                        stale = None
                    try:
                        _last = max(float(r[0]) for r in _cached)
                    except (TypeError, ValueError, IndexError):
                        _last = 0.0
                    log("歌词缓存时间轴与曲目时长不符（末行 %.1fs / 时长 %.1fs），"
                        "丢弃重取：%s - %s"
                        % (_last, float(duration or 0.0), title_c, artist_c))
                elif (_chdr and title
                      and _lyric_match.speed_conflict(_chdr, title)):
                    # 缓存里存的是变速版（1.2x / 女声 / DJ）的词：时长差 17s 骗过
                    # 末行判据，但每行都按比例提前，重取才有机会换到正常版。
                    log("歌词缓存是变速版本「%s」，与《%s》不同版，丢弃重取"
                        % (_chdr, title_c))
                else:
                    w = data.get("words") or {}
                    cl, cw, ct = clean_lyrics(data.get("lines") or [],
                                              {int(k): v for k, v in w.items()},
                                              data.get("trans") or [],
                                              singer=artist_c)
                    cr = clean_lyrics_trans_only(data.get("roma") or [])
                    # 老缓存没有 sk 字段：按「有词就算对」兼容，不误报错配
                    return (cl, cw, data.get("cover") or None, ct,
                            data.get("sk", True) is not False, False, cr,
                            data.get("cands") or [])
            elif isinstance(data, dict):
                cl, cw, ct = clean_lyrics(data.get("lines") or [], {}, [],
                                          singer=artist_c)
                return cl, cw, data.get("cover") or None, ct, True, False, [], []
            elif isinstance(data, list):
                cl, cw, ct = clean_lyrics(data, {}, [], singer=artist_c)
                return cl, cw, None, ct, True, False, [], []
        except Exception:
            pass
    query = "%s %s" % (title_c, artist_c) if artist_c else title_c
    (lines, words, trans, cover_url, used_src, by_src,
     singer_ok, network_down, roma) = _gather_sources(
        query, title_c, artist_c, duration, prefer_netease, vtags=vtags)
    forced = False
    if prefer_src:
        # 用户手动指定的源优先于自动评分：自动匹配再聪明也判不出
        # 「这首歌我听的是哪个版本」，这种只能由人挑。
        c = (by_src or {}).get(prefer_src) or {}
        if c.get("lines"):
            lines = c["lines"]
            words = c.get("words") or {}
            trans = c.get("trans") or []
            roma = c.get("roma") or roma
            cover_url = cover_url or c.get("cover")
            singer_ok = bool(c.get("singer_ok", singer_ok))
            used_src = prefer_src
            forced = True
        else:
            log("指定的歌词源 %s 没拿到结果，回退自动匹配：%s - %s"
                % (prefer_src, title_c, artist_c))
    cands = build_candidates(by_src, duration, artist_c)
    if prefer_cand:
        # 用户从候选列表里点定的那一份：按指纹精确取回，完全绕过评分。
        # 评分再聪明也判不出「我听的是哪个版本」，这种只能由人挑。
        want_src, want_fp = prefer_cand[0], list(prefer_cand[1])
        hit = None
        for cd in cands:
            if cd["src"] == want_src and cd["fp"] == want_fp:
                hit = cd
                break
        if hit:
            c = (by_src or {}).get(want_src) or {}
            lines = c["lines"]
            words = c.get("words") or {}
            trans = c.get("trans") or []
            roma = c.get("roma") or roma
            cover_url = cover_url or c.get("cover")
            singer_ok = bool(c.get("singer_ok", singer_ok))
            used_src = want_src
            forced = True
        else:
            log("指定的歌词候选已失效（源里没这份了），回退自动匹配：%s - %s"
                % (title_c, artist_c))
    if not lines:
        # 全源空手以前是静默的——用户只看到「不出歌词」，日志里却查无实据。
        # 落一行各源返回情况，事后一眼定位是「都没通」还是「通了但没匹配到」。
        log("歌词：全部源均无结果 %s - %s（各源返回 %s）"
            % (title_c, artist_c,
               " ".join("%s=%d" % (s, len((c or {}).get("lines") or []))
                        for s, c in (by_src or {}).items()) or "预算内无一响应"))
        if stale and stale.get("lines"):
            # 网络全军覆没（常见：lrclib SSL 握手超时 + 国内源预算耗尽）：
            # 「时长对不上」的那份缓存也比空白强 —— 用户要的是「别整首歌没词」。
            log("各源均无词，改用缓存里那份时间轴不符的歌词兜底：%s - %s"
                % (title_c, artist_c))
            lines = stale["lines"]
            words = stale["words"]
            trans = stale["trans"]
            cover_url = cover_url or stale["cover"]
            singer_ok = bool(stale["sk"])
            roma = stale["roma"] or roma
            cands = cands or stale["cands"]
    if lines and (not words or not trans) and used_src != "netease" \
            and not forced:
        # 缺逐字 / 翻译时借网易云同版本时间轴（同一录音版本一致）；
        # 网易云已经在并行结果里了，这里只是取用，不发新请求。
        nc = by_src.get("netease")
        if nc and nc.get("lines") and (nc.get("words") or nc.get("trans")):
            if nc.get("words") and not words:
                lines, words = nc["lines"], nc["words"]
            if nc.get("trans") and not trans:
                trans = nc["trans"]
            if not cover_url and nc.get("cover"):
                cover_url = nc["cover"]
            if not roma and nc.get("roma"):
                roma = nc["roma"]
    if strict_artist and not singer_ok:
        # 用户明确要求「只要这一版」：错配结果直接丢弃，宁可显示「暂无歌词」
        log("strict_artist: dropping mismatched lyric for %s - %s" % (title_c, artist_c))
        return [], {}, None, [], False, network_down, [], []
    if lines:
        lines, words, trans = clean_lyrics(lines, words, trans, singer=artist_c)
        _log_gap(title_c, artist_c, lines)
        roma = clean_lyrics_trans_only(roma)
    # 只缓存「对得上时长」的版本：否则会把短版本写回缓存，下次读又触发
    # 丢弃重取，形成反复联网的churn。时长未知时照常缓存（无从判断）。
    # 变速版同理不写缓存：写进去下次照样被判坏、再丢再取。
    _lhdr = header_title(lines)
    _speed_bad = bool(_lhdr and title and _lyric_match.speed_conflict(_lhdr, title))
    if lines and not _speed_bad and not cache_timeline_broken(lines, duration):
        try:
            with open(cp, "w", encoding="utf-8") as f:
                json.dump({"v": 4, "cover": cover_url, "lines": lines, "trans": trans,
                           "sk": bool(singer_ok),
                           "words": {str(k): v for k, v in words.items()},
                           "roma": roma, "cands": cands},
                          f, ensure_ascii=False)
            prune_cache()          # 写完顺手控一下总量（超限才会真动手）
        except OSError:
            pass
    return lines, words, cover_url, trans, singer_ok, network_down, roma, cands


# ======================================================================
# 封面取色
# ======================================================================

DEFAULT_ACCENT1 = QColor(ui_theme.DEFAULT_ACCENT1)
DEFAULT_ACCENT2 = QColor(ui_theme.DEFAULT_ACCENT2)


def extract_accent(pix):
    """返回 (accent1, accent2)；无封面时用默认蓝紫"""
    try:
        if pix is None or pix.isNull():
            return QColor(DEFAULT_ACCENT1), QColor(DEFAULT_ACCENT2)
        img = pix.scaled(24, 24, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).toImage()
        buckets = {}
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                h, s, v, _a = c.getHsvF()
                if h is None or v < 0.16 or s < 0.18:
                    continue
                buckets.setdefault((int(h * 12), int(s * 3), int(v * 3)), []).append((s, v, c))
        if not buckets:
            return QColor(DEFAULT_ACCENT1), QColor(DEFAULT_ACCENT2)
        scored = sorted(buckets.items(),
                        key=lambda kv: len(kv[1]) * (sum(s for s, _v, _c in kv[1]) / len(kv[1])),
                        reverse=True)

        def vivid(entry):
            cols = sorted(entry[1], key=lambda sv: sv[0] * 0.7 + sv[1] * 0.3, reverse=True)
            return QColor(cols[0][2])

        c1 = vivid(scored[0])
        best, best_d = None, -1.0
        h1 = c1.hueF()
        for entry in scored[1:6]:
            c = vivid(entry)
            d = abs(c.hueF() - h1)
            d = min(d, 1.0 - d)
            if d > best_d:
                best, best_d = c, d
        if best is None:
            best = QColor.fromHsvF((h1 + 0.08) % 1.0, c1.saturationF(), c1.valueF())
        out = []
        for c in (c1, best):
            h, s, v, _a = c.getHsvF()
            s = min(0.9, max(0.45, s))
            out.append(QColor.fromHsvF(h, s, 0.92))
        return out[0], out[1]
    except Exception:
        return QColor(DEFAULT_ACCENT1), QColor(DEFAULT_ACCENT2)
