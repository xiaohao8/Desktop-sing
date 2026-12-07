# -*- coding: utf-8 -*-
"""
桌面歌词（Desktop-sing）

读取 Windows 系统媒体控制（SMTC）中正在播放的歌曲（QQ音乐 / 网易云 / Spotify / 浏览器
均可，只要播放器接入了系统媒体栏），自动获取专辑封面与歌词，以悬浮条形式显示在桌面：
逐字滑动卡拉OK动画、封面主色取色 / 14 款配色主题、翻译歌词、氛围光晕、5 种悬浮样式、
全局快捷键，常驻桌面/置顶悬浮双模式。

用法:
    pythonw lyrics_overlay.py       # 无控制台启动
依赖:
    pip install PySide6 winsdk pycryptodome      # Python <= 3.11
    pip install PySide6 winrt-Windows.Media.Control winrt-Windows.Storage.Streams pycryptodome
"""
from __future__ import annotations

import asyncio
import base64
import codecs
import ctypes
import hashlib
import json
import math
import os
import platform
import random
import re
import string
import sys
import tempfile
import threading
import time
import traceback
import uuid
import zlib

from PySide6.QtCore import (
    QObject, QPropertyAnimation, Qt, QTimer, QPointF, QPoint, QEvent,
    QRectF, QEasingCurve, QVariantAnimation, Signal, QSize, QUrl, QLocale,
)
from PySide6.QtGui import (
    QAction, QBrush, QColor, QCursor, QDesktopServices, QFont, QFontDatabase,
    QFontMetrics, QIcon, QImage, QLinearGradient, QPainter, QPainterPath,
    QPen, QPixmap, QRadialGradient, QTransform,
)
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFrame, QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSlider,
    QSystemTrayIcon, QTextEdit, QVBoxLayout, QWidget,
)

import listening_store
import lyrics_view
import media.watcher as _media_w
import media.fullscreen as _fullscreen
import media.capture as _capture
import media.song_offset as _song_offset
import media.lyrics_choice as _lyrics_choice
import ui_glass
import ui_theme
from ui import tints

from app.env import (APP_DIR, APP_NAME, BROWSER_UA, CACHE_DIR, CFG_DIR,
                     CONFIG_PATH, _BOOT_TS, log, to_thread)  # noqa: F401

from app.cache import (CACHE_MAX_FILES, CACHE_MAX_BYTES, cache_size,
                       prune_cache)  # noqa: F401

from i18n import (UI_LANGS, UI_LANG_LABELS, _I18N_TABLES, detect_ui_lang,
                 set_ui_lang, ui_lang, _tr)  # noqa: F401

import fonts as _fonts
from fonts import (FONT_CUR, FONT_REG, FONT_MED, CUR_BOLD,
                  FONT_FALLBACKS, BUNDLED_FONT_DIR, USER_FONT_DIR,
                  LOADED_FAMILIES, FONT_LIBRARY_CACHE, FONT_LIBRARY,
                  FONT_HOST_ALLOWLIST, FONT_MATCH, _FONT_MAGIC,
                  _font_url_allowed, _sha256_file, _font_payload_sha256,
                  _font_family_match, _pick_family, _font_with_fallback,
                  _register_system_fallback_fonts, _scan_font_files,
                  _looks_like_font, load_font_file,
                  font_library_state, download_font)  # noqa: F401

def _load_fonts():
    """加载字体并同步模块级快照（字体真身在 fonts.py，全局可变）。"""
    fams = _fonts._load_fonts()
    global FONT_CUR, FONT_REG, FONT_MED, CUR_BOLD, LOADED_FAMILIES
    FONT_CUR = _fonts.FONT_CUR
    FONT_REG = _fonts.FONT_REG
    FONT_MED = _fonts.FONT_MED
    CUR_BOLD = _fonts.CUR_BOLD
    LOADED_FAMILIES = list(_fonts.LOADED_FAMILIES)
    return fams

def ensure_idna_codec() -> bool:
    """保证 idna 编码可用。

    socket.gethostbyname / getaddrinfo 内部会做 host.encode('idna')，一旦这个 codec
    找不到，所有联网请求都会在解析域名那一步就 LookupError 掉。PyInstaller 打包的
    程序里 encodings.idna 偶尔没被带进来（它在 base_library.zip 里，依赖的
    stringprep 却只进了 PYZ），这里在启动早期于主线程预热一次；真缺失时注册一个
    ASCII 直通版兜底——歌词接口全是纯 ASCII 域名，够用。
    """
    try:
        codecs.lookup("idna")
        return True
    except Exception:
        pass
    try:
        import encodings.idna  # noqa: F401
        codecs.lookup("idna")
        return True
    except Exception:
        pass
    try:
        def _idna_search(encoding):
            if encoding.replace("-", "_").lower() != "idna":
                return None
            def _encode(text, errors="strict"):
                return text.encode("ascii", errors), len(text)
            def _decode(data, errors="strict"):
                return data.decode("ascii", errors), len(data)
            return codecs.CodecInfo(name="idna", encode=_encode, decode=_decode)
        codecs.register(_idna_search)
        codecs.lookup("idna")
        log("idna 编码缺失，已注册 ASCII 兜底实现（联网不受影响）")
        return True
    except Exception as e:
        log("idna 编码兜底失败: %r" % (e,))
        return False

from integrations import (  # noqa: F401
    GlobalHotkeys,
    HOTKEY_DEFS,
    MOD_NOREPEAT,
    WM_HOTKEY,
    WM_QUIT,
    _MEDIA_KEY,
    send_media_command,
)

from lyrics import (  # noqa: F401
    COVER_CACHE_DIR, DEFAULT_ACCENT1, DEFAULT_ACCENT2, LYRIC_FORMATS,
    T2S_PARTIAL, T2S_TABLE_PATH, _COVER_CACHE_LOCK, _COVER_DOWNLOAD_LOCKS,
    _COVER_MARK, _COVER_MAX_BYTES, _COVER_MEMORY_CACHE, _COVER_MEMORY_MAX,
    _CREDIT_LOOSE, _CREDIT_PAT, _CREDIT_ROLE, _CREDIT_SUFFIX,
    _DIRECT_OPENER, _DOMESTIC_BUDGET_FEW_COOL, _EMPTY_RE, _FETCH_BUDGET,
    _FETCH_DOMESTIC_BUDGET, _FETCH_FULLMATCH_GRACE, _FETCH_LRCLIB_BUDGET, _FETCH_TIMEOUT,
    _HAS_CRYPTO, _HAS_PROXY, _HAS_PROXY_TS, _INFO_PAT,
    _KRC_LINE, _KRC_STAMP, _KRC_SYL, _KRC_XOR_KEY,
    _LRCLIB_HOST, _LRC_META, _LRC_STAMP, _LRC_TIME,
    _LRC_WORD, _NET_MODE_BY_HOST, _PROXY_OPENER, _ROLE_ONLY,
    _S2T_CACHE, _SIDE, _SIDE_BAD, _SOURCE_COOL_STREAK,
    _SOURCE_COOL_TIMEOUT, _SOURCE_COOL_TTL, _SOURCE_HEALTH, _SOURCE_HEALTH_LOCK,
    _T2S_CACHE, _TITLE_BRACKET, _TITLE_DASH, _TITLE_NAME_BAD,
    _TITLE_TAIL_SEP, _VERSION_RULES, _WEAPI_IV, _WEAPI_PRESET_KEY,
    _WEAPI_PUB_E, _WEAPI_PUB_N, _WORD_TAG, _YRC_LINE,
    _YRC_STAMP, _YRC_WORD, _b64_text, _cache_path,
    _cover_cache_path, _credit_run_indexes, _credit_suspect, _crypto_ready,
    _fetch_source, _gather_sources, _host_of, _krc_translation,
    _load_s2t, _load_t2s, _log_gap, _looks_like_image,
    _lrclib_fetch_json, _lrclib_get_via_ips, _lrclib_good_ip, _lrclib_ip_lock,
    _match_candidates, _net_lock, _net_mode_for, _opener,
    _remember_net_mode, _singer_matches, _singer_tokens, _source_cooling_count,
    _source_in_cooldown, _source_mark, _split_word_tags, _system_proxy_set,
    _tag_seconds, _title_line_like, _trim_word_chunks, _version_group,
    _weapi_post, clean_lyrics, clean_lyrics_trans_only, clean_query_text,
    compare_version, decrypt_krc, detect_lyric_format, downgrade_to_lines,
    extract_accent, fetch_cover_image, fetch_kugou_lyric, fetch_kugou_search,
    fetch_lrclib_candidates, fetch_lrclib_lyric, fetch_lyrics, fetch_netease_lyric,
    fetch_netease_lyric_full, fetch_netease_search, fetch_netease_search_plain, fetch_qq_lyric,

    fetch_qq_search, generate_lrc, http_get, http_post,
    is_info_line, lyric_cache_key, netease_pic_id_to_url, norm_text,
    offset_lines, parse_krc, parse_lrc, parse_lyrics_auto,
    parse_trans, parse_version, parse_yrc, score_lyrics,
    to_simplified, to_traditional, version_fit, version_tags,
)

# 复审已加载歌词时要复用「读缓存 / 选源」那一模一样的判据，不能各写一套。
# 它没走 lyrics 包的对外出口（偏内部判据），这里直接取子模块。
from lyrics.fetch import cache_timeline_broken as _cache_timeline_broken


def _max_line_gap(lines) -> float:
    """相邻两行的最大时间间隔（秒）；行数不足 3 时返回 0.0。

    用于「这份词其实只覆盖了前半段」的判据：正常的行距是 4~8s，一段
    60s 的真空说明词到那里就没了（春风十里实测 98.7→160.1 空 61.4s）。
    """
    if not lines or len(lines) < 3:
        return 0.0
    try:
        pts = sorted(float(r[0]) for r in lines)
    except (TypeError, ValueError, IndexError):
        return 0.0
    gaps = [b - a for a, b in zip(pts, pts[1:])]
    return max(gaps) if gaps else 0.0

def pill_bg_color(accent: QColor) -> QColor:
    h, s, v, _a = accent.getHsvF()
    if h is None:
        h, s = 0.6, 0.3
    return QColor.fromHsvF(h, min(0.6, s * 0.7), 0.16, 0.80)

# ======================================================================
# 配色主题（v2.0）：固定色板，可整体接管「封面取色」的自动配色
# ======================================================================
# 每个主题 = (id, 显示名, 主色 accent1, 副色 accent2)。
#   主色：卡拉OK已唱文字 / 氛围光晕 / 面板控件主色；
#   副色：渐变收尾 / 光晕外圈，与主色构成同屏双色渐变。
# 明度全部取 0.9 左右的高亮段（对齐 extract_accent 输出的 V≈0.92）：太深的颜色
# 在深色卡片上发闷、和暗色壁纸混在一起，太浅又和「未唱到」的白字拉不开层次。
# 这批色板统一按该标准挑选，任何一张封面取色的结果也都落在这个区间。
# 石墨银是唯一刻意低饱和的（单色系优雅风），只做点缀用。
from ui_theme import (OVERLAY_COLOR_THEMES as COLOR_THEMES,
                       OVERLAY_COLOR_THEME_MAP as COLOR_THEME_MAP)  # noqa: F401

from media import (  # noqa: F401
    DataReader, MediaManager, MediaWatcher, OFFSET_LIMIT,
    SESSION_HYSTERESIS, STALE_SESSION_AGE, STUCK_PLAYING_SECONDS, _AUDIO_STATE_ACTIVE,
    _AudioProbe, _BITMAPINFOHEADER, _CLSID_MMDEVICE_ENUM, _DRIFT_GAIN,
    _DRIFT_MIN, _DRIFT_STEP, _GUID, _IID_AUDIO_METER,
    _IID_MMDEVICE_ENUM, _IID_SESSION_CONTROL2, _IID_SESSION_MANAGER2, _MUSIC_AUMID_KEYS,
    _POLL_IDLE, _POLL_PLAYING, _QQMusicProbe, _QQ_MMSS_RE,
    _QUEUE_TEXT_NOISE, _RECT, _SMTC_SNAPSHOT_MAX_AGE, _UIAVariant,
    _UIA_CLSID_CUIAUTOMATION8, _UIA_IID_IUIAUTOMATION, _UIA_PROP_BOUNDING, _UIA_PROP_CONTROLTYPE,
    _UIA_PROP_NAME, _UIA_TEXT_CONTROLTYPE, _UIA_TREE_DESCENDANTS, _VT_ARRAY_R8,
    _VT_BSTR, _VT_I4, _aumid_process, _calib_is_stale_snapshot,
    _effective_tick_status, _guid, _is_music_aumid, _live_pos,
    _load_smtc, _parse_mmss, _pid_image_name, _qq_bar_candidate,
    _qq_bar_candidates, _qq_bar_position, _qq_bar_ratio, _qq_capture_window,
    _qq_color_dist, _qq_median_color, _qq_progress_from_ticks, _qq_rate_from_ratios,
    _qq_refine_flip, _qq_rgb_at, _queue_rows_from_elements, _sane_duration,
    _smtc_zombie_bridge, _status_name, _stuck_playing_bridge, _to_seconds,
    _uia_call, _uia_release,
)

# ======================================================================
# 悬浮窗
# ======================================================================

MARGIN = 28          # 玻璃样式四周留白（给投影留空间）
PILL_RADIUS = 18
PAD_L, PAD_R, GAP, COVER = 16, 20, 14, 72
H_NORMAL, H_WAITING = 100, 78
MARGIN_N, COVER_N, GAP_N = 12, 54, 13   # 原生浮字样式
# 专辑卡片
MARGIN_IOS, IOS_COVER, IOS_GAP, IOS_RADIUS = 20, 84, 16, 24
# 声波频谱卡片（内部 key 仍是 spotify，见 STYLE_NAMES 处的说明）
MARGIN_SP, SP_PAD_L, SP_PAD_R, SP_GAP, SP_COVER, SP_RADIUS = 22, 16, 18, 14, 64, 14
SPOTIFY_GREEN = QColor(ui_theme.SPOTIFY_GREEN)
# 黑胶唱片
VINYL_DISC, VINYL_GAP, MARGIN_V = 104, 18, 16

# ---- 文字描边强度（v2.4.16 柔和化）----
#
# 分「有卡片底」和「无卡片底」两档，理由是两者面对的背景完全不同：
#   无卡片（原生浮字 / 黑胶）：文字直接压在壁纸上，必须靠落影保证可读性，
#     否则遇到复杂壁纸就糊成一片 → HALO_BARE。
#   有卡片：卡片本身已经和桌面分离了，文字只需要极淡的托起感 →
#       · 玻璃：底色是**半透明**的（alpha 198~226），壁纸会透上来，所以给 HALO_CARD；
#       · iOS / Spotify：底色接近不透明（alpha 214~240），压根不需要描边，
#         维持 halo_on=False（iOS 一直如此，也是五套里最耐看的一套）。
# 数值是传给 _halo_pens 的基准宽度；实际可见外延约为它的一半（居中描边被 fill 盖掉内半边）。
HALO_CARD = 2.4
HALO_BARE = 3.4
# 未唱到的字的不透明度：无卡片样式要给足，否则在浅色壁纸上根本读不出来。
DIM_CARD, DIM_BARE = 108, 150

# ---- 长空档淡化（v2.0.7）--------------------------------------------------
# 歌词文件偶尔整段缺失（实测 60.4s 空洞），这段时间画面会一直停在上一句不动，
# 用户读到的就是「该换行没换、对不上」。词补不出来，但画面对这件事要有表态：
# 停太久就淡下去，像「这一段没词」，而不是「程序死在这一句」。
GAP_DIM_ALPHA = 0.42        # 淡化后的不透明度
GAP_DIM_FADE = 3.0          # 从全亮淡到目标值要几秒（避免突跳）
GAP_DIM_MIN_HOLD = 12.0     # 至少停这么久才开始淡（短间隔的正常行不能被误淡）
GAP_DIM_SPAN_RATIO = 2.5    # 「本行时长 > 中位间隔 × 这个倍数」才算长空档

# ---- UI 质感令牌（v2.4.18）----------------------------------------------------
# 深色界面上一块平板要读成"有厚度的面"，靠的是三件事：
#   ① 顶部一条受光带（光从上方来）—— 用渐变头 4% 提亮实现，比加投影便宜；
#   ② 分层描边：上亮、下暗 —— 上边缘"接光"、下边缘"落影"，一下就立起来了；
#   ③ 交互态反转受光方向 —— 按下时顶部变暗、内部压深，读成"被按进去"。
# 这几个数值以前散落在各条 QSS 里各写各的，视觉语言不统一；现在集中到一处，
# 面板 / 控件 / 菜单 / 浮层共用同一套"光从上方来"的假设。
from ui_theme import (
    UI_R_CARD, UI_R_CTRL, UI_R_ICONBTN, UI_CARD_TOP, UI_CARD_BODY,
    UI_CARD_BOT, UI_CTRL_TOP, UI_CTRL_BOT, UI_EDGE_HI, UI_EDGE_LO,
    UI_EDGE_MID, UI_GROOVE, UI_R_PREVIEW,
)  # noqa: F401

# 逐字卡拉OK的「柔性波前」（v2.4.18）：正在唱的那个字沿字宽铺横向渐变，
# 让"唱过/未唱"的边界是渐隐而不是硬切。关掉即回到"整字平色"的旧观感——
# 留这个开关是为了 A/B 对照（预览脚本靠它出对照图）。
KARAOKE_SOFT_EDGE = True

STYLE_NAMES = {
    "native": "原生浮字",
    "glass": "玻璃胶囊",
    "ios": "专辑卡片",
    "vinyl": "黑胶唱片",
    "spotify": "声波频谱",
}

# 说明：样式名一律用「外观特征」命名，不使用第三方品牌名。
# 商店政策 10.1.1 禁止暗示产品与他人存在关联、11.2 要求内容不侵犯第三方权利；
# 界面里出现「Spotify」「iOS」这类注册商标，会被要求提供授权证明（我们当然没有）。
# 内部 key（ios / spotify）保持不变——它是配置文件的持久化标识，改了会让老配置失效。

# 主题投影特效总开关（v2.4.13）：所有悬浮主题统一用「原生浮字」那套逻辑——不挂投影。
#
# 背景：QGraphicsDropShadowEffect 会在**每帧**把整个窗口渲染到离屏图、再做多趟高斯
# 模糊后合成。原生浮字从 v2.4 起就关掉了它（就地注释：省掉每帧的全窗口模糊重绘），
# 也是唯一一个逐字动画始终跟手、不卡的样式；其余四个主题都开着 16~26px 模糊，
# 在「无边框 + WA_TranslucentBackground」的窗口上每帧都要额外走一遍模糊 + DWM 合成，
# 逐字动画就会被拖住。
#
# 现在四个卡片主题照抄原生的逻辑：卡片靠自身渐变底 + 1px 描边与桌面分离，不吃每帧模糊。
# 想恢复投影把这里改成 True 即可。
THEME_DROP_SHADOW = False

# 摆放位置预设（借鉴 FluentFlyout 的可定制浮层位置）。
# 存的是"相对屏幕安全区的锚点"而不是绝对坐标，换分辨率 / 改任务栏高度后仍然贴边。
POSITION_MARGIN = 84          # 距屏幕边缘留白（与默认"贴任务栏上方"一致）
POS_FREE = "free"             # 用户手动拖过 = 自由位置，不再套预设
POSITION_PRESETS = (
    ("bottom", "底部居中（贴任务栏上方）"),
    ("top", "顶部居中"),
    ("center", "屏幕正中"),
    ("top_left", "左上角"),
    ("top_right", "右上角"),
    ("bottom_left", "左下角"),
    ("bottom_right", "右下角"),
)
POSITION_PRESET_NAMES = dict(POSITION_PRESETS)

# 切行动画：key -> 显示名（面板 / 校验的唯一真源）
ANIM_STYLES = {
    "slide": "流光滑入",
    "rise": "字字上浮",
    "zoom": "缩放入场",
    "fade": "纯淡入",
    "pop": "弹跳落字",
    "wave": "波浪起伏",
    "fan": "扇形展开",
    "typer": "打字机",
    "none": "无动画",
}

# 中文星期（strftime 的 %A 跟随 C locale 会输出英文，屏保里用这个）
WEEKDAY_CN = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")

# 逐字动画参数
FAN_R_FACTOR = 2.6      # 扇形半径 = 行宽 × 该系数（越大越平缓）
FAN_R_MIN = 380.0       # 扇形半径下限（短句也保留弧度）
WAVE_AMP = 0.11         # 波浪振幅，相对字号

# ======================================================================
# 字形 path 缓存（v2.0.6 性能优化）
# ======================================================================
# py-spy 实测（_diag_paint_profile.py）：播放态 paint 里 strokePath 占 37%
# （每帧 ~27 次：卡拉OK每字 2 趟 halo + 行级/翻译行），而每字每帧还要
# addText 重建字形轮廓（QPainterPath.addText 是字形栅格化，比 stroke 贵）。
# 两项都源于「每帧从零构建 path」。字形形状只取决于 (字体, 字符)，
# 行/译文 path 只取决于 (字体, 文本)——全部与逐字进度无关，可安全缓存。
#
# · 归一化：path 以 (0,0) 为基线原点构建，绘制时 translate 到字位。
# · LRU 简化版：超上限整体清空（字形总量受字符集约束，触发即换字体/字号，
#   冷缓存代价远小于继续膨胀的内存）。
# · QPainterPath 是隐式共享（COW），缓存引用不会被绘制端改动。
_GLYPH_CACHE = {}          # (字体签名, 字符) -> QPainterPath（基线原点）
_GLYPH_CACHE_LIMIT = 4096
_HALO_PENS_CACHE = {}      # halo 宽度 -> (外层 QPen, 内层 QPen)（只读复用）
_HALO_LAYER_CACHE = {}     # (文本, 字号, halo宽, dim, x, y) -> (QPixmap, blit_x, blit_y)
def _font_sig(font: QFont):
    # families 一起进签名：回退链变了但首选族没变时，字形缓存必须失效，
    # 否则会继续复用旧链画出来的方块轮廓。
    try:
        fams = tuple(font.families())
    except Exception:
        fams = (font.family(),)
    return (fams, font.pixelSize(), font.weight(), font.italic())

def glyph_path(font: QFont, ch: str) -> QPainterPath:
    key = (_font_sig(font), ch)
    p = _GLYPH_CACHE.get(key)
    if p is None:
        if len(_GLYPH_CACHE) >= _GLYPH_CACHE_LIMIT:
            _GLYPH_CACHE.clear()
        p = QPainterPath()
        p.addText(QPointF(0, 0), font, ch)
        _GLYPH_CACHE[key] = p
    return p

def text_path(font: QFont, text: str) -> QPainterPath:
    """整行/译文 path 缓存（同归一化约定）；行文本在播放中高度稳定，命中率高"""
    key = (_font_sig(font), text)
    p = _GLYPH_CACHE.get(key)
    if p is None:
        if len(_GLYPH_CACHE) >= _GLYPH_CACHE_LIMIT:
            _GLYPH_CACHE.clear()
        p = QPainterPath()
        p.addText(QPointF(0, 0), font, text)
        _GLYPH_CACHE[key] = p
    return p

def char_transform(cx: float, y: float, ch_w: float,
                   dxc: float, dyc: float, deg: float, scal: float) -> QTransform:
    """归一字形 -> 绝对字位（基线 (cx,y)，绕字符底部中心 ch_w/2 变换）。

    与旧内联变换链逐项等价：translate(cx,y) 后 translate(px+dxc,dyc)
    → rotate(deg) → scale(scal) → translate(-px, 0)。
    """
    tr = QTransform()
    tr.translate(cx, y)
    if dxc or dyc or deg or scal != 1.0:
        px = ch_w / 2.0
        tr.translate(px + dxc, dyc)
        if deg:
            tr.rotate(deg)
        if scal != 1.0:
            tr.scale(scal, scal)
        tr.translate(-px, 0)
    return tr

APP_VERSION = "2.1.2"

# LRCLIB 的 User-Agent：Desktop-sing/<版本>，随 APP_VERSION 走（隐私声明里
# 描述为「自己的名称标识 + 版本号」，改版本不用再动声明）。
_LRCLIB_UA = "Desktop-sing/%s" % APP_VERSION

# ---------------- 待机（无播放会话）文案 ----------------
# ⚠️ 必须是「已就绪」语义：严禁省略号 / 呼吸闪烁这类「加载中」暗示。
#    商店审核 10.1.2.10 曾把这张静态待机卡误判为「启动后无限加载」拒审
#    （认证实验室没有播放器，画面永远不变，英文审核员把「等待播放…」
#    读成了 loading）。中英双语：审核员与海外用户多为英文读者。
IDLE_TITLE = "桌面歌词已就绪"
IDLE_TITLE_EN = "Ready"
IDLE_HINT = "播放音乐即可显示歌词"
IDLE_HINT_EN = "Play music to show lyrics"
IDLE_LINE = IDLE_TITLE + " · " + IDLE_TITLE_EN            # 单行绘制的样式用
IDLE_SUB = IDLE_HINT + " · " + IDLE_HINT_EN               # 双行布局的副标题

def idle_texts():
    """当前界面语言的待机文案 (标题, 副标题, 单行, 提示)。

    zh-CN 原样返回中英双语常量（商店 10.1.2.10 的合规依据：审核员多为英文读者，
    「Ready」必须看得见）；其他语言返回**纯目标语言**文案 —— 英文 listing 的
    截图里还挂着中文，审核员会按 10.7（本地化）质疑本地化是否真的做完。
    缺译时回退中文常量，绝不返回空串（空串会让歌词条变成一张空卡片）。
    """
    if ui_lang() == "zh-CN":
        return IDLE_TITLE, IDLE_SUB, IDLE_LINE, IDLE_HINT
    tbl = _I18N_TABLES.get(ui_lang()) or {}
    return (tbl.get(IDLE_TITLE, IDLE_TITLE),
            tbl.get(IDLE_SUB, IDLE_SUB),
            tbl.get(IDLE_LINE, IDLE_LINE),
            tbl.get(IDLE_HINT, IDLE_HINT))

def is_msix_packaged() -> bool:
    """检测当前进程是否运行在 MSIX 包里（即 Microsoft Store 版）。

    非打包环境下 GetCurrentPackageFullName 返回 15700（ERROR_NOT_FOUND）；
    打包环境返回 122（ERROR_INSUFFICIENT_BUFFER，缓冲区给小了但包名存在）。
    """
    try:
        import ctypes
        n = ctypes.c_uint32(0)
        rc = ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(n), None)
        return rc != 15700
    except Exception:
        return False

STORE_MODE = is_msix_packaged()

def open_startup_settings():
    """打开系统「启动应用」设置页——商店版的开机自启开关在这里。"""
    QDesktopServices.openUrl(QUrl("ms-settings:startupapps"))

# ---------------- 发布仓库元数据 ----------------
# 仅供构建/发布脚本和 update.json 维护使用；应用运行时不读取、不联网检查。
UPDATE_REPO = "xiaohao8/Desktop-sing"        # GitHub（源码主仓）
GITHUB_RELEASES_PAGE = "https://github.com/%s/releases" % UPDATE_REPO

# 蓝奏云镜像表：版本号 → {"setup": 安装版, "portable": 免安装版}。
# 仅作为发布元数据保留；应用内不读取，也不会向用户展示更新入口。
LANZOU_MIRRORS = {
    "1.0.0": {
        "setup": "https://wwbgk.lanzouu.com/iTgxJ48z9kjg",
        "portable": "https://wwbgk.lanzouu.com/ih2SA48z8rmf",
    },
}

def lanzou_mirror(ver: str) -> dict:
    """取某版本的蓝奏云镜像；未收录返回空字典（调用方据此回落 GitHub 直链）。"""
    m = LANZOU_MIRRORS.get(str(ver or "").strip().lstrip("vV"))
    return m if isinstance(m, dict) else {}

# 精选适合听歌场景的字体（按本机安装情况过滤；覆盖中英文）
CURATED_FONTS = [
    "Noto Sans SC", "DingTalk JinBuTi", "Alibaba PuHuiTi 3.0",
    "Alibaba PuHuiTi", "Source Han Sans CN", "LXGW WenKai",
    "Poppins", "Montserrat", "Nunito",
]

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

def autostart_enabled() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False

def set_autostart(on: bool) -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                # 走守护进程启动，开机后崩溃也能自动拉回；--startup 保证
                # 登录启动只显示迷你歌词条，不抢占桌面。
                parts = _startup_command()
                cmd = " ".join(('"%s"' % p) if " " in p else p for p in parts)
                winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        log("autostart failed:\n" + traceback.format_exc())
        return False

# ======================================================================
# 进程保活：守护进程（--supervise）+ 心跳哨兵
#   Windows 上线程救不了「进程整个挂掉」，所以保活必须有一个外部监工：
#   监工只做一件事 —— 拉起主程序、盯着它，非正常退出就退避后重拉。
#   用户点「退出」是正常退出（exit 0），监工随之收工，不会诈尸。
# ======================================================================
SUPERVISE_FLAG = "--supervise"
WATCH_PID_FLAG = "--watch-pid"
SELFTEST_FLAG = "--selftest"
SUPERVISED_ENV = "DESKTOP_LYRICS_SUPERVISED"
SUPERVISOR_PID = os.path.join(CFG_DIR, "supervisor.pid")
STOP_SENTINEL = os.path.join(CFG_DIR, "keepalive.off")   # 存在 = 不要保活
RESTART_SIG = os.path.join(CFG_DIR, "restart.sig")       # 新版接管请求：旧实例见之即退
WAKE_SIG = os.path.join(CFG_DIR, "wake.sig")             # 同版本再启动：请现有实例把主窗口叫起来


def _request_wake() -> bool:
    """写「唤醒窗口」哨兵。同版本第二次启动时用，避免把正在跑的实例重启掉。"""
    try:
        with open(WAKE_SIG, "w", encoding="utf-8") as f:
            f.write("ver=%s\npid=%d\nts=%d" % (APP_VERSION, os.getpid(), int(time.time())))
        return True
    except OSError:
        return False


def _clear_wake() -> None:
    try:
        os.remove(WAKE_SIG)
    except OSError:
        pass

def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return bool(ok) and code.value == 259      # STILL_ACTIVE
    except Exception:
        return False

def supervisor_alive() -> bool:
    try:
        with open(SUPERVISOR_PID, encoding="utf-8") as f:
            return _pid_alive(int(f.read().strip()))
    except Exception:
        return False

def _watchdog_exe() -> str:
    """C 版守护进程的路径（打包后与主程序同目录）。不存在返回空串。

    v2.0.1 起 Python 版守护进程（--supervise 再跑一份完整应用，~55MB 常驻）
    由约 10KB 的原生 watchdog.exe 替代（常驻内存 ~1-2MB）；源码运行仍走
    Python 版，打包产物优先用原生版。
    """
    if not getattr(sys, "frozen", False):
        return ""
    p = os.path.join(os.path.dirname(sys.executable), "watchdog.exe")
    return p if os.path.isfile(p) else ""

def _app_command(supervise: bool = False, watch_pid: int = 0) -> list:
    """当前程序的重启命令行（兼容源码运行 / 打包 exe）

    打包产物优先返回原生 watchdog 的命令行（协议见 tools/watchdog.c），
    老版本升级过来时 watchdog 可能还没就位，此时回落 Python 版自守护。
    """
    wd = _watchdog_exe() if supervise else ""
    if wd:
        if watch_pid:
            return [wd, WATCH_PID_FLAG, str(int(watch_pid))]
        return [wd]
    if getattr(sys, "frozen", False):
        cmd = [sys.executable]
    else:
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        exe = pyw if os.path.exists(pyw) else sys.executable
        cmd = [exe, os.path.abspath(__file__)]
    if supervise:
        cmd.append(SUPERVISE_FLAG)
        if watch_pid:
            cmd += [WATCH_PID_FLAG, str(int(watch_pid))]
    return cmd

def _startup_command() -> list:
    """Command used by HKCU Run so logon starts in lightweight mini mode."""
    return _app_command(supervise=bool(load_config().get("keepalive", True))) + [
        "--startup"]

def spawn_supervisor():
    """拉起守护进程来监护「当前这个进程」

    关键点：守护进程不会另起一个主程序（那会被单实例守卫挡下），而是先把自己挂到
    当前 PID 上 —— 当前进程一挂，它才开始接管拉起。所以「保活」对运行中的实例同样有效。

    商店版（MSIX）例外：MSIX 应用执行「包内 exe」会被系统拒绝
    （CreateProcess 返回 ERROR_ACCESS_DENIED，且不留任何日志），守护进程根本起不来。
    而且商店应用的生命周期由系统托管，保活本身也不是商店场景需要的能力 ——
    所以直接跳过，不做无谓的尝试。
    """
    if STORE_MODE:
        return
    if os.environ.get(SUPERVISED_ENV):
        return
    if supervisor_alive():
        # 升级接管场景：旧守护进程正带着停机哨兵退出，等它退完再拉自己的，
        # 否则新实例跳过拉起、旧守护进程随后收工，新实例就失去保活了
        if os.path.exists(STOP_SENTINEL):
            deadline = time.time() + 6.0
            while time.time() < deadline and supervisor_alive():
                time.sleep(0.25)
            if supervisor_alive():
                log("旧守护进程未退出，本次不重复拉起")
                return
        else:
            return
    try:
        if os.path.exists(STOP_SENTINEL):
            os.remove(STOP_SENTINEL)
    except OSError:
        pass
    import subprocess
    cmd = _app_command(supervise=True, watch_pid=os.getpid())
    flags = 0x00000008 | 0x08000000   # DETACHED_PROCESS | CREATE_NO_WINDOW
    try:
        subprocess.Popen(cmd, creationflags=flags, close_fds=True)
        log("已拉起保活守护进程（监护 pid=%d）" % os.getpid())
    except Exception:
        log("拉起守护进程失败:\n" + traceback.format_exc())

def stop_supervisor():
    """写停机哨兵；守护进程下一轮巡检即自行退出"""
    try:
        with open(STOP_SENTINEL, "w", encoding="utf-8") as f:
            f.write(str(int(time.time())))
    except OSError:
        pass

def run_supervisor(watch_pid: int = 0):
    """守护进程主循环

    watch_pid > 0：先盯着这个已有进程（保活运行中的实例），它退出后再进入拉起循环。
    watch_pid = 0：直接进入拉起循环（开机自启场景，由守护进程负责把主程序带起来）。
    """
    import subprocess
    try:
        with open(SUPERVISOR_PID, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass
    try:
        if os.path.exists(STOP_SENTINEL):
            os.remove(STOP_SENTINEL)
    except OSError:
        pass
    env = dict(os.environ)
    env[SUPERVISED_ENV] = "1"
    cmd = _app_command(supervise=False)
    if "--startup" in sys.argv:
        cmd.append("--startup")
    backoff = 3
    restarts = 0
    log("守护进程启动 pid=%d watch=%d" % (os.getpid(), watch_pid))
    # 第一阶段：监护已运行的实例
    while watch_pid and _pid_alive(watch_pid):
        if os.path.exists(STOP_SENTINEL):
            log("收到停机哨兵（监护阶段），守护进程退出")
            _cleanup_pid_file()
            return 0
        time.sleep(1.5)
    if watch_pid:
        log("被监护进程 %d 已退出，转入接管模式" % watch_pid)
    while True:
        if os.path.exists(STOP_SENTINEL):
            log("收到停机哨兵，守护进程退出")
            break
        try:
            proc = subprocess.Popen(cmd, env=env, close_fds=True)
        except Exception:
            log("守护进程拉起主程序失败:\n" + traceback.format_exc())
            break
        code = proc.wait()
        if code == 0 or os.path.exists(STOP_SENTINEL):
            log("主程序正常退出，守护进程收工")
            break
        restarts += 1
        log("主程序异常退出（code=%s），%.0fs 后第 %d 次重启" % (code, backoff, restarts))
        time.sleep(backoff)
        backoff = min(60, backoff * 2)      # 退避，避免崩溃风暴
    _cleanup_pid_file()
    return 0

def _cleanup_pid_file():
    try:
        os.remove(SUPERVISOR_PID)
    except OSError:
        pass

# ======================================================================
# 空闲 / 锁屏检测：氛围屏保用
# ======================================================================

class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

def idle_seconds() -> float:
    """系统空闲秒数（无键鼠输入），失败返回 0"""
    try:
        li = _LASTINPUTINFO()
        li.cbSize = ctypes.sizeof(li)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
            return 0.0
        # dwTime 是 32 位毫秒计数，这里同样用 GetTickCount() 保证位宽一致；
        # 差值按 2^32 取模，跨越 49.7 天翻转也不会算成负数
        ctypes.windll.kernel32.GetTickCount.restype = ctypes.c_uint32
        ticks = int(ctypes.windll.kernel32.GetTickCount())
        return max(0.0, ((ticks - int(li.dwTime)) & 0xFFFFFFFF) / 1000.0)
    except Exception:
        return 0.0

DESKTOP_READOBJECTS = 0x0001
DESKTOP_SWITCHDESKTOP = 0x0100

def session_locked() -> bool:
    """工作站是否已锁屏：锁屏后拿不到 input desktop"""
    try:
        h = ctypes.windll.user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
        if not h:
            return True
        ctypes.windll.user32.CloseDesktop(h)
        return False
    except Exception:
        return False

from ui.chrome import (  # noqa: F401
    _draw_check,
    _draw_chevron,
    _make_app_icon_drawn,
    _round_tri,
    _ui_glyph_url,
    build_message_box,
    combo_arrow_url,
    draw_media_glyph,
    fix_combo_popup,
    make_app_icon,
    make_card,
    make_media_icon,
    make_menu_icon,
    make_play_icon,
    make_row,
    menu_qss,
    round_pixmap,
    styled_message,
    theme_menu_icon,
    ui_icon_url,
)

from ui.panels.welcome import WelcomeDialog  # noqa: F401

def draw_lock_glyph(p: QPainter, r: QRectF, locked: bool, color: QColor = None):
    """矢量小锁：锁上=闭合锁梁，解锁=锁梁右开（圆角锁体，线面结合）"""
    col = color or tints.white(228)
    p.save()
    cx, cy = r.center().x(), r.center().y() + r.height() * 0.07
    u = r.height() * 0.40
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(col, max(1.2, u * 0.17), Qt.SolidLine, Qt.RoundCap))
    p.drawArc(QRectF(cx - u * 0.46, cy - u * 0.92, u * 0.92, u * 1.02),
              0, 180 * 16 if locked else 128 * 16)
    p.setPen(Qt.NoPen)
    c = QColor(col)
    if not locked:
        c.setAlpha(int(col.alpha() * 0.55))
    p.setBrush(c)
    body = QRectF(cx - u * 0.68, cy - u * 0.16, u * 1.36, u * 0.94)
    p.drawRoundedRect(body, u * 0.30, u * 0.30)
    # 锁体上的小孔：解锁时更淡，锁上时更深，靠明暗区分状态
    hole = tints.with_alpha(tints.GLASS_HOLE, 190 if locked else 110)
    p.setBrush(hole)
    p.drawEllipse(QPointF(cx, cy + u * 0.30), u * 0.15, u * 0.15)
    p.restore()

def _out_back(u: float) -> float:
    c1, c3 = 1.70158, 2.70158
    u = min(1.0, max(0.0, u))
    return 1.0 + c3 * ((u - 1.0) ** 3) + c1 * ((u - 1.0) ** 2)

def _out_cubic(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return 1.0 - (1.0 - u) ** 3

def _smoothstep(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * (3 - 2 * u)

def karaoke_color(accent: QColor, t: float, dim_alpha: int) -> QColor:
    """逐字卡拉OK的「未唱 → 已唱」取色：t=0 是暗底白字，t=1 是封面主色。

    抽成独立函数是为了让「渐变波前」也能复用同一套取色——正在唱的那个字要沿字宽
    铺一条 t 从 (e-0.5) 到 (e+0.5) 的横向渐变，端点色必须和整字平色用同一算法，
    否则波前处会出现色阶跳变。
    """
    t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
    return QColor(int(255 + (accent.red() - 255) * t),
                  int(255 + (accent.green() - 255) * t),
                  int(255 + (accent.blue() - 255) * t),
                  int(dim_alpha + (252 - dim_alpha) * t))

# ---- 单实例信标：命名互斥锁 ---------------------------------------------------
# 旧实现用 QLocalServer/QLocalSocket 做存活探测与驻留信标，为此拖进整个
# QtNetwork（Qt6Network.dll + QtNetwork.pyd ≈ 2.4MB 磁盘 + 常驻内存）。
# 换成 Win32 命名互斥锁：三个语义一一对应，功能不变、依赖归零。
#   · 驻留信标   CreateMutexW（句柄持有到进程退出）
#   · 存活探测   OpenMutexW（命中 = 已有实例）
#   · 接管轮询   循环 OpenMutexW 直到打不开（旧实例退出时系统自动释放，
#                崩溃也不会留幽灵信标——比 QLocalServer 还要干净）
INSTANCE_MUTEX = "Local\\Desktop-sing.Instance"
_SYNCHRONIZE = 0x00100000

from app.config import _salvage_json, load_config, save_config  # noqa: F401

def _instance_alive() -> int:
    """已有实例的信标句柄（0 = 无）。调用方用完必须 CloseHandle。"""
    h = ctypes.windll.kernel32.OpenMutexW(_SYNCHRONIZE, False, INSTANCE_MUTEX)
    return int(h) if h else 0

def _acquire_instance_mutex() -> int:
    """创建本实例的驻留信标（进程存活期间持有，退出自动释放）"""
    return int(ctypes.windll.kernel32.CreateMutexW(None, False, INSTANCE_MUTEX) or 0)

def _close_handle(h: int):
    if h:
        ctypes.windll.kernel32.CloseHandle(h)

def seek_took_effect(landed: float, target: float, tol: float = 3.0) -> bool:
    """SMTC 说跳转成功后，用**回读的位置**判断它到底动没动。

    实测 QQ 音乐：try_change_playback_position_async 返回 True，位置却按原速
    继续推进 —— 调用成功 ≠ 跳转成功。判据只认「落到目标附近」：用「比之前
    位移超过 N 秒」会被正常播放的推进误判（1.5s 窗口就能推进 1.5s）。
    """
    try:
        return abs(float(landed) - float(target)) <= float(tol)
    except (TypeError, ValueError):
        return False


class LyricOverlay(QWidget):
    fetched = Signal(object)  # payload=(req_id, lines, words, fallback_cover_bytes, trans, singer_ok)
    cover_ready = Signal(object)  # payload=(req_id, cover_bytes)：封面是补充，不阻塞歌词上屏
    probe_done = Signal(object)  # QQ 音乐进度探针结果（独立线程读，主线程弹窗）
    autocal_done = Signal(object)  # QQ 音乐自动校准探针结果（独立线程读，主线程套用）
    seek_done = Signal(object)  # 进度跳转结果（独立线程确认后回主线程提示）

    def __init__(self, watcher: MediaWatcher, context=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.context = context
        self.lyrics_service = None
        self.window_shell = None
        self.cfg = context.config if context is not None else load_config()
        # 界面语言必须在任何 UI 构建前生效（托盘/面板/占位文案都走 _tr）
        set_ui_lang(self.cfg.get("ui_lang", "auto"))
        self.listen_store = listening_store.ListeningStore()
        self._listen_enabled = lambda: bool(self.cfg.get("listen_stats", True))
        self.listen_tracker = listening_store.ListeningTracker(
            self.listen_store, self._listen_enabled, logger=log)
        # ★ 标题要放在 set_ui_lang 之后：放在前面会用导入期的语言（恒 zh-CN），
        #   英文/日文模式下窗口标题留着中文（真机抓窗口枚举时能看到）。
        self.setWindowTitle(_tr("桌面歌词"))
        self.song = None
        self.cover_pix = None
        self.main_player = None
        self.lines = []             # [[t, text], ...]
        self.words = {}             # 行号 -> [[t, dur, 词块]...]
        self.trans = []             # [[t, 翻译], ...]
        # 采用了同名歌的歌词（歌手对不上）→ 界面给「疑似错配」提示，可点按强制重取
        self.singer_mismatch = False
        self._trans_map = {}        # 行号 -> 翻译文本（按时间最近匹配，抓取后构建一次）
        self.cur_idx = -1
        self.anchor_pos = 0.0
        self.anchor_ts = 0.0
        self._last_tick_pos = None   # 上一次收到的播放器原始进度（供连续性校正）
        self._frozen_report = False  # 播放器 SMTC 位置上报是否处于冻结中
        # 按下暂停后的乐观冻结截止时刻（monotonic）：覆盖第三方播放器响应媒体键
        # 的延迟，让「按下即停」，避免进度 / 歌词在暂停确认前继续往前跑。
        self._pause_hold_until = 0.0
        # 校准时 SMTC 上报的那个原始位置：之后只要上报值还等于它，就说明
        # SMTC 仍卡在旧快照上，必须继续用校准后的锚点（值一变就立刻交回原链路）。
        self._calib_smtc_pos = None
        self._calib_blocked_logged = False
        self._probe_busy = False
        self._probe_started = 0.0
        # QQ 音乐自动校准：SMTC 会双向撒谎（僵死/假暂停/位置冻结），只有播放器
        # 自己界面上的时间是可靠的；定期用它把锚点拉回来（沿用同一条校验链路）。
        # config.json 里写 "qq_autocal": false 可关闭。
        self._qc_enabled = bool(self.cfg.get("qq_autocal", True))
        # 多播放器跟随规则：首选单一有序结构 `player_priority`（顺序即优先级、
        # {"id":..,"enabled":false} 即忽略）；没配则兼容旧的 follow_priority/ignore_players。
        _pp = self.cfg.get("player_priority")
        if _pp:
            _media_w.set_source_priority(_pp)
        else:
            _media_w.set_source_prefs(self.cfg.get("follow_priority"),
                                      self.cfg.get("ignore_players"))
        # 两个平台一起放时，把「上一个」暂停掉（以最后一次起播的为准）。
        # config.json 写 "auto_pause_other": false 可关闭。
        self._auto_pause_other = bool(self.cfg.get("auto_pause_other", True))
        _media_w.set_auto_pause(self._auto_pause_other)
        self._qc_busy = False
        self._qc_last = 0.0
        self._qc_log_last = 0.0     # 检查日志节流（60s 一条，避免刷屏）
        self._drift_n = 0            # 软对齐累计次数（日志节流 + 复位用）
        self._bad_dur = False        # 播放器上报的总时长是否被判定为脏数据
        self.duration = 0.0
        self.status = "CLOSED"
        self.click_through = bool(self.cfg.get("click_through", False))
        self.show_cover = bool(self.cfg.get("show_cover", True))
        # 2026-11-28：悬浮条统一到 iOS「专辑卡片」风格——大圆角毛玻璃 + 实心无
        # 描边排版，是五套里最耐看、也和播放器主界面同一套 iOS 语言的一套。旧的
        # native / glass / vinyl 是「透明底 + 粗黑描边空心字」，与主界面明显割裂。
        # 老配置若用户从没在设置里手动切换过样式，一次性迁移到 ios；用户之后手动
        # 选过的样式会被 ui_style_user_picked 记住，不再覆盖。
        if self.cfg.get("ui_style_user_picked"):
            self.style_mode = self.cfg.get("style", "ios")
        else:
            self.style_mode = "ios"
            self.cfg["style"] = "ios"          # 让下一次 _save_position 落盘为新默认
        self.color_mode = self.cfg.get("color_mode", "auto")       # auto=封面取色 / fixed=固定主题
        self.color_theme = self.cfg.get("color_theme", "mist")     # 固定主题 id（见 COLOR_THEMES）
        self.display_mode = self.cfg.get("display_mode", "desktop")  # desktop / topmost
        self.font_scale = float(self.cfg.get("font_scale", 1.0))     # 0.5 ~ 2.0
        self.font_family = str(self.cfg.get("font_family", "") or "")  # 空 = 默认 Noto Sans SC
        if "misans" in self.font_family.lower():
            self.font_family = ""
        self.opacity = min(1.0, max(0.3, float(self.cfg.get("opacity", 1.0))))
        self.offset = min(OFFSET_LIMIT, max(-OFFSET_LIMIT,
                                          float(self.cfg.get("offset", 0.0))))  # 秒，正=歌词提前
        # 全屏应用（游戏/视频）时自动隐藏歌词，退出全屏再回来。默认关：
        # 老用户升级不该突然发现歌词不见了；想用的人在托盘勾一下即可。
        self.hide_fullscreen = bool(self.cfg.get("hide_fullscreen", False))
        # 截屏/录屏时隐藏歌词（Windows 10 2004+ 的 WDA_EXCLUDEFROMCAPTURE）。
        # 默认关，避免用户第一次截图发现歌词不见了。
        self.hide_from_capture = bool(self.cfg.get("hide_from_capture", False))
        self._fs_hidden = False        # 当前这次隐藏是「全屏自动隐藏」造成的
        self._fs_suppress = False      # 用户在全屏中手动显示了歌词：本次全屏不再自动隐藏
        # 单曲偏移：这首歌单独记住的量，与上面的全局偏移叠加。换歌时从
        # song_offsets.json 读回来（同名不同版本靠时长区分）。
        self.song_offset = 0.0
        # 连续演唱时的重绘帧率。默认 24fps（原为隐含 30fps）：逐字波前在 24fps
        # 下肉眼几乎无差，但 paint 与置顶窗的 DWM 合成少约 20%。config 可覆盖，
        # 高刷屏想更顺设 30、更省电设 20。夹在 [15,60]。
        try:
            _fps = int(self.cfg.get("karaoke_fps", 24))
        except (TypeError, ValueError):
            _fps = 24
        _fps = max(15, min(60, _fps))
        self._frame_ms = int(round(1000.0 / _fps))
        # 各源候选表（fetch 第 8 个返回值），供「歌词版本…」菜单列出
        self._lyric_candidates = []
        self.anim_style = self.cfg.get("anim_style", "slide")        # slide / zoom / fade / none
        self.show_trans = bool(self.cfg.get("show_trans", True))     # 翻译 / 音译歌词
        self.show_roma = bool(self.cfg.get("show_roma", False))      # 罗马音歌词（网易云 romalrc）
        # 繁简显示转换（互斥，仅显示层）：繁→简 / 简→繁（面向港台用户）
        self.lyric_t2s = bool(self.cfg.get("lyric_t2s", False))
        self.lyric_s2t = bool(self.cfg.get("lyric_s2t", False))
        if self.lyric_t2s and self.lyric_s2t:      # 配置文件被手改出冲突时简→繁让位
            self.lyric_s2t = False
        self.glow = bool(self.cfg.get("glow", True))                 # 封面主色氛围光晕
        self.pause_fade = bool(self.cfg.get("pause_fade", True))     # 暂停自动淡出
        self.show_time = bool(self.cfg.get("show_time", True))       # 进度时间 mm:ss
        self.locked = bool(self.cfg.get("locked", False))            # 锁定位置（禁止拖动）
        self.hotkeys_on = bool(self.cfg.get("hotkeys", False))       # 全局快捷键（默认关闭，避免和别的软件抢键）
        # 进程保活（守护进程自动拉起）。商店版强制关闭：MSIX 不允许执行包内 exe，
        # 守护进程无法拉起；且商店应用的生命周期由系统托管，本就不需要保活。
        self.keepalive = bool(self.cfg.get("keepalive", True)) and not STORE_MODE
        # The product now has a real main window. Default to opening it on a
        # normal launch while keeping the desktop bar as mini mode. Store
        # startupTask launches do not pass command-line arguments, so a short
        # Windows startup grace window is used to keep logon starts lightweight.
        self.open_player_on_start = bool(
            self.cfg.get("open_player_on_start", True))
        startup_launch = (
            bool(context.startup_launch) if context is not None else any(
                a.lower() in ("--startup", "--startup-task", "--mini")
                for a in sys.argv[1:]))
        store_mode = bool(context.store_mode) if context is not None else STORE_MODE
        boot_ts = float(context.boot_ts) if context is not None else _BOOT_TS
        self.start_in_player = (
            bool(context.should_open_player)
            if context is not None else self.open_player_on_start)
        # Only the packaged Store build needs the boot-time heuristic because
        # startupTask cannot pass arguments. Regular launches always honor the
        # user's "open player at launch" preference.
        if startup_launch or (store_mode and time.time() - boot_ts < 90.0):
            self.start_in_player = False
        self.idle_saver = bool(self.cfg.get("idle_saver", False))    # 空闲自动进入氛围屏保
        self.idle_min = int(self.cfg.get("idle_min", 10))            # 空闲多少分钟触发（3~60）
        self.saver_idle_only = bool(self.cfg.get("saver_idle_only", True))  # 屏保仅在空闲时启动
        self.saver_style = self.cfg.get("saver_style", "particle")   # 屏保风格: particle(粒子) / minimal(极简)
        self.pos_preset = self.cfg.get("pos_preset", POS_FREE)       # 摆放位置预设 / free=自由拖拽
        self._pos_actions = {}                                       # 摆放位置菜单项（托盘刷新用）
        self._a_pos_free = None

        # Own the ThemeManager from overlay startup.  The tray menu and the
        # standalone settings panel must not depend on MainPlayerWindow having
        # been created; the player reuses this manager when it opens.
        self.theme_manager = None
        self._setup_theme_manager()
        self._resolve_accent()

        self._fill = 0.0
        self._line_t = 1.0
        self._line_anim = QVariantAnimation(self)
        # 轮询已缩短到 120ms，入场动画再压到 200ms：最坏情况下「切行 + 可读」
        # 约 0.3s，和 QQ 音乐歌词页的换行观感接近；再短会显得生硬。
        self._line_anim.setDuration(self.theme_manager.duration("m_base"))
        self._line_anim.setStartValue(0.0)
        self._line_anim.setEndValue(1.0)
        self._line_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._line_anim.valueChanged.connect(self._on_line_anim)

        self._size_anim = QPropertyAnimation(self, b"size", self)
        self._size_anim.setDuration(self.theme_manager.duration("m_slow"))
        self._size_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._drag_offset = None
        self._req_id = 0
        self._retry_timer = QTimer(self)   # 歌词全部源失败后的延迟自动重试
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self._retry_fetch)
        self._retry_count = 0
        # ---- 歌词时间轴复审（2026-12-02）----
        # 取词那一刻的时长可能是上一首的（QQ 换曲瞬间实测），按错时长选出来的
        # 词会整首错下去。真时长到位后复审一次，对不上就后台重取。
        self._fit_key = None        # 已复审过的 (歌词 id, 整数时长)
        self._fit_dur = 0.0         # 上次复审用的时长（抖动 ≤2s 不重复算）
        self._refit_done = set()    # 已自动重取过的 "title|artist|整数时长"
        self._refit_old = None      # 自动重取前的那份歌词（重取更差时保留它）
        self._refit_req = None      # 「复审重取」那次请求的 req_id（供 _on_fetched 识别）
        self._net_down = False             # 最近一次抓取是否网络级失败（区分占位文案）
        self.roma = []                     # [[t, 罗马音], ...]（网易云 romalrc）
        self._roma_map = {}                # 行号 -> 罗马音文本
        self.panel = None           # SettingsPanel 惰性创建
        self._current_text = ""
        self._next_text = ""
        self._spans_cache = {}      # 行号 -> (text, spans)，避免每帧重算逐字时间轴
        self._fit_cache = {}        # 长句字号拟合缓存（见 _fit_font），播放态每帧都查
        self._sig_tick = 0          # 接管哨兵轮询计数（约每 15 帧查一次文件）
        self._cover_scaled = None   # 封面缩放缓存，避免每帧 SmoothTransformation
        self._cover_scaled_size = 0
        self._vinyl_ang = 0.0       # 黑胶旋转角
        self._vinyl_pix = None      # 黑胶中心标签缓存
        self._vinyl_pix_size = 0
        self._ctrl_t = 0.0          # 悬浮控制条透明度（0=隐藏）
        self._hover_cell = -1       # 指针停在控制条第几格（-1=都不在）
        self._flash_cell = -1       # 刚点下的那一格：留 120ms 的按压反馈
        self._hovered = False       # 鼠标是否悬停（悬停时窗口底部为控制条预留一行）
        self._layout_size = (0.0, 0.0)   # 上一次 _relayout 算出的内容尺寸（内容几何真相）
        self._ctrl_anim = QVariantAnimation(self)
        self._ctrl_anim.setDuration(self.theme_manager.duration("m_fast"))
        self._ctrl_anim.valueChanged.connect(self._on_ctrl_anim)
        self._ctrl_setting_up = False   # _animate_ctrl 装弹期间抑制启动脉冲

        self._vinyl_ts = time.monotonic()   # 黑胶按真实时间旋转，低帧率也不抖
        self._glow_ph = 0.0                 # 氛围光晕呼吸相位
        self._last_frame_pos = -1e9         # 上一帧的歌词位置（用于判断"画面是否真的变了"）
        self._gap_key = None                # 长空档淡化的缓存键：(行号, id(lines))
        self._gap_from = None               # 从第几秒开始淡（None = 本行不属于长空档）
        self._pause_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._pause_anim.setDuration(self.theme_manager.duration("m_slow"))
        self._pause_anim.setEasingCurve(QEasingCurve.InOutCubic)

        self.hotkeys = GlobalHotkeys(self)
        self.hotkeys.triggered.connect(self._on_hotkey)

        watcher.mediaChanged.connect(self._apply_media)
        watcher.ticked.connect(self._apply_tick)
        # seek() 跳转后要通知采集侧把时间轴锚点挪到目标（见 MediaWatcher.note_seek）
        self.watcher = watcher

        self.fetched.connect(self._on_fetched)
        self.cover_ready.connect(self._on_cover_ready)
        self.probe_done.connect(self._on_probe_done)
        self.autocal_done.connect(self._on_autocal_done)
        self.seek_done.connect(self._on_seek_done)
        # 5 秒一次的机会检查；真正读一次 UIA 的节流在 _maybe_auto_calibrate 里
        self._qc_timer = QTimer(self)
        self._qc_timer.setInterval(5000)
        self._qc_timer.timeout.connect(self._maybe_auto_calibrate)
        self._qc_timer.start()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_frame)
        self._timer.start(33)

        # 全屏检测走独立低频定时器：歌词被自动隐藏后 _timer 会停（见 hideEvent），
        # 藏在 _on_frame 里就永远等不到「退出全屏该回来了」。
        self._fs_timer = QTimer(self)
        self._fs_timer.setInterval(1000)
        self._fs_timer.timeout.connect(self._poll_fullscreen_hide)
        if self.hide_fullscreen:
            self._fs_timer.start()

        self._shadow = QGraphicsDropShadowEffect(self)
        self.setGraphicsEffect(self._shadow)
        self._apply_shadow()

        self._build_tray()
        self._apply_click_through()
        self._apply_display_mode()
        self.setWindowOpacity(self.opacity)
        self._setup_hotkeys()
        self._relayout()
        if self._restore_position():
            self._restore_position_done = True
        self._place_default_if_needed()

        self._zorder_timer = QTimer(self)
        self._zorder_timer.timeout.connect(self._assert_zorder)
        self._zorder_timer.start(900)

        # 同版本第二次启动（点任务栏/桌面图标）时，由这个轮询把主窗口叫起来，
        # 而不是让启动器把当前实例接管重启。
        _clear_wake()
        self._wake_timer = QTimer(self)
        self._wake_timer.timeout.connect(self._poll_wake)
        self._wake_timer.start(400)

        # 保活：确保有守护进程盯着自己（开机自启走 --supervise 时不会重复拉起）
        # 商店版 spawn_supervisor 内部会直接返回（MSIX 不允许执行包内 exe）
        if self.keepalive:
            spawn_supervisor()

        # 空闲自动进入氛围屏保
        self.saver = None
        self._idle_timer = QTimer(self)
        self._idle_timer.timeout.connect(self._check_idle)
        self._idle_timer.start(15000)

        watcher.activate()

        if self.start_in_player:
            QTimer.singleShot(120, self._open_player)

        # 首启欢迎：没有配置文件 = 第一次运行。普通启动会打开主播放器，
        # 但自启/迷你模式只显示歌词条；首启仍给一个明确的交互说明。
        # 等事件循环跑起来后再弹，避免挡住首帧。
        if not os.path.isfile(CONFIG_PATH):
            QTimer.singleShot(600, self._show_welcome)

    def _show_welcome(self):
        """弹首启欢迎窗；关掉后立刻落一份配置，保证只弹一次。"""
        try:
            dlg = WelcomeDialog(self)
            if dlg.exec() == QDialog.Accepted:
                self._open_panel()
        except Exception:
            log("welcome dialog failed:\n" + traceback.format_exc())
        finally:
            try:
                self.cfg["welcomed"] = True
                save_config(self.cfg)
            except Exception:
                pass

    # ---------------- 字体 ----------------

    def _px(self, v: float) -> float:
        """字号缩放：所有尺寸基准值统一走这里"""
        return v * self.font_scale

    def _font_cur(self, px: float) -> QFont:
        f = _font_with_fallback(self.font_family or _fonts.FONT_CUR)
        f.setPixelSize(max(8, int(round(px))))
        f.setBold(_fonts.CUR_BOLD and not self.font_family)
        return f

    def _font_reg(self, px: float) -> QFont:
        f = _font_with_fallback(self.font_family or _fonts.FONT_REG)
        f.setPixelSize(max(8, int(round(px))))
        return f

    def _font_med(self, px: float) -> QFont:
        f = _font_with_fallback(self.font_family or _fonts.FONT_MED)
        f.setPixelSize(max(8, int(round(px))))
        return f

    def _fit_font(self, make, base_px: float, text: str, avail: float,
                  min_ratio: float = 0.55):
        """长句自适应：按 5% 逐级缩小字号直到放得下（最低 55%），仍放不下再截断

        播放态每帧都会进来（逐字高亮要用字体度量），而同一行的输入几乎不变——
        最坏一轮要做 9 次 QFont 构造 + 文本整形，30fps 下是实打实的热点。
        用（字体函数, 基准字号, 文本, 可用宽) 做键缓存结果；字体族 / 字号变化时
        由 set_font_family / set_font_scale 清空。可用宽取整参与键值：亚像素
        差异带来的取舍变化 < 1px，被外层 elide 完全吸收。
        """
        key = (getattr(make, "__func__", make), round(base_px, 1),
               text, int(avail), min_ratio)
        hit = self._fit_cache.get(key)
        if hit is not None:
            return hit
        px = base_px
        found = None
        while px > base_px * min_ratio:
            f = make(px)
            if QFontMetrics(f).horizontalAdvance(text) <= avail:
                found = f
                break
            px -= max(1.0, base_px * 0.05)
        if found is not None:
            out = (found, QFontMetrics(found))
        else:
            f = make(px)
            out = (f, QFontMetrics(f))
        if len(self._fit_cache) > 12:          # 换行后旧键自然失效，兜底防涨
            self._fit_cache.clear()
        self._fit_cache[key] = out
        return out

    # ---------------- 位置 / 配置 ----------------

    def _margin(self) -> float:
        return {"native": MARGIN_N, "vinyl": MARGIN_V, "ios": MARGIN_IOS,
                "spotify": MARGIN_SP}.get(self.style_mode, MARGIN)

    def _apply_shadow(self):
        """主题特效策略：所有主题统一为「原生浮字」那套（不挂投影特效）

        原生浮字是最流畅的那个主题——它从 v2.4 起就关掉了 QGraphicsDropShadowEffect
        （省掉每帧的整窗高斯模糊重绘）。其余主题原本各带 16~26px 模糊，在无边框 +
        WA_TranslucentBackground 的窗口上等于每帧多走一遍模糊与合成，逐字动画会被拖住。
        所以这里统一成同一套逻辑：一律不启用投影，卡片靠自身渐变底 + 1px 描边分层。
        详见 `THEME_DROP_SHADOW`。
        """
        if not THEME_DROP_SHADOW:
            self._shadow.setEnabled(False)
            return
        sm = self.style_mode
        if sm == "native":
            self._shadow.setEnabled(False)
            return
        self._shadow.setEnabled(True)
        if sm == "vinyl":
            self._shadow.setBlurRadius(16)
            self._shadow.setOffset(0, 3)
            self._shadow.setColor(tints.black(130))
        elif sm == "glass":
            self._shadow.setBlurRadius(22)
            self._shadow.setOffset(0, 5)
            self._shadow.setColor(tints.black(150))
        else:  # ios / spotify 卡片
            self._shadow.setBlurRadius(26)
            self._shadow.setOffset(0, 7)
            self._shadow.setColor(tints.black(160))

    def _preset_point(self, key: str):
        """按预设算出窗口左上角坐标（相对屏幕安全区，任务栏/分辨率变了也贴得住）

        ⚠️ 用 self.screen() 而不是 primaryScreen()：多显示器下窗口当前在哪块屏，
        预设就该在哪块屏上算。
        旧实现写死 primaryScreen，导致用户在副屏用贴边/居中预设时，窗口会被
        move 回主屏（「自己跳回主屏」）；而 _current_position_key() 又按主屏坐标
        反查，副屏上的位置恒判为 free → 用户拖到副屏后位置也存不住语义。
        窗口未 show() 时 self.screen() 可能为 None，此时退到「鼠标所在屏」再退主屏。
        """
        scr = self.screen()
        if scr is None:
            scr = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        g = scr.availableGeometry()
        w, h, m = self.width(), self.height(), POSITION_MARGIN
        if key == "top":
            return g.x() + (g.width() - w) // 2, g.y() + m
        if key == "center":
            return g.x() + (g.width() - w) // 2, g.y() + (g.height() - h) // 2
        if key == "top_left":
            return g.x() + m, g.y() + m
        if key == "top_right":
            return g.x() + g.width() - w - m, g.y() + m
        if key == "bottom_left":
            return g.x() + m, g.y() + g.height() - h - m
        if key == "bottom_right":
            return g.x() + g.width() - w - m, g.y() + g.height() - h - m
        return g.x() + (g.width() - w) // 2, g.y() + g.height() - h - m   # bottom

    def _apply_position_preset(self, key: str):
        """套用一个位置预设（借鉴 FluentFlyout 的浮层位置定制）"""
        if key not in POSITION_PRESET_NAMES:
            return
        self.pos_preset = key
        self.move(*self._preset_point(key))
        self._restore_position_done = True
        self._save_position()

    def _current_position_key(self) -> str:
        """当前窗口位置对应哪个预设；对不上就是 free（用户自己拖的）"""
        p = self.pos()
        for key, _name in POSITION_PRESETS:
            x, y = self._preset_point(key)
            if abs(p.x() - x) <= 4 and abs(p.y() - y) <= 4:
                return key
        return POS_FREE

    def _restore_position(self):
        preset = self.cfg.get("pos_preset")
        if preset in POSITION_PRESET_NAMES:      # 预设位置优先：跟着当前屏幕重新算
            self.pos_preset = preset
            self.move(*self._preset_point(preset))
            return True
        self.pos_preset = POS_FREE
        x, y = self.cfg.get("x"), self.cfg.get("y")
        if isinstance(x, int) and isinstance(y, int):
            self.move(x, y)
            self._clamp_into_screen()            # 换显示器/分辨率后存的坐标可能在屏幕外
            return True
        return False

    def _place_default_if_needed(self):
        if self._restore_position_done:
            return
        self.pos_preset = "bottom"
        self.move(*self._preset_point("bottom"))
        self._restore_position_done = True

    def _save_position(self):
        self.cfg.update(x=self.x(), y=self.y(), click_through=self.click_through,
                        show_cover=self.show_cover, style=self.style_mode,
                        display_mode=self.display_mode, font_scale=self.font_scale,
                        font_family=self.font_family, opacity=self.opacity,
                        offset=self.offset, anim_style=self.anim_style,
                        show_trans=self.show_trans, glow=self.glow,
                        pause_fade=self.pause_fade, show_time=self.show_time,
                        locked=self.locked, hotkeys=self.hotkeys_on,
                        keepalive=self.keepalive, idle_saver=self.idle_saver,
                        idle_min=self.idle_min, saver_idle_only=self.saver_idle_only,
                        saver_style=self.saver_style, pos_preset=self.pos_preset,
                        color_mode=self.color_mode, color_theme=self.color_theme,
                        hide_fullscreen=self.hide_fullscreen,
                        hide_from_capture=self.hide_from_capture,
                        listen_stats=bool(self.cfg.get("listen_stats", True)),
                        open_player_on_start=bool(
                            self.cfg.get("open_player_on_start", True)))
        save_config(self.cfg)

    # ---------------- 显示模式：常驻桌面 / 置顶悬浮 ----------------

    def _apply_display_mode(self):
        # setWindowFlag 会隐式隐藏窗口，必须先记录可见状态再恢复，否则切换后直接消失
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, self.display_mode == "topmost")
        if was_visible:
            self.show()

    def _toggle_display_mode(self):
        self.display_mode = "topmost" if self.display_mode == "desktop" else "desktop"
        self._apply_display_mode()
        self._save_position()
        self._notify(_tr("桌面歌词"),
                              "已切换为：%s" % (_tr("置顶悬浮（覆盖窗口）") if self.display_mode == "topmost"
                                              else _tr("常驻桌面（不遮挡窗口）")),
                              QSystemTrayIcon.Information, 1500)

    def _assert_zorder(self):
        """常驻桌面模式：把窗口压到其它普通窗口之下（仍在壁纸/图标之上）"""
        if self.display_mode != "desktop" or not self.isVisible():
            return
        try:
            if self.isMinimized():
                self.setWindowState(Qt.WindowNoState)
            hwnd = int(self.winId())
            HWND_BOTTOM, SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 1, 0x1, 0x2, 0x10
            ctypes.windll.user32.SetWindowPos(hwnd, HWND_BOTTOM, 0, 0, 0, 0,
                                              SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
        except Exception:
            pass

    # ---------------- 托盘 ----------------

    def _build_tray(self):
        self.tray = QSystemTrayIcon(make_app_icon(), self)
        self.tray.setToolTip(_tr("桌面歌词"))
        menu = QMenu()

        act_panel = QAction(make_menu_icon("gear"), _tr("设置面板…"), menu)
        act_panel.triggered.connect(lambda *_: self._open_settings())
        act_player = QAction(_tr("打开播放器"), menu)
        act_player.triggered.connect(self._open_player)
        act_report = QAction(_tr("听歌报告"), menu)
        act_report.triggered.connect(self._open_report)
        act_show = QAction(_tr("显示 / 隐藏歌词"), menu)
        act_show.triggered.connect(self._toggle_visible)
        act_refetch = QAction(make_menu_icon("refresh"), _tr("重新获取歌词"), menu)
        act_refetch.triggered.connect(self._refresh_lyrics)
        # 校准紧挨着「重新获取歌词」：用户遇到进度不对时，第一反应就是点这里，
        # 不该再翻「歌词偏移」二级菜单。只读一次 QQ 音乐窗口，不常驻、不轮询。
        act_calib = QAction(make_menu_icon("refresh"), _tr("按播放器界面校准进度"), menu)
        act_calib.triggered.connect(lambda *_: self._calibrate_from_qq())
        # 疑似错配时的补救入口：只认当前歌手这一版，宁可没歌词也不给同名歌的词
        act_refetch_strict = QAction(make_menu_icon("refresh"),
                                     _tr("重新获取（只认当前歌手）"), menu)
        act_refetch_strict.triggered.connect(
            lambda: self._refresh_lyrics(strict_artist=True))
        menu.addSeparator()

        # 播放控制（一键直达，不用多点）
        m_play = menu.addMenu(_tr("播放控制"))
        self._a_play = None
        for text, cmd, ico in ((_tr("上一首"), "prev", "prev"),
                               (_tr("播放 / 暂停"), "toggle",
                                "pause" if self.status == "PLAYING" else "play"),
                               (_tr("下一首"), "next", "next")):
            a = m_play.addAction(make_menu_icon(ico), text)
            a.triggered.connect(lambda _=False, c=cmd: self.media_command(c))
            if cmd == "toggle":
                self._a_play = a

        m_style = menu.addMenu(_tr("样式"))
        self._style_actions = {}
        for key, name in STYLE_NAMES.items():
            a = m_style.addAction(_tr(name))
            a.setCheckable(True)
            a.triggered.connect(lambda _=False, k=key: self.set_style_mode(k))
            self._style_actions[key] = a

        # 配色主题（v2.0）：托盘快捷换肤，每项带自己的双色渐变小图标
        m_color = menu.addMenu(_tr("歌词强调色"))
        self._color_auto_action = m_color.addAction(_tr("封面取色（自动）"))
        self._color_auto_action.setCheckable(True)
        self._color_auto_action.triggered.connect(lambda: self.set_color_mode("auto"))
        m_color.addSeparator()
        self._color_actions = {}
        for tid, name, tc1, tc2 in COLOR_THEMES:
            a = m_color.addAction(theme_menu_icon(tc1, tc2), _tr(name))
            a.setCheckable(True)
            a.triggered.connect(lambda _=False, k=tid: self.apply_color_theme(k))
            self._color_actions[tid] = a

        m_dm = menu.addMenu(_tr("显示模式"))
        self._a_desktop = m_dm.addAction(_tr("常驻桌面（不遮挡窗口）"))
        self._a_desktop.setCheckable(True)
        self._a_desktop.triggered.connect(lambda: self.set_display_mode("desktop"))
        self._a_top = m_dm.addAction(_tr("置顶悬浮（覆盖窗口）"))
        self._a_top.setCheckable(True)
        self._a_top.triggered.connect(lambda: self.set_display_mode("topmost"))

        act_fs = menu.addAction(_tr("全屏应用时隐藏歌词"))
        act_fs.setCheckable(True)
        act_fs.setChecked(self.hide_fullscreen)
        act_fs.triggered.connect(
            lambda _=False, a=act_fs: self.set_hide_fullscreen(a.isChecked()))
        self._a_fs = act_fs

        act_cap = menu.addAction(_tr("截屏/录屏时隐藏歌词"))
        act_cap.setCheckable(True)
        act_cap.setChecked(self.hide_from_capture)
        act_cap.triggered.connect(
            lambda _=False, a=act_cap: self.set_hide_from_capture(a.isChecked()))
        if not _capture.supported():
            act_cap.setEnabled(False)
            act_cap.setToolTip(_tr("当前系统不支持隐藏截图（需 Windows 10 2004 或更新）"))
        self._a_cap = act_cap

        # 歌词
        m_lyr = menu.addMenu(_tr("歌词"))
        act_cover = QAction(_tr("显示专辑封面"), menu)
        act_cover.setCheckable(True)
        act_cover.triggered.connect(self._toggle_cover)
        act_trans = QAction(_tr("显示翻译 / 音译"), menu)
        act_trans.setCheckable(True)
        act_trans.triggered.connect(lambda: self.set_show_trans(act_trans.isChecked()))
        act_roma = QAction(_tr("显示罗马音（日韩歌）"), menu)
        act_roma.setCheckable(True)
        act_roma.setChecked(self.show_roma)
        act_roma.triggered.connect(lambda: self.set_show_roma(act_roma.isChecked()))
        act_t2s = QAction(_tr("歌词繁体→简体"), menu)
        act_t2s.setCheckable(True)
        act_t2s.setChecked(self.lyric_t2s)
        act_t2s.triggered.connect(lambda: self.set_lyric_conv("t2s", act_t2s.isChecked()))
        act_s2t = QAction(_tr("歌词简体→繁体"), menu)
        act_s2t.setCheckable(True)
        act_s2t.setChecked(self.lyric_s2t)
        act_s2t.triggered.connect(lambda: self.set_lyric_conv("s2t", act_s2t.isChecked()))
        self._a_off_title = m_lyr.addAction(_tr("偏移 %+.1fs（正值为提前）") % self.offset)
        self._a_off_title.setEnabled(False)
        a_early = m_lyr.addAction(_tr("提前 0.5 秒"))
        a_early.triggered.connect(lambda: self.set_offset(self.offset + 0.5))
        a_late = m_lyr.addAction(_tr("延后 0.5 秒"))
        a_late.triggered.connect(lambda: self.set_offset(self.offset - 0.5))
        a_zero = m_lyr.addAction(_tr("偏移归零"))
        a_zero.triggered.connect(lambda: self.set_offset(0.0))
        m_lyr.addSeparator()
        m_lyr.addAction(act_cover)
        m_lyr.addAction(act_trans)
        m_lyr.addAction(act_roma)
        m_lyr.addSeparator()
        m_lyr.addAction(act_t2s)
        m_lyr.addAction(act_s2t)

        # 悬浮窗
        m_float = menu.addMenu(_tr("悬浮窗"))
        act_ct = QAction(_tr("鼠标点击穿透"), menu)
        act_ct.setCheckable(True)
        act_ct.triggered.connect(self._toggle_click_through)
        act_lock = QAction(_tr("锁定位置（禁止拖动）"), menu)
        act_lock.setCheckable(True)
        act_lock.triggered.connect(lambda: self.set_locked(act_lock.isChecked()))
        act_glow = QAction(_tr("氛围光晕"), menu)
        act_glow.setCheckable(True)
        act_glow.triggered.connect(lambda: self.set_glow(act_glow.isChecked()))
        act_pfade = QAction(_tr("暂停自动淡出"), menu)
        act_pfade.setCheckable(True)
        act_pfade.triggered.connect(lambda: self.set_pause_fade(act_pfade.isChecked()))
        act_time = QAction(_tr("显示进度时间"), menu)
        act_time.setCheckable(True)
        act_time.triggered.connect(lambda: self.set_show_time(act_time.isChecked()))
        for a in (act_ct, act_lock, act_glow, act_pfade, act_time):
            m_float.addAction(a)

        # 摆放位置（借鉴 FluentFlyout 的浮层位置定制）
        self._build_pos_menu(menu, track=True)

        # 氛围屏保
        m_saver = menu.addMenu(_tr("氛围屏保"))
        act_saver = QAction(_tr("立即进入（黑底）"), menu)
        act_saver.triggered.connect(lambda: self.open_saver())
        act_saver_auto = QAction(_tr("空闲自动进入"), menu)
        act_saver_auto.setCheckable(True)
        act_saver_auto.triggered.connect(lambda: self.set_idle_saver(act_saver_auto.isChecked()))
        m_saver.addAction(act_saver)
        m_saver.addAction(act_saver_auto)
        m_saver.addSeparator()
        # 屏保风格
        m_saver_style = m_saver.addMenu(_tr("风格"))
        self._saver_style_actions = {}
        for key, name in (("particle", _tr("3D 粒子（星云）")), ("minimal", _tr("极简时钟")),
                          ("bars", _tr("音浪")), ("orbits", _tr("星轨"))):
            a = m_saver_style.addAction(name)
            a.setCheckable(True)
            a.triggered.connect(lambda _=False, k=key: self.set_saver_style(k))
            self._saver_style_actions[key] = a
        m_saver.addSeparator()
        for m in (3, 5, 10, 15, 20, 30, 45, 60):
            a = m_saver.addAction(_tr("空闲 %d 分钟触发") % m)
            a.triggered.connect(lambda _=False, mm=m: (self.set_idle_saver(True),
                                                       self.set_idle_min(mm)))

        # 系统
        m_sys = menu.addMenu(_tr("系统"))
        act_auto = QAction(_tr("开机自启（系统设置）") if STORE_MODE else _tr("开机自启"), menu)
        if STORE_MODE:
            # 商店版：自启由 startupTask + 系统「启动」设置页管理，这里只做跳转
            act_auto.triggered.connect(lambda: open_startup_settings())
        else:
            act_auto.setCheckable(True)
            act_auto.triggered.connect(self._toggle_autostart)
        act_keep = QAction(_tr("进程保活（崩溃自动拉起）"), menu)
        act_keep.setCheckable(True)
        act_keep.triggered.connect(lambda: self.set_keepalive(act_keep.isChecked()))
        if STORE_MODE:
            act_keep.setVisible(False)      # 商店版没有保活（见 spawn_supervisor 注释）
        act_hk = QAction(_tr("全局快捷键"), menu)
        act_hk.setCheckable(True)
        act_hk.triggered.connect(lambda: self.set_hotkeys(act_hk.isChecked()))
        act_about = QAction(_tr("关于…"), menu)
        act_about.triggered.connect(self._about)
        m_sys.addAction(act_auto)
        m_sys.addAction(act_keep)
        m_sys.addAction(act_hk)
        m_sys.addSeparator()
        m_sys.addAction(act_about)

        act_quit = QAction(make_menu_icon("quit"), _tr("退出"), menu)
        act_quit.triggered.connect(self._quit)

        menu.addAction(act_panel)
        menu.addAction(act_player)
        menu.addAction(act_report)
        menu.addAction(act_show)
        menu.addAction(act_refetch)
        menu.addAction(act_calib)
        # 只有当前确实是错配（已显示同名歌的词）时，才露出「只认这一版」——
        # 平时不加这个菜单项，避免「总是只有一版可选」的功能看起来像 bug。
        if getattr(self, "singer_mismatch", False):
            menu.addAction(act_refetch_strict)
        menu.addSeparator()
        menu.addMenu(m_play)
        menu.addMenu(m_style)
        menu.addMenu(m_dm)
        menu.addMenu(m_lyr)
        menu.addMenu(m_float)
        menu.addMenu(m_sys)
        menu.addSeparator()
        menu.addAction(act_quit)

        self._a_ct = act_ct
        self._a_cover = act_cover
        self._a_trans = act_trans
        self._a_lock = act_lock
        self._a_glow = act_glow
        self._a_pfade = act_pfade
        self._a_time = act_time
        self._a_auto = act_auto
        self._a_hk = act_hk
        self._a_keep = act_keep
        self._a_saver_auto = act_saver_auto
        menu.aboutToShow.connect(self._sync_tray_menu)
        menu.setStyleSheet(menu_qss(self.accent1, self._current_theme()))
        self._tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: self._toggle_visible() if reason == QSystemTrayIcon.Trigger else None)
        self.tray.show()

    def _sync_tray_menu(self):
        """托盘菜单每次弹出前刷新勾选状态"""
        # 播放 / 暂停那一项的图标跟着状态走（托盘菜单是常驻对象，不重建）
        if getattr(self, "_a_play", None) is not None:
            self._a_play.setIcon(make_menu_icon(
                "pause" if self.status == "PLAYING" else "play"))
        for k, a in self._style_actions.items():
            a.setChecked(self.style_mode == k)
        self._a_desktop.setChecked(self.display_mode == "desktop")
        self._a_top.setChecked(self.display_mode == "topmost")
        self._a_ct.setChecked(self.click_through)
        if getattr(self, "_a_fs", None) is not None:
            self._a_fs.setChecked(self.hide_fullscreen)
        if getattr(self, "_a_cap", None) is not None:
            self._a_cap.setChecked(self.hide_from_capture)
        self._a_cover.setChecked(self.show_cover)
        self._a_trans.setChecked(self.show_trans)
        self._a_lock.setChecked(self.locked)
        self._a_glow.setChecked(self.glow)
        # 氛围光晕只有黑胶样式画得出来（其余卡片样式几乎铺满窗口，外圈光只会
        # 变成卡片边上一圈色边），置灰而不是留个勾了没反应的开关
        self._a_glow.setEnabled(self.glow_usable())
        self._a_pfade.setChecked(self.pause_fade)
        self._a_time.setChecked(self.show_time)
        if not STORE_MODE:      # 商店版该项不可勾选（跳转到系统设置），没有 checked 状态
            self._a_auto.setChecked(autostart_enabled())
        self._a_hk.setChecked(self.hotkeys_on)
        self._a_keep.setChecked(self.keepalive)
        self._a_saver_auto.setChecked(self.idle_saver)
        for k, a in self._saver_style_actions.items():
            a.setChecked(self.saver_style == k)
        cur_pos = self._current_position_key()
        for k, a in getattr(self, "_pos_actions", {}).items():
            a.setChecked(k == cur_pos)
        if getattr(self, "_a_pos_free", None) is not None:
            self._a_pos_free.setChecked(cur_pos == POS_FREE)
        self._a_off_title.setText(_tr("偏移 %+.1fs（正值为提前）") % self.offset)

    def _toggle_autostart(self):
        on = not autostart_enabled()
        if set_autostart(on):
            self._notify(_tr("桌面歌词"), _tr("已开启开机自启") if on else _tr("已关闭开机自启"),
                                  QSystemTrayIcon.Information, 1500)

    def _about(self):
        # 用 styled_message 而不是 QMessageBox.about()：静态方法起的是系统原生白底对话框，
        # 不继承任何皮肤，会跟整个深色 UI 格格不入。
        #
        # 能力清单按运行环境如实描述（商店策略 10.1.1：元数据/界面都不得宣称
        # 产品不具备的功能）：商店版没有进程保活（MSIX 不允许拉包内 exe），
        # 也不能从应用内更新，所以这两项不能出现在商店版的「关于」里。
        if STORE_MODE:
            abilities = _tr("柔和描边（浅色/深色壁纸都清晰）· 开机自启（系统「启动」设置里开关）· 全局快捷键（默认关闭）\n")
            tail = _tr("全局快捷键（Ctrl+Alt+…）：P 播放/暂停 · , / . 上下首 · ")
        else:
            abilities = _tr("柔和描边（浅色/深色壁纸都清晰）· 开机自启 · 进程保活 · 全局快捷键（默认关闭）\n")
            tail = _tr("全局快捷键（Ctrl+Alt+…）：P 播放/暂停 · , / . 上下首 · ")
        styled_message(
            self, _tr("关于 桌面歌词"),
            _tr("桌面歌词") + " v%s" % APP_VERSION,
            _tr("跟随系统媒体播放的卡拉OK歌词播放器 + 桌面悬浮条\n") +
            _tr("播放器主界面 · 全屏歌词舞台 · 播放历史 · 本机听歌报告\n") +
            _tr("5 种悬浮样式 · 9 种逐字动画 · 14 款配色主题（封面自动取色 / 固定主题）\n") +
            _tr("翻译歌词 · 氛围光晕 · 字体库（免费商用字体一键下载）\n") +
            _tr("4 种氛围屏保（黑底防烧屏）· 摆放位置预设（7 个锚点，换分辨率也贴边）\n") +
            _tr("多源并行抓词 · 启动约 0.2s · 隐藏后不占 CPU\n") +
            abilities +
            "\n" +
            _tr("歌词取自各音乐平台公开接口，与上述平台无从属或合作关系\n") +
            _tr("歌词引擎与优化借鉴 Lyricify-Lyrics-Helper（Apache-2.0）。\n") +
            _tr("第三方来源与许可详见安装目录下的 LICENSE-THIRD-PARTY.txt\n\n") +
            tail +
            _tr("[ / ] 歌词偏移 · L 显示隐藏 · S 设置 · T 样式 · D 显示模式\n") +
            _tr("G 锁定位置 · B 氛围屏保 · O 打开播放器"),
            accent=self.accent1)

    # ---------------- 氛围屏保 ----------------

    def _check_idle(self):
        """空闲到达阈值时自动进入氛围屏保；锁屏时不重复起（Windows 自己会息屏）"""
        if not self.idle_saver or self.saver is not None:
            return
        if session_locked():
            return
        if idle_seconds() >= self.idle_min * 60:
            self.open_saver(auto=True)

    def open_saver(self, auto: bool = False):
        if self.saver is not None:
            self.saver.raise_()
            return
        self.saver = AmbientSaver(self)
        self.saver.finished.connect(self._on_saver_closed)
        self.saver.start()
        if not auto:
            self._notify(_tr("桌面歌词"), _tr("氛围屏保已开启 · 按任意键或点击退出"),
                                  QSystemTrayIcon.Information, 1800)

    def _on_saver_closed(self):
        self.saver = None

    def close_saver(self):
        if self.saver is not None:
            self.saver.finish()

    def _toggle_visible(self):
        showing = self.isHidden()
        self.setVisible(showing)
        if showing:
            # 全屏中用户还坚持手动调出歌词：本轮全屏尊重他，不再自动藏。
            self._fs_hidden = False
            if self.hide_fullscreen and self._fs_fullscreen_now():
                self._fs_suppress = True
        else:
            self._fs_hidden = False
        self._save_position()

    def _fs_fullscreen_now(self) -> bool:
        try:
            return bool(_fullscreen.foreground_fullscreen(
                os.getpid(), int(self.winId())))
        except Exception:
            return False

    def _poll_fullscreen_hide(self):
        """低频巡检：进了全屏就藏，退了就回来；用户手动覆盖优先。"""
        if not self.hide_fullscreen:
            return
        fg = self._fs_fullscreen_now()
        if self._fs_suppress:
            if not fg:
                self._fs_suppress = False
            return
        if fg:
            if self.isVisible():
                self._fs_hidden = True
                self.hide()
        elif self._fs_hidden:
            self._fs_hidden = False
            self.show()

    def set_hide_fullscreen(self, on: bool):
        self.hide_fullscreen = bool(on)
        if self.hide_fullscreen:
            self._fs_timer.start()
            self._poll_fullscreen_hide()      # 勾上就立刻生效，不等下一个 tick
        else:
            self._fs_timer.stop()
            self._fs_suppress = False
            if self._fs_hidden:
                self._fs_hidden = False
                self.show()
        self._save_position()

    def _apply_capture_affinity(self) -> bool:
        """把当前窗口的截屏可见性同步给系统；关闭时总是尝试清除。"""
        try:
            hwnd = int(self.winId())
        except Exception:
            return False
        if not getattr(self, "hide_from_capture", False):
            _capture.set_capture_hidden(hwnd, False)
            return True
        return _capture.set_capture_hidden(hwnd, True)

    def set_hide_from_capture(self, on: bool) -> bool:
        """截屏/录屏时隐藏歌词；系统不支持就回滚，不留下假开关。"""
        self.hide_from_capture = bool(on)
        ok = self._apply_capture_affinity()
        if self.hide_from_capture and not ok:
            self.hide_from_capture = False
            self._apply_capture_affinity()
            self._notify(_tr("截屏隐藏"),
                         _tr("当前系统不支持隐藏截图（需 Windows 10 2004 或更新）"))
            self._sync_tray_menu()
            return False
        self._save_position()
        return True

    def _toggle_click_through(self):
        self.click_through = not self.click_through
        self._apply_click_through()
        self._save_position()

    def _apply_click_through(self):
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowTransparentForInput, self.click_through)
        if was_visible:
            self.show()

    def _toggle_cover(self):
        self.show_cover = not self.show_cover
        self._save_position()
        self._relayout()

    def _toggle_style(self):
        order = list(STYLE_NAMES.keys())
        self.style_mode = order[(order.index(self.style_mode) + 1) % len(order)]
        self._apply_shadow()
        self._save_position()
        self._relayout()

    def _reset_position(self):
        self.cfg.pop("x", None)
        self.cfg.pop("y", None)
        self._restore_position_done = False
        self._place_default_if_needed()
        self._save_position()

    def _set_pos_free(self):
        """标记为自由摆放：只记住当前坐标，不再跟着预设走"""
        self.pos_preset = POS_FREE
        self._save_position()

    def _build_pos_menu(self, parent, track: bool = False):
        """「摆放位置」子菜单（借鉴 FluentFlyout 的可定制浮层位置）

        选中项按当前窗口位置反查，所以手动拖过之后会自动落到"自由摆放"上。
        track=True 时把 action 存起来，供托盘菜单弹出前刷新勾选（右键菜单每次重建，不用存）。
        """
        m = parent.addMenu(_tr("摆放位置"))
        cur = self._current_position_key()
        seen = {}
        for key, name in POSITION_PRESETS:
            a = QAction(_tr(name), m)
            a.setCheckable(True)
            a.setChecked(key == cur)
            a.triggered.connect(lambda _checked=False, k=key: self._apply_position_preset(k))
            m.addAction(a)
            seen[key] = a
        m.addSeparator()
        a_free = QAction(_tr("自由摆放（记住当前位置）"), m)
        a_free.setCheckable(True)
        a_free.setChecked(cur == POS_FREE)
        a_free.triggered.connect(self._set_pos_free)
        m.addAction(a_free)
        m.addSeparator()
        a_reset = QAction(_tr("重置为默认位置"), m)
        a_reset.triggered.connect(self._reset_position)
        m.addAction(a_reset)
        if track:
            self._pos_actions = seen
            self._a_pos_free = a_free
        return m

    def _quit(self):
        try:
            self.listen_tracker.flush(final=True)
        except Exception:
            pass
        self._save_position()
        # 主动退出＝真的退出：先写停机哨兵，免得守护进程把「正常退出」当成崩溃又拉起来
        if self.keepalive or supervisor_alive():
            stop_supervisor()
        try:
            self.hotkeys.unregister()
        except Exception:
            pass
        self.tray.hide()
        QApplication.quit()

    # ---------------- 设置项（面板 / 菜单共用） ----------------

    def set_font_scale(self, v: float):
        self.font_scale = min(2.0, max(0.5, v))
        self._fit_cache.clear()
        self._save_position()
        self._relayout()

    def set_font_family(self, name: str):
        self.font_family = name or ""
        self._fit_cache.clear()      # 字体族变了，旧度量全部作废
        self._save_position()
        self._relayout()

    def set_opacity(self, v: float):
        self.opacity = min(1.0, max(0.3, v))
        self._apply_pause_opacity(anim=False)
        self._save_position()

    def set_offset(self, v: float):
        self.offset = min(OFFSET_LIMIT, max(-OFFSET_LIMIT, v))
        self._save_position()

    def remember_song_offset(self):
        """把「全局偏移」转存成「本曲偏移」。

        总偏移保持不变，但从此只对这一首生效 —— 换歌不会再被上一首的调整
        带偏。全局偏移同时归零，避免两处叠加成两倍。
        """
        song = self.song or {}
        if not song.get("title"):
            return
        dur = self.duration or song.get("duration")
        total = self.offset + self.song_offset
        if abs(total) < 0.05:
            self.clear_song_offset()
            return
        if not _song_offset.put(song, dur, total):
            self._notify(_tr("单曲偏移"), _tr("保存失败，检查磁盘权限"))
            return
        self.song_offset = total
        self.offset = 0.0
        self._save_position()
        self._notify(_tr("单曲偏移"),
                     _tr("%s：已记住 %+.1fs") % (song.get("title"), total))
        self.update()

    def clear_song_offset(self):
        song = self.song or {}
        if song.get("title"):
            _song_offset.clear(song, self.duration or song.get("duration"))
        self.song_offset = 0.0
        self.update()

    def set_anim_style(self, key: str):
        if key in ANIM_STYLES:
            self.anim_style = key
            self._line_t = 1.0
            self._save_position()
            self.update()

    def _resolve_accent(self):
        """按配色模式决定主副色：auto=封面取色 / fixed=固定主题色板（v2.0）。

        封面更新与设置面板的主题切换统一走这一个出口，保证 bg_color / 光晕 /
        面板 / 托盘菜单的联动只有一条路径，不会出现两处各改各的。
        """
        if self.color_mode == "fixed":
            t = COLOR_THEME_MAP.get(self.color_theme) or COLOR_THEMES[0]
            self.color_theme = t[0]
            self.accent1 = QColor(t[2])
            self.accent2 = QColor(t[3])
        else:
            self.accent1, self.accent2 = extract_accent(self.cover_pix)
        self.bg_color = pill_bg_color(self.accent1)
        self._apply_accent_ui()
        self._sync_color_menu()

    def _sync_color_menu(self):
        """托盘「配色主题」子菜单的勾选态跟随当前配色（托盘未建好时静默跳过）"""
        acts = getattr(self, "_color_actions", None)
        auto = getattr(self, "_color_auto_action", None)
        if not acts or auto is None:
            return
        fixed = self.color_mode == "fixed"
        auto.setChecked(not fixed)
        for tid, a in acts.items():
            a.setChecked(fixed and tid == self.color_theme)

    def set_color_mode(self, mode: str):
        """切换配色来源：auto（封面取色）/ fixed（固定主题）"""
        if mode in ("auto", "fixed") and mode != self.color_mode:
            self.color_mode = mode
            self._resolve_accent()
            self._save_position()

    def apply_color_theme(self, tid: str):
        """点选色板 = 想用这个颜色：直接切到固定主题模式并应用"""
        if tid not in COLOR_THEME_MAP:
            return
        self.color_mode = "fixed"
        self.color_theme = tid
        self._resolve_accent()
        self._save_position()

    def _apply_accent_ui(self):
        """封面主色变化后，同步面板与托盘菜单的配色"""
        if getattr(self, "panel", None) is not None:
            self.panel.set_content_accent(self.accent1)
        # The embedded settings page owns a second panel instance; without this
        # its switches/segments keep the previous accent after cover recoloring.
        player = getattr(self, "main_player", None)
        embedded = getattr(player, "settings_page", None)
        if embedded is not None and getattr(embedded, "panel", None) is not None:
            embedded.panel.set_content_accent(self.accent1)
        try:
            self._tray_menu.setStyleSheet(menu_qss(self.accent1, self._current_theme()))
        except Exception:
            pass

    def _setup_theme_manager(self):
        """Create the process-wide theme source before any window exists."""
        from shiboken6 import isValid

        manager = getattr(self, "theme_manager", None)
        if manager is not None and not isValid(manager):
            manager = None
        if manager is None:
            theme_id = str(self.cfg.get("theme_id") or "ink")
            appearance = str(self.cfg.get("appearance") or "system")
            if theme_id not in ui_theme.THEMES:
                theme_id = "ink"
            if appearance not in ui_theme.APPEARANCES:
                appearance = "system"
            manager = ui_theme.ThemeManager(
                theme_id,
                appearance,
                self,
                reduce_motion=None,      # None = 跟随系统「减少动画」设置
            )
            manager.changed.connect(self._on_theme_changed)
            self.theme_manager = manager
        return manager

    def _on_theme_changed(self, theme):
        """Refresh chrome that exists without a player window."""
        try:
            self._tray_menu.setStyleSheet(menu_qss(self.accent1, theme))
        except Exception:
            pass
        panel = getattr(self, "panel", None)
        if panel is not None:
            try:
                panel.set_theme(theme)
            except (RuntimeError, AttributeError):
                pass

    def _current_theme(self):
        """Active ui_theme.Theme for chrome surfaces (menus/dialogs/panels).

        Returns None when no ThemeManager has been attached yet (very early
        startup); callers fall back to the classic dark literal QSS then.
        """
        manager = getattr(self, "theme_manager", None)
        if manager is None:
            return None
        try:
            return manager.current()
        except Exception:
            return None

    def set_style_mode(self, mode: str):
        if mode in STYLE_NAMES and mode != self.style_mode:
            self.style_mode = mode
            self.cfg["ui_style_user_picked"] = True   # 用户主动选的样式，之后不再被默认迁移覆盖
            self._apply_shadow()
            # 切换主题后文字度量 / 可用宽度会变，旧缓存会让高亮错位或「只亮前几个字」；
            # 同时复位切行动画，避免上一行的入场动画卡在 0（整行透明 = 看似冻结）
            self._spans_cache.clear()
            self._line_t = 1.0
            if self.cur_idx >= 0 and self.lines:
                self._line_anim.stop()
                self._line_anim.start()
            self._save_position()
            self._relayout()
            self.update()

    def set_display_mode(self, mode: str):
        if mode in ("desktop", "topmost") and mode != self.display_mode:
            self.display_mode = mode
            self._apply_display_mode()
            self._save_position()

    def set_show_cover(self, on: bool):
        self.show_cover = bool(on)
        self._save_position()
        self._relayout()

    def set_click_through(self, on: bool):
        self.click_through = bool(on)
        self._apply_click_through()
        self._save_position()

    def set_show_trans(self, on: bool):
        self.show_trans = bool(on)
        self._trans_map = self._build_trans_map() if self.show_trans else {}
        self._save_position()
        self._relayout()

    def set_show_roma(self, on: bool):
        self.show_roma = bool(on)
        self._roma_map = self._build_roma_map()
        self._save_position()
        self._relayout()

    def set_ui_lang(self, lang: str):
        """界面语言切换：存配置 → 全局 _tr 换表 → 重建托盘菜单/设置面板。

        其余用户可见文本分三类自然刷新：右键菜单/消息框每次弹出重建、
        歌词占位文案每帧重算、常驻窗口（关于/更新/欢迎）重开即换新语言。
        """
        if lang not in UI_LANGS:
            lang = "auto"
        self.cfg["ui_lang"] = lang
        save_config(self.cfg)
        set_ui_lang(lang)
        self.retranslate_ui()
        self._notify(_tr("桌面歌词"), _tr("界面语言（立即生效）"),
                              QSystemTrayIcon.Information, 2600)

    def retranslate_ui(self):
        """语言切换后重建常驻 UI：托盘菜单重建 + 设置面板销毁待重建。"""
        old_menu = self.tray.contextMenu()
        self._build_tray()
        if old_menu is not None:
            old_menu.deleteLater()
        if self.panel is not None:
            try:
                self.panel.close()
                self.panel.deleteLater()
            except Exception:
                pass
            self.panel = None
        player = getattr(self, "main_player", None)
        if player is not None:
            try:
                player.retranslate_ui()
            except Exception:
                pass

    def set_lyric_conv(self, kind: str, on: bool):
        """繁简显示转换开关（t2s / s2t），两者互斥——开一个必关另一个。

        只影响显示层：缓存与 _lyric_raw 永远存原始文本，关闭/切换即还原。
        """
        if kind == "t2s":
            self.lyric_t2s = bool(on)
            if on:
                self.lyric_s2t = False
        else:
            self.lyric_s2t = bool(on)
            if on:
                self.lyric_t2s = False
        self._save_position()
        self._apply_lyric_conv()
        self._trans_map = self._build_trans_map()
        self._roma_map = self._build_roma_map()
        self._spans_cache.clear()
        self._reset_line_state()
        self._relayout()

    def _apply_lyric_conv(self):
        """按当前选项重算显示层文本（从 _lyric_raw 还原后再转换，幂等可逆）。"""
        raw = getattr(self, "_lyric_raw", None)
        if raw is None:
            return
        self.lines, self.words, self.trans, self.roma = raw
        if self.lyric_t2s == self.lyric_s2t:
            return
        conv = to_simplified if self.lyric_t2s else to_traditional
        self.lines = [[t, conv(txt)] for t, txt in self.lines]
        self.trans = [[t, conv(txt)] for t, txt in self.trans]
        self.roma = [[t, conv(txt)] for t, txt in self.roma]
        self.words = {i: [[t, d, conv(c)] for t, d, c in chunks]
                      for i, chunks in self.words.items()}

    def glow_usable(self) -> bool:
        """当前样式画不画得出氛围光晕（2026-12-02）

        只有黑胶那圈小圆盘四周有地方铺光；玻璃 / iOS / Spotify 的卡片几乎占满窗口，
        铺上去只会沿卡片边留一圈封面主色的色边 —— 用户报障的「周围有红晕」就是它。
        """
        return self.style_mode == "vinyl"

    def set_glow(self, on: bool):
        self.glow = bool(on)
        self._save_position()
        self.update()

    def set_pause_fade(self, on: bool):
        self.pause_fade = bool(on)
        self._apply_pause_opacity(anim=False)
        self._save_position()

    def set_show_time(self, on: bool):
        self.show_time = bool(on)
        self._save_position()
        self._relayout()

    def set_locked(self, on: bool):
        self.locked = bool(on)
        if self.locked:
            self._drag_offset = None
        self._save_position()
        self.update()

    def set_hotkeys(self, on: bool):
        self.hotkeys_on = bool(on)
        self._save_position()
        self._setup_hotkeys(notify=True)

    def set_keepalive(self, on: bool):
        self.keepalive = bool(on)
        self._save_position()
        if self.keepalive:
            spawn_supervisor()      # 拉起守护进程（已存在则是空操作）
        else:
            stop_supervisor()       # 写停机哨兵，守护进程自然退出

    def set_idle_saver(self, on: bool):
        self.idle_saver = bool(on)
        self._save_position()

    def set_idle_min(self, minutes: int):
        self.idle_min = min(60, max(3, int(minutes)))
        self._save_position()

    def set_saver_idle_only(self, on: bool):
        self.saver_idle_only = bool(on)
        self._save_position()

    def set_saver_style(self, key: str):
        if key in ("particle", "minimal", "bars", "orbits") and key != self.saver_style:
            self.saver_style = key
            self._save_position()
            # 切换即时生效：屏保若正显示则立刻按新风格重绘（不依赖下一帧定时器）
            if self.saver is not None:
                self.saver.update()
            # 同步托盘「风格」子菜单的单选勾选（QAction 自动 toggle 会多选，这里强制唯一）
            for k, a in getattr(self, "_saver_style_actions", {}).items():
                a.setChecked(k == key)

    def _toggle_lock(self):
        self.set_locked(not self.locked)
        self._notify(_tr("桌面歌词"), _tr("已开启位置锁定") if self.locked else _tr("已关闭位置锁定"),
                              QSystemTrayIcon.Information, 1200)

    def media_command(self, cmd: str):
        # 播放 / 暂停走系统媒体键，第三方播放器（QQ 音乐等）从收到键到真正暂停
        # 有几十~几百 ms 延迟；这期间 SMTC 仍报 PLAYING，_apply_tick 会继续外推，
        # 用户看到「按了暂停，进度 / 歌词还往前跑一段」。这里在按下的瞬间乐观冻结
        # 进度显示，让「按下即停」，等播放器确认暂停后再交回原链路。
        if cmd == "toggle" and self.song is not None and self.status == "PLAYING":
            self._pause_hold_until = time.monotonic() + 1.5
            self.update()
        else:
            self._pause_hold_until = 0.0   # 非「暂停」方向的按键：清掉残留窗口
        send_media_command(cmd)

    def cycle_lyric_source(self):
        """换一个歌词源并记住：自动 → QQ → 网易云 → 酷狗 → LRCLIB → 自动。

        自动匹配判不出「你听的是哪个版本」——时长相同、歌名相同的两个录音
        只有耳朵分得清。这条路径把选择权交回来：按一次换一个，选中的记住，
        下次播这首直接用它。
        """
        song = self.song or {}
        if not song.get("title"):
            return
        dur = self.duration or song.get("duration")
        nxt = _lyrics_choice.next_after(song, dur)
        if not _lyrics_choice.put(song, dur, nxt):
            self._notify(_tr("歌词源"), _tr("保存失败，检查磁盘权限"))
            return
        self._notify(_tr("歌词源"),
                     _tr("已切到「%s」，正在重新获取…") % _lyrics_choice.label(nxt))
        self._refresh_lyrics()

    def _refresh_lyrics(self, strict_artist=False):
        """清掉当前歌曲缓存后重新抓取（歌词匹配错误时手动纠正）

        strict_artist=True 时只接受该歌手自己的版本：宁可显示「暂无歌词」，
        也不给用户看同名歌的词。用于「疑似歌手不符」提示里的强制重取。
        """
        if not self.song:
            return
        # 手动重取不受「每首只自动重取一次」的限制，复审状态一并清零，
        # 这样手动换来的新歌词还会再被复审一次（真对不上还能自动兜一层）。
        self._fit_key = None
        self._fit_dur = 0.0
        self._refit_req = None
        self._refit_old = None
        try:
            key = ("%s|%s" % (clean_query_text(self.song.get("title") or ""),
                              clean_query_text(self.song.get("artist") or ""))).lower().strip()
            cp = _cache_path(key)
            if os.path.exists(cp):
                os.remove(cp)
        except OSError:
            pass
        self.lines, self.words, self.trans = [], {}, []
        self.singer_mismatch = False
        self._trans_map = {}
        self._reset_line_state()
        self._spans_cache.clear()
        self._notify(
            _tr("桌面歌词"),
            _tr("正在重新获取歌词（只取 %s 的版本）…") % _tr("该歌手")
            if strict_artist else _tr("正在重新获取歌词…"),
            QSystemTrayIcon.Information, 1600)
        self._start_fetch(self.song, strict_artist=strict_artist)

    # ---------------- 全局快捷键 ----------------

    def _setup_hotkeys(self, notify: bool = False):
        if not self.hotkeys_on:
            self.hotkeys.unregister()
            return
        if self.hotkeys.register() and notify:
            # 注册在后台线程完成，稍等再汇报结果
            QTimer.singleShot(900, self._report_hotkeys)

    def _report_hotkeys(self):
        n = len(self.hotkeys._ids)
        busy = self.hotkeys._failed
        if n == 0:
            msg = "全局快捷键未能启用（组合键被其它程序占用）"
        elif busy:
            msg = "已启用 %d 项；%s 被占用" % (n, " ".join(busy))
        else:
            msg = "全局快捷键已启用（共 %d 项：Ctrl+Alt+P 播放 / 暂停）" % n
        self._notify(_tr("桌面歌词"), msg, QSystemTrayIcon.Information, 2600)

    def _on_hotkey(self, act: str):
        if act == "toggle":
            self.media_command("toggle")
        elif act == "prev":
            self.media_command("prev")
        elif act == "next":
            self.media_command("next")
        elif act == "early":
            self.set_offset(self.offset + 0.5)
        elif act == "late":
            self.set_offset(self.offset - 0.5)
        elif act == "show":
            self._toggle_visible()
        elif act == "panel":
            self._open_settings(standalone=True)
        elif act == "player":
            self._open_player()
        elif act == "style":
            self._toggle_style()
        elif act == "mode":
            self._toggle_display_mode()
        elif act == "lock":
            self._toggle_lock()
        elif act == "saver":
            self.open_saver()

    def _show_settings_panel(self) -> bool:
        """Create and show the standalone settings window."""
        try:
            if self.panel is None:
                self.panel = _make_settings_panel(self)
            self.panel.refresh()
            self.panel.show()
            self.panel.raise_()
            self.panel.activateWindow()
            log("设置面板已打开（visible=%s, geometry=%s）"
                % (self.panel.isVisible(), self.panel.geometry()))
            panel = self.panel
            # 进程以 SW_HIDE / 最小化方式启动时（快捷方式、启动器、远控工具都可能），
            # Windows 会吞掉该进程第一次 ShowWindow 的显示请求：Qt 侧 isVisible()
            # 已是 True，但原生窗口没有 WS_VISIBLE，用户看到的就是「点了没反应」。
            # 打开面板是明确的用户操作，这里按原生状态兜底纠正，并在稍后复查一次，
            # 覆盖 Qt 平台插件异步落窗的时序差异。
            for delay in (0, 120, 400):
                QTimer.singleShot(delay, lambda p=panel: self._ensure_panel_visible(p))
            return True
        except Exception:
            # Qt 槽函数里的异常不会传到主循环，只会被打印到 stderr——
            # 打包成 --noconsole 后 stderr 是空的，用户看到的就是「点了没反应」。
            # 这里必须自己兜住并落日志，否则这类故障永远查不到。
            log("设置面板打开失败:\n" + traceback.format_exc())
            self._notify(_tr("桌面歌词"),
                                  _tr("设置面板打开失败，详情见日志"),
                                  QSystemTrayIcon.Warning, 3000)
            return False

    def _open_panel(self):
        """Backward-compatible mini-bar entry; the player page is preferred."""
        if self._open_settings():
            return
        self._show_settings_panel()

    def _open_settings(self, standalone: bool = False) -> bool:
        """Open settings; standalone=True creates the independent panel."""
        if standalone:
            if self._show_settings_panel():
                return True
            # Safe fallback: the embedded settings page may still be usable.
            return self._open_settings()
        try:
            shell = getattr(self, "window_shell", None)
            if shell is not None:
                player = shell.open_player()
            elif self.main_player is None:
                self._open_player()
                player = self.main_player
            else:
                self._open_player()
                player = self.main_player
            if player is not None:
                player.navigate("settings")
                return True
        except Exception:
            log("embedded settings open failed:\n" + traceback.format_exc())
        return False

    def _open_player(self):
        """Open the main player window; the desktop bar remains available as mini mode."""

        if self.window_shell is not None:
            return self.window_shell.open_player()
        try:
            if self.main_player is None:
                self.main_player = lyrics_view.MainPlayerWindow(self)
                self.main_player.closed.connect(self._on_player_closed)
                self.main_player.show()
            else:
                if self.main_player.isMinimized():
                    self.main_player.showNormal()
                else:
                    self.main_player.show()
                self.main_player.raise_()
                self.main_player.activateWindow()
        except Exception:
            log("player window open failed:\n" + traceback.format_exc())
            self._notify(_tr("桌面歌词"), _tr("播放器窗口打开失败，详情见日志"),
                                  QSystemTrayIcon.Warning, 3000)

    def _poll_wake(self):
        """同版本再次启动 → 把主窗口叫到前台，而不是重启进程。"""
        try:
            if not os.path.exists(WAKE_SIG):
                return
            with open(WAKE_SIG, encoding="utf-8") as f:
                head = f.readline().strip()
        except OSError:
            return
        ver = head.split("=", 1)[1] if "=" in head else ""
        if ver and ver != APP_VERSION:
            # 不同版本：留给新实例走「接管」流程，这里不动
            return
        _clear_wake()
        log("收到窗口唤醒请求（v%s），恢复主窗口" % (ver or "?"))
        self._wake_player_window()

    def _wake_player_window(self):
        player = getattr(self, "main_player", None)
        if player is None:
            self._open_player()
            player = getattr(self, "main_player", None)
        if player is None:
            return
        try:
            if player.isMinimized():
                player.showNormal()
            else:
                player.show()
            player.raise_()
            player.activateWindow()
            # Qt 认为已显示、原生窗口却还最小化/隐藏时补一次（层叠窗口实测会这样）
            hwnd = int(player.winId())
            user32 = ctypes.windll.user32
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)      # SW_RESTORE
            if not user32.IsWindowVisible(hwnd):
                user32.ShowWindow(hwnd, 5)      # SW_SHOW
            # Qt 的 activateWindow 常被 Windows 前台锁挡掉：补一次原生置前
            if user32.GetForegroundWindow() != hwnd:
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            if user32.GetForegroundWindow() != hwnd:
                fg = user32.GetForegroundWindow()
                tid_fg = user32.GetWindowThreadProcessId(fg, None) if fg else 0
                tid_me = ctypes.windll.kernel32.GetCurrentThreadId()
                if tid_fg and tid_fg != tid_me:
                    user32.AttachThreadInput(tid_me, tid_fg, True)
                    user32.SetForegroundWindow(hwnd)
                    user32.AttachThreadInput(tid_me, tid_fg, False)
        except Exception:
            log("窗口唤醒失败:\n" + traceback.format_exc())

    def _on_player_closed(self):
        """Closing the player returns to the desktop lyric bar.

        Never leave the user with an invisible app and only a tray icon,
        especially when the player was opened from the Store launch action.
        """
        try:
            if self.main_player is not None:
                self.main_player.deleteLater()
        finally:
            self.main_player = None
        if not self.isVisible():
            self.show()
            self._save_position()
        # A Store/startupTask launch may have hidden the process at the native
        # level. Closing the player is an explicit user action; make the mini
        # bar visibly come back instead of leaving only a tray icon.
        QTimer.singleShot(0, self._ensure_overlay_visible)

    def _ensure_overlay_visible(self):
        try:
            if not self.isVisible():
                return
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            elif not user32.IsWindowVisible(hwnd):
                user32.ShowWindow(hwnd, 5)  # SW_SHOW
            if self.display_mode == "topmost":
                self.raise_()
        except Exception:
            log("mini bar visibility fallback failed:\n" + traceback.format_exc())

    def _open_report(self):
        if self.window_shell is not None:
            self.window_shell.open_report()
            return
        self._open_player()
        try:
            self.listen_tracker.flush()
            self.main_player.open_report()
        except Exception:
            log("report page open failed:\n" + traceback.format_exc())

    def _qq_click_seek_on(self):
        """要不要在 SMTC seek 假成功之后尝试点 QQ 的进度条。

        config.json 里 ``"qq_click_seek": false`` 可关掉。只在当前音源确实是
        QQ 音乐时启用，别的播放器不受影响。
        """
        if not bool(self.cfg.get("qq_click_seek", False)):
            return False
        return "qqmusic" in ((self.song or {}).get("source") or "").lower()

    def _qq_click_seek(self, target):
        """按比例点击 QQ 进度条；在采集线程之外跑（会阻塞几百毫秒）。"""
        import media.qq_seek as _qq_seek
        dur = float(self.duration or 0.0)
        if dur <= 0:
            return {"ok": False, "reason": "no-duration"}
        return _qq_seek.click_seek(target / dur, duration=dur)

    def _hotkey_seek_cfg(self):
        """快捷键 seek 配置；没配 / 未启用 / 非 QQ → 返回 None（不触发）。"""
        cfg = self.cfg.get("hotkey_seek")
        if (isinstance(cfg, dict) and cfg.get("enabled", True)
                and "qqmusic" in ((self.song or {}).get("source") or "").lower()):
            return cfg
        return None

    def _hotkey_seek(self, current, target, cfg):
        """发快进/快退按键逼近 target。只在 QQ 在前台时才发，避免打错窗口。"""
        import ctypes
        import ctypes.wintypes as wt
        import media.hotkey_seek as _hk
        import media.qq_seek as _qs
        pid = _qs._qq_pid()

        def is_fg():
            u = ctypes.windll.user32
            h = u.GetForegroundWindow()
            p = wt.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(p))
            return bool(pid) and p.value == pid

        return _hk.hotkey_seek(cfg, current, target, is_fg)

    def _reverse_yrc(self, song_id):
        """非商店版：用 eapi 取网易云 YRC 逐字。

        只有真拿到逐字(cw)才返回，否则 None → 走已验证的 songId 直取原路。
        商店版 `is_enabled()` 恒 False，本函数直接返回 None，不触网。
        """
        try:
            from lyrics.reverse import netease_yrc as _N
            if not _N.is_enabled(self.cfg):
                return None
            data = _N.fetch(song_id)
            yrc = data.get("yrc") or ""
            if not yrc:
                return None
            lines, words = _N.parse_yrc(yrc)
            if not lines or not words:
                return None
            return lines, words, [], []
        except Exception:
            log("eapi YRC 取词失败:\n" + traceback.format_exc())
            return None

    def seek(self, seconds: float):
        """Seek the current SMTC session，并**回读确认**它真的动了。

        为什么必须确认：SMTC 的 try_change_playback_position_async 会撒谎 ——
        实测 QQ 音乐返回 True 却完全不动（位置继续按原速推进）。旧实现无条件
        接着调 note_seek(target)，锚点跳到目标而音乐还在原处，歌词就此错位，
        直到下一次自动校准才回来。宁可不跳，也不能把锚点挪到假位置上。
        """
        target = max(0.0, float(seconds or 0.0))

        def work():
            if not _load_smtc():
                return

            async def run():
                mgr = await asyncio.wait_for(_media_w.MediaManager.request_async(), 20.0)
                session = mgr.get_current_session()
                if session is None:
                    self.seek_done.emit({"ok": False, "reason": "no-session",
                                         "target": target})
                    return

                def pos_now():
                    v = session.get_timeline_properties().position
                    return (v.total_seconds() if hasattr(v, "total_seconds")
                            else float(v) / 10_000_000.0)

                before = pos_now()
                ticks = int(round(target * 10_000_000.0))
                ok = await asyncio.wait_for(
                    session.try_change_playback_position_async(ticks), 8.0)
                if not ok:
                    self.seek_done.emit({"ok": False, "reason": "rejected",
                                         "target": target})
                    return
                # 回读：给播放器最多 ~1.5s 落地，看位置有没有真的落到目标附近
                landed = before
                for _ in range(6):
                    await asyncio.sleep(0.25)
                    landed = pos_now()
                    if seek_took_effect(landed, target):
                        break
                moved = seek_took_effect(landed, target)
                if not moved and self._qq_click_seek_on():
                    # SMTC 对 QQ 音乐是假成功：位置根本没动。退而求其次，
                    # 直接按比例点它自己界面上的进度条，再用它界面的时间回验。
                    try:
                        res = await to_thread(self._qq_click_seek, target)
                        if res.get("ok"):
                            moved = True
                            landed = float(res.get("after") or target)
                        else:
                            log("QQ 点击跳转未生效：%s（点击 %s）"
                                % (res.get("reason"), res.get("bar")))
                    except Exception:
                        log("QQ 点击跳转异常:\n" + traceback.format_exc())
                if not moved and self._hotkey_seek_cfg():
                    # 第三级兜底：给支持快进/快退快捷键的播放器发按键逼近。
                    # 默认关闭（config 里没有 hotkey_seek 就完全不触发）。
                    try:
                        cfg = self._hotkey_seek_cfg()
                        res = await to_thread(
                            self._hotkey_seek, landed, target, cfg)
                        if res.get("ok"):
                            for _ in range(6):
                                await asyncio.sleep(0.25)
                                landed = pos_now()
                                if seek_took_effect(landed, target):
                                    break
                            moved = seek_took_effect(landed, target)
                        else:
                            log("快捷键 seek 未生效：%s" % res.get("reason"))
                    except Exception:
                        log("快捷键 seek 异常:\n" + traceback.format_exc())
                if moved:
                    try:
                        self.watcher.note_seek(landed)
                    except Exception:
                        log("note_seek failed:\n" + traceback.format_exc())
                self.seek_done.emit({"ok": moved, "reason": "" if moved else "ignored",
                                     "target": target, "landed": landed})

            try:
                asyncio.run(run())
            except Exception:
                log("seek failed:\n" + traceback.format_exc())
                self.seek_done.emit({"ok": False, "reason": "exception",
                                     "target": target})

        threading.Thread(target=work, daemon=True).start()

    def _on_seek_done(self, res):
        """主线程：跳转结果。播放器不认系统级跳转时说清楚，别静默失败。"""
        if not isinstance(res, dict) or res.get("ok"):
            return
        reason = res.get("reason") or ""
        if reason == "no-session":
            msg = _tr("当前没有可跳转的播放器")
        elif reason == "ignored":
            msg = _tr("这个播放器不接受系统进度跳转（请直接在播放器里拖）")
        else:
            msg = _tr("进度跳转失败，请稍后再试")
        log("seek 未生效：reason=%s target=%.1fs landed=%s"
            % (reason, float(res.get("target") or 0.0),
               res.get("landed")))
        self._notify(_tr("桌面歌词"), msg, QSystemTrayIcon.Information, 2600)

    def _ensure_panel_visible(self, panel):
        """Qt 认为面板可见、原生窗口却仍隐藏/最小化时，用 Win32 补一次显示。"""
        try:
            if self.panel is not panel or not panel.isVisible():
                return
            hwnd = int(panel.winId())
            user32 = ctypes.windll.user32
            if user32.IsIconic(hwnd):
                SW_RESTORE = 9
                user32.ShowWindow(hwnd, SW_RESTORE)
                log("设置面板原生窗口处于最小化，已恢复")
                return
            if user32.IsWindowVisible(hwnd):
                return
            SW_SHOW = 5
            SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_SHOWWINDOW = 0x1, 0x2, 0x4, 0x40
            user32.ShowWindow(hwnd, SW_SHOW)
            user32.SetWindowPos(
                hwnd, 0, 0, 0, 0, 0,
                SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_SHOWWINDOW)
            log("设置面板原生窗口未显示（Qt 已可见），已用 Win32 兜底显示")
        except Exception:
            log("设置面板原生显示兜底失败:\n" + traceback.format_exc())

    # ---------------- 媒体回调 ----------------

    def _reset_line_state(self):
        """切歌 / 清空媒体时把行状态一起清掉。

        旧版只把 cur_idx 归 -1、不清 _current_text/_next_text，于是新歌歌词还没
        抓回来时（self.lines == []，主循环整段跳过），上一首的最后一句会以
        当前行的形态画在新歌的歌名/占位位置上 —— 正是"歌词叠到歌名上"的来源之一。
        """
        self.cur_idx = -1
        self._current_text = ""
        self._next_text = ""

    def _notify(self, title, message, *_args, **_kwargs):
        """Process-wide silent notice: log + tray tooltip, never a system toast.

        Windows toasts play the system notification sound, and the app must never
        make noise; every former tray.showMessage call routes here instead.
        """
        try:
            log("notify: %s | %s" % (title, message))
        except Exception:
            pass
        try:
            self.tray.setToolTip("%s：%s" % (title, message))
        except Exception:
            pass

    def _apply_media(self, info):
        if (info and self.song and info.get("cover")
                and not self.song.get("cover")
                and (self.song.get("title") or "") == (info.get("title") or "")
                and (self.song.get("artist") or "") == (info.get("artist") or "")):
            self.song["cover"] = info["cover"]
            pix = QPixmap()
            if pix.loadFromData(info["cover"]):
                self.cover_pix = pix
                self._cover_scaled = None
                self._vinyl_pix = None
                self._resolve_accent()
                self._relayout()
                if self.main_player is not None:
                    try:
                        self.main_player.on_track_changed()
                    except Exception:
                        log("player cover refresh failed:\n" + traceback.format_exc())
            return
        if info is None:
            # **先推进代次，再动任何状态**：媒体被清空（播放器退出/停播/切走）
            # 的那一刻，所有旧媒体上下文启动的异步工作（取词 worker、封面补发、
            # 复审重取、自动重试）都必须立即失效。_req_id 原先只在 _start_fetch
            # 里自增，而这条路径不走 _start_fetch —— 上一首的 worker 回来时
            # req_id 仍然匹配，会把旧歌词回填到「已就绪」的界面上，甚至弹出
            # 错配气泡（此时 self.song 是 None，文案还会退化成「没找到 当前歌手
            # 的《空标题》版本」）。这里显式作废，且清空旧曲的候选表。
            self._req_id += 1
        try:
            self.listen_tracker.on_media(info)
        except Exception:
            log("listening tracker media failed:\n" + traceback.format_exc())
        if info is None:
            self._retry_timer.stop()      # 停止播放：待定的自动重试作废
            self._retry_count = 0
            self.song = None
            self.cover_pix = None
            self.lines = []
            self.words = {}
            self.trans = []
            self.roma = []
            self._lyric_raw = ([], {}, [], [])
            self._lyric_candidates = []
            self._net_down = False
            self.singer_mismatch = False
            self._trans_map = {}
            self._roma_map = {}
            self._reset_line_state()
            self.duration = 0.0
            self.status = "CLOSED"
            self._spans_cache.clear()
            self.tray.setToolTip(_tr("桌面歌词：已就绪（等待播放）"))
            self._apply_pause_opacity()
            self._relayout()
            return
        self.song = info
        self.lines = []
        self.words = {}
        self.trans = []
        self.roma = []
        self._lyric_raw = ([], {}, [], [])
        self.singer_mismatch = False
        self._trans_map = {}
        self._roma_map = {}
        self._reset_line_state()
        self._fill = 0.0
        # 换曲瞬间 info 里的时长经常还是上一首的（QQ 实测：新歌 375s 却报 226s）。
        # 这里先原样接住（总比留着上一首的旧值强），真值到了由
        # _apply_tick 的复审兜底；复审状态也按新歌清零。
        try:
            self.duration = max(0.0, float(info.get("duration") or 0.0))
        except (TypeError, ValueError):
            self.duration = 0.0
        self._fit_key = None
        self._fit_dur = 0.0
        self._refit_req = None
        self._refit_old = None
        # 换歌：清掉上一首的连续性基准，下一拍必然硬对齐（否则新歌会继承
        # 上一首残留的超前量）。观测计数一并复位，日志节流才会重新生效。
        self._last_tick_pos = None
        self._frozen_report = False
        self._calib_smtc_pos = None
        self._pause_hold_until = 0.0
        self._calib_blocked_logged = False
        self._drift_n = 0
        self._bad_dur = False
        self._spans_cache.clear()
        # 这首歌上次调过的偏移，换歌时自动套回来。
        self.song_offset = _song_offset.get(info, info.get("duration"))
        if info.get("cover"):
            pix = QPixmap()
            if pix.loadFromData(info["cover"]):
                self.cover_pix = pix
            else:
                self.cover_pix = None
        else:
            self.cover_pix = None
        self._cover_scaled = None
        self._vinyl_pix = None
        self._resolve_accent()
        self.tray.setToolTip(_tr("桌面歌词：%s - %s") % (info.get("title"), info.get("artist")))
        self._relayout()
        self._start_fetch(info)
        if self.main_player is not None:
            try:
                self.main_player.on_track_changed()
            except Exception:
                log("player window media refresh failed:\n" + traceback.format_exc())

    def _apply_tick(self, pos, duration, status):
        """播放器进度回调（播放中约 0.12s 一次，暂停约 0.5s 一次）。

        歌词/进度条都从 anchor 外推出实时值（_current_pos），而不是直接用播放器
        每条原始 pos —— 这样歌词在两次 tick 之间也平滑走字、进度条平滑前进。
        watcher 发出的 pos 经 `_live_pos` 直传（已是播放器给的当前进度本身——
        v2.4.9 曾在这里按 (now - last_updated_time) 外推，反而因双重计数把歌词
        整体带快、连默认主题都不同步；v2.4.12 回退为直传）。SMTC「position 是快照」
        的语义由本方法的锚点外推换算成平滑实时进度，冻结/抖跳统一在此处理，源头无需补偿。
        但部分播放器（尤其网易云 SMTC）的 position 仍会在 0~0.5s 抖动甚至来回跳，
        导致歌词"一格一格跳"。这里做连续性校正，规则按「证据强度」从硬到软：
          · 换歌（_last_tick_pos 被置 None）/ 向前跳变 >2.5s / 上报自身回退 >2s
            → 硬对齐到上报值。这三类都是播放器真的改写了位置；
          · **上报冻结**（值纹丝不动且已落后外推）→ 忽略本次上报继续外推。
            否则本地外推每超前 2.5s 就被拽回冻结值一次，进度变成原地锯齿——
            时间不走、高亮反复点亮行首几个字又弹回，正是「卡住」的来源；
          · 偏差在抖动带内（≤1s）→ 不动，避免每拍都微调反而抖；
          · 其余（上报在变、但和我们的外推差 1~8s）→ 按拍**软对齐**：上报既然在变，
            它就是真实进度的权威观测，本拍最多回挪 0.5s，几拍内收敛。
            ⚠️ 早期这里是「什么都不做」，于是一次短暂落后就变成**永久**超前
            （2026-11-15 与 QQ 桌面歌词同框实测：《这就是爱情》稳定超前 4.3s）。
        """
        try:
            self.listen_tracker.on_tick(pos, duration, status)
        except Exception:
            pass
        prev = self.status
        # 总时长脏数据防护：实测 QQ音乐 播《The Campfire》时 end_time 只报 34.5s，
        # 而 position 已到 127.7s —— 采信它会把时间显示成「2:07 / 0:34」、进度条
        # 永远满格。位置本身就是「已播放了多少」，比 end_time 更硬：pos 明显超过
        # dur 就说明这个 dur 不可用（置 0 = 不显示总时长）。
        if duration > 0 and pos > duration + 2.0:
            if not self._bad_dur:
                self._bad_dur = True
                log("播放器上报的总时长不可信（duration=%.1fs < 已播放 %.1fs），"
                    "本次不显示总时长" % (duration, pos))
            duration = 0.0
            self.duration = 0.0
        else:
            self.duration = duration if duration > 0 else self.duration
            if duration > 0:
                self._bad_dur = False
        # 真时长到位（或被改写）后复审一次已加载的歌词：换曲瞬间拿到上一首的
        # 时长时，选出来的词整首对不上，只有这里是「真值」到达的时刻。
        self._maybe_audit_lyric_fit(self.duration, source="时长到位")
        self.status = status
        now = time.monotonic()

        # 乐观暂停：刚按下暂停、第三方播放器还没真正停下（SMTC 仍报 PLAYING），
        # 期间继续外推就是「按了暂停进度还往前走」。把锚点推进到按下那一刻的
        # 显示值后冻结，并本地视为已暂停（触发暂停淡出），等真实暂停到来再收口。
        if (self._pause_hold_until and now < self._pause_hold_until
                and status == "PLAYING" and prev == "PLAYING"):
            self.anchor_pos = self._current_pos()
            self.anchor_ts = now
            self._last_tick_pos = pos
            self.status = "PAUSED"
            self._apply_pause_opacity()
            return

        da = self._last_tick_pos is None
        if not da and self.status == "PLAYING":
            dt = now - self.anchor_ts
            expect = self.anchor_pos + dt if self.anchor_ts else pos
            err = pos - expect
            # 上报冻结：上报值纹丝不动、且已落后本地外推 → 忽略，继续外推
            if abs(pos - self._last_tick_pos) < 0.1 and err < -1.0:
                if not self._frozen_report:
                    self._frozen_report = True
                    log("播放器位置上报冻结（status=%s 值停在 %.1f，落后外推 %.1fs），忽略上报继续外推"
                        % (status, pos, -err))
                self._last_tick_pos = pos
                if status != prev:
                    self._apply_pause_opacity()
                return
            if self._frozen_report:
                self._frozen_report = False
                log("播放器位置上报恢复: pos=%.1f" % pos)
            # 上报自己往回退（相邻两拍差 >2s）：这是 seek 回退 / 换曲重来，与我们的
            # 外推无关，直接硬对齐。原来只有 err<-8 才硬对齐，实测换曲瞬间上报先从
            # 旧值 4.2 掉到 1.3（err 仅 -4.4），于是被软对齐磨了 2 秒才回到位。
            if pos < self._last_tick_pos - 2.0:
                da = True
                log("播放器上报回退 %.1fs（%.1f→%.1f），按新位置硬对齐"
                    % (self._last_tick_pos - pos, self._last_tick_pos, pos))
            # 只要 SMTC 还停在校准时的那个旧快照上就一律忽略它（不设时限：
            # 僵死可能持续几分钟）；值一变就自动交回原链路。
            guard = _calib_is_stale_snapshot(pos, self._calib_smtc_pos)
            if self._calib_smtc_pos is not None and not guard:
                # SMTC 已恢复上报（或用户 seek）：旧快照判定永久作废，
                # 防止以后恰好回到同一个数值时又被误当僵死。
                self._calib_smtc_pos = None
            if guard and not self._calib_blocked_logged:
                self._calib_blocked_logged = True
                log("校准后忽略 SMTC 旧快照（上报 %.1f 外推 %.1f，差 %+.1fs）"
                    % (pos, expect, err))
            if err > 2.5:
                if not guard:
                    da = True          # 向前跳变：硬对齐
            elif err < -8.0:
                if not guard:
                    da = True          # 大幅回退：硬对齐
            elif abs(err) > _DRIFT_MIN:
                # 软对齐：冻结分支已在上面 return，走到这里说明上报**在变**，
                # 它就是真实进度的权威观测，本地外推只是两拍之间的插值。
                # 不在这里收敛，任何一次短暂落后都会变成永久超前（见常量注释）。
                if not guard:
                    step = min(abs(err) * _DRIFT_GAIN, _DRIFT_STEP)
                    cur = self.anchor_pos + (now - self.anchor_ts)
                    self.anchor_pos = cur - step if err < 0 else cur + step
                    self.anchor_ts = now
                    self._drift_n += 1
                    if self._drift_n in (1, 6, 20):      # 只记头几拍，不刷屏
                        log("歌词位置软对齐（第%d拍）：上报 %.1f 外推 %.1f 差 %+.1fs，回挪 %.2fs"
                            % (self._drift_n, pos, cur, err, step))
        elif self.status != "PLAYING":
            # 暂停/停止：直接锁死，不随时间走。
            # 乐观暂停窗口内收到的「真实暂停」：保持按下时冻结的位置，不要跳到
            # 播放器响应延迟之后的 pos（否则会出现「停住后又往前跳一下」）。
            if self._pause_hold_until and now < self._pause_hold_until:
                self._pause_hold_until = 0.0
                self._last_tick_pos = pos
                if status != prev:
                    self._apply_pause_opacity()
                return
            # 例外：刚手动校准过、SMTC 还停在旧值 → 保留校准后的锚点。
            stale = _calib_is_stale_snapshot(pos, self._calib_smtc_pos)
            if not stale:
                if self._calib_smtc_pos is not None:
                    self._calib_smtc_pos = None   # 值变了：旧快照判定作废
                self.anchor_pos = pos
                self.anchor_ts = now
        if da:
            self.anchor_pos = pos
            self.anchor_ts = now
        self._last_tick_pos = pos
        if status != prev:
            self._apply_pause_opacity()

    def _start_fetch(self, info, strict_artist=False, is_retry=False):
        # 新请求（切歌 / 手动重取）取消待定的自动重试并清零计数；
        # 自动重试自身走 is_retry=True，保留计数避免无限循环打接口。
        if not is_retry:
            self._retry_count = 0
        self._retry_timer.stop()
        self._refit_req = None       # 普通请求：清掉「复审重取」的身份标记
        self._req_id += 1
        req_id = self._req_id
        title, artist = info.get("title") or "", info.get("artist") or ""
        prefer_netease = "cloudmusic" in (info.get("source") or "").lower()
        duration = max(0.0, float(info.get("duration") or 0.0))
        # 这首歌用户手动指定过歌词源/候选吗？指定了就不再猜（songId 直取也跳过）。
        _pin = _lyrics_choice.get_cand(info, duration)
        if _pin:
            prefer_cand = (_pin["src"], _pin["fp"])
            prefer_src = ""
        else:
            prefer_cand = None
            prefer_src = _lyrics_choice.get(info, duration)

        def worker():
            # fetch_lyrics 内部对「各源失败」已有兜底，但预处理（缓存读写/清洗）
            # 仍可能抛出预期外的异常。这里必须自己兜住：
            # 线程一旦静默死亡，fetched 信号就永远不会发，UI 会一直停在
            # 「等待播放…」上——用户看到的就是「歌词坏了但没人告诉我」。
            # 兜住之后无论成败都 emit，让界面走到「纯音乐或暂无歌词」的降级显示。
            lines, words, cover_url, trans, roma = [], {}, None, [], []
            singer_ok, net_down = True, False
            # 有网易云 songId 就直取：按歌名+歌手模糊匹配本质是「猜版本」，
            # 同名不同录音（Live / 重制 / 翻唱）会拿到时间轴对不上的词。
            # 这个 id 来自 elog 的原生播放事件，指向的就是正在放的那一版。
            netease_id = info.get("netease_id") or info.get("song_id")
            try:
                if netease_id and not prefer_src and not prefer_cand:
                    rev = self._reverse_yrc(netease_id)
                    if rev:
                        lines, words, trans, roma = rev
                        log("歌词按 songId %s 走 eapi YRC：%d 行（逐字 %d 行）"
                            % (netease_id, len(lines), len(words)))
                    else:
                        try:
                            pl, pw, pt, pr = fetch_netease_lyric_full(
                                str(netease_id), timeout=6.0)
                        except Exception:
                            pl = None
                            log("songId 直取歌词失败，回退模糊匹配:\n"
                                + traceback.format_exc())
                        if pl:
                            lines, words, trans, roma = pl, pw or {}, pt or [], pr or []
                            log("歌词按 songId %s 直取成功：%d 行（跳过版本猜测）"
                                % (netease_id, len(pl)))
                if not lines:
                    (lines, words, cover_url, trans, singer_ok,
                     net_down, roma, cands) = fetch_lyrics(
                        title, artist, prefer_netease=prefer_netease,
                        duration=duration, strict_artist=strict_artist,
                        prefer_src=prefer_src, prefer_cand=prefer_cand)
                else:
                    cands = []          # songId 直取没有候选表
            except Exception:
                log("fetch_lyrics crashed: " + traceback.format_exc())
                lines, words, cover_url, trans, roma = [], {}, None, [], []
                cands = []
            # 候选表随结果一起回主线程，由 _on_fetched 在**核对代次之后**再落
            # 到 self._lyric_candidates。以前这里是 worker 直接写实例属性：
            # 即使这一份结果已经过期（用户已停播/切歌），候选表仍会被旧请求
            # 覆盖，界面上的「歌词版本…」菜单就会列出上一首的候选。
            # 先把歌词发出去，**不要等封面**：封面是装饰，歌词才是主路径。
            # 以前在这里同步 http_get(cover, timeout=5) 再 emit，实测「晴天」
            # 歌词 6ms 就到手，却因为封面多等 362ms 才上屏；网络差时最多压 5 秒。
            self.fetched.emit((req_id, lines or [], words or {},
                               None, trans or [], bool(singer_ok),
                               bool(net_down), roma or [], cands or []))
            # 封面改走独立补发通道：下完再单独 emit，UI 那时已经显示歌词了。
            # ⚠️ 守卫不能丢：SMTC 本身常带 cover 数据，_apply_media 已把
            # cover_pix 填好；无条件下载就是白下一张几百 KB 的图，下完
            # _on_cover_ready 又会因 cover_pix is not None 丢弃 —— 纯浪费。
            # req_id 也一并校验：切歌后旧封面没必要再下。
            if self._cover_needed(req_id, cover_url, singer_ok):
                try:
                    self.cover_ready.emit(
                        (req_id, fetch_cover_image(cover_url, timeout=5)))
                except Exception:
                    log("cover download failed: " + traceback.format_exc())

        threading.Thread(target=worker, daemon=True).start()

    def _cover_needed(self, req_id, cover_url, singer_ok):
        """worker 侧「这张封面还值不值得下载」的唯一判据。

        抽成方法是为了能单测：worker 在子线程里跑，整段无法直接断言，
        但「旧代次 / 播放器已给过 / 无 URL / 歌手校验失败」这四种跳过条件
        可以在这里逐条钉住。
        """
        return (bool(cover_url) and req_id == self._req_id
                and self.cover_pix is None and bool(singer_ok))

    def _on_fetched(self, payload):
        req_id, lines, words, fallback_cover, trans = payload[:5]
        singer_ok = payload[5] if len(payload) > 5 else True
        net_down = payload[6] if len(payload) > 6 else False
        roma = payload[7] if len(payload) > 7 else []
        cands = payload[8] if len(payload) > 8 else []
        # 代次不对：这份结果属于已经作废的媒体上下文（停播 / 切歌 / 复审换代），
        # 一律丢弃 —— 既不覆盖新曲歌词，也不复活已清空的媒体状态。
        if req_id != self._req_id:
            return
        # 代次对得上但媒体已被清空（理论上不该发生）：同样不许把歌词画上去，
        # 否则「已就绪」的占位界面会冒出一首已经不存在的歌的歌词。
        if self.song is None:
            return
        is_refit = (req_id == self._refit_req)
        if is_refit:
            self._refit_req = None
        # 复审重取的结果若**仍然**对不上，就不能越修越差：这里在任何状态被改动
        # 之前直接返回，旧歌词（self.lines 等）原样留在界面上。
        if is_refit and lines:
            _dur = float(self.duration or (self.song or {}).get("duration") or 0.0)
            _bad, _why = self._audit_lyric_fit(_dur, lines=lines)
            if _bad and self._refit_old is not None:
                old_lines = (self._refit_old[0] or [])
                new_bad = self._fit_badness(lines, _dur)
                old_bad = self._fit_badness(old_lines, _dur)
                # 新词也不完美时，只要**明显更贴合**就该换。若按「不完美就回滚」，
                # 更好的那份会被扔掉：2026-12-02 春风十里实测——旧词末行 213.7s
                # （尾部缺 161s），重取到的这份末行 301.9s（缺 74s），只因为还留着
                # 一个 63.8s 的中段空档就被退回，界面继续停在前段不动的旧词上。
                if new_bad > old_bad * 0.9:
                    log("重取结果仍对不上（%s，贴合度 %.0f 不优于原 %.0f），保留原歌词"
                        % (_why, new_bad, old_bad))
                    self._refit_old = None
                    return
                log("重取结果仍不完美但更贴合（贴合度 %.0f → %.0f），采用新的"
                    % (old_bad, new_bad))
            self._refit_old = None
        # 候选表只在结果被采纳时落到实例上（复审被回滚时保留旧候选，
        # 「歌词版本…」菜单不会因为一次失败的重取而清空）。
        self._lyric_candidates = cands or []
        if not lines:
            # 全部歌词源都失败（常见于 lrclib 被墙 / 网络抖动）：不能整首歌
            # 都停在「纯音乐或暂无歌词」——安排延迟自动重试。
            # 2026-11-11 实测：《Welcome to Wonderland》因 LRCLIB 读超时失败后，
            # 界面一整首歌都停在占位文案，看起来像「卡住」。
            # 2026-11-14 起**不再设 3 次上限**：只要这首歌还在放，就按
            # 30/60/90/120/120… 的退避节奏一直补试（网络不可用时首轮 15s
            # 快速补试）。「绝不出现整首歌无歌词」是硬要求，重试没有上限。
            self._retry_count += 1
            self._net_down = net_down
            delay = 15 if net_down else min(30 * self._retry_count, 120)
            self._retry_timer.start(delay * 1000)
            log("歌词未找到（%s），%d 秒后自动重试（第 %d 次）: %s - %s"
                % ("网络不可用" if net_down else "无匹配",
                   delay, self._retry_count,
                   (self.song or {}).get("title") or "",
                   (self.song or {}).get("artist") or ""))
        else:
            self._retry_count = 0
            self._retry_timer.stop()
        self.lines = lines
        self.words = words
        self.trans = trans or []
        self.roma = roma or []
        # 繁简显示转换（用户选项，仅显示层；_lyric_raw 永远存原始文本，
        # 关闭/切换转换时从 raw 还原，保证幂等可逆）
        self._lyric_raw = (self.lines, self.words, self.trans, self.roma)
        self._apply_lyric_conv()
        # 错配标记：采用了同名歌的歌词，界面据此给用户一个可点的提示
        self.singer_mismatch = not singer_ok and bool(lines)
        if self.singer_mismatch:
            # 主动告知一次（托盘气泡）。不静默——用户听 A 歌手却看到 B 歌手的词，
            # 自己未必发现得了；给一条可点的提示，菜单里也能随时强制重取。
            art = (self.song or {}).get("artist") or "当前歌手"
            self._notify(
                _tr("桌面歌词"), _tr("没找到 %s 的《%s》版本，先显示同名歌歌词。\n如需只认这一版，可点「重新获取歌词」再试。")
                % (art, (self.song or {}).get("title") or ""),
                QSystemTrayIcon.Warning, 6000)
        self._trans_map = self._build_trans_map()
        self._roma_map = self._build_roma_map()
        self._reset_line_state()
        self._spans_cache.clear()
        if self.cover_pix is None and fallback_cover and singer_ok:
            self._apply_cover_bytes(fallback_cover)
        self._relayout()

    def _retry_fetch(self):
        """歌词全部源失败后的延迟自动重试：无上限，30/60/90/120s 退避循环，
        只要这首歌还在播放就一直补试（2026-11-14 起取消 3 次上限）。"""
        if self.song and not self.lines and not self.words:
            log("自动重试获取歌词: %s - %s"
                % (self.song.get("title") or "", self.song.get("artist") or ""))
            self._start_fetch(self.song, is_retry=True)

    # ---------------- 歌词时间轴复审（真时长到位后） ----------------

    def _audit_lyric_fit(self, duration, lines=None):
        """已加载的歌词和这首歌的时长配不配。返回 (bad, 原因串)。纯本地计算。

        为什么需要第三道判据：``cache_timeline_broken`` 只在「读缓存」和「选源」
        两个时刻跑，而那两个时刻拿到的时长可能是**上一首**的（QQ 换曲瞬间实测
        报的是前一曲的 226s）。时长一旦是错的，选源会主动挑那份错的（按 227s
        看，302.3s 的酷狗版「越过结尾」被降权，213.7s 那份反而「刚好贴合」）。
        真时长（375s）到位后，这里把结果捞回来。

        两条判据命中任一即 bad：
          · 末行与时长对不上（越界 / 尾部缺太多）——复用选源那条判据；
          · 最长行间空档过大——整份词其实只覆盖到前段（春风十里 61.4s 实测）。
        """
        lines = self.lines if lines is None else lines
        try:
            dur = float(duration or 0.0)
        except (TypeError, ValueError):
            dur = 0.0
        if not lines or dur <= 0:
            return False, ""
        try:
            last = max(float(r[0]) for r in lines)
        except (TypeError, ValueError, IndexError):
            return False, ""
        gap = _max_line_gap(lines)
        why = "末行 %.1fs / 时长 %.1fs，最长空档 %.1fs" % (last, dur, gap)
        broken = False
        try:
            broken = bool(_cache_timeline_broken(lines, dur))
        except Exception:
            broken = False
        # 空档门槛 max(28s, 10%)：375s → 37.5s（春风十里那份 61.4s 必中）；
        # 门槛不能更低：2026-12-02 实测《说爱你》226.7s 那份在 100.0→125.8
        # 有 25.8s 空档（第一段副歌后的间奏，歌词本来就是空的），按 20s/8%
        # 会误判成坏词，白打一次接口、换回来还是同一份，只能回滚。正常行距
        # 4~8s，真「只覆盖前半段」的坏词空档都在 40s 以上，28s 足够区分。
        gap_bad = gap > max(28.0, dur * 0.10)
        if broken or gap_bad:
            return True, why
        return False, ""

    @staticmethod
    def _fit_badness(lines, duration):
        """「这份歌词的末尾离曲尾有多远」——单一时长量，越小越好。

        只用来比较「重取来的那份」和「原来那份」谁更像这首歌，不参与好坏判定
        （判定仍走 `_audit_lyric_fit`）。

        ⚠️ 这里**刻意不含**行间空档。原先是「尾部缺秒 + 最大空档」，结果把一份
        更完整的词算得比短词还差：2026-12-02 春风十里实测——旧词 32 行末行
        213.7s（缺 161s）算 137.9，重取的 28 行末行 301.9s（缺 73s、只是中段
        留着 63.8s 真空）算 238.2，于是每次都「重取→回滚」空转一遍，界面继续
        停在前段不动的旧词上。空档该由 `_audit_lyric_fit` 判好坏，不该拿来
        参与「谁更完整」的排序。
        """
        try:
            dur = float(duration or 0.0)
            pts = sorted(float(r[0]) for r in (lines or []))
        except (TypeError, ValueError, IndexError):
            return float("inf")
        if not pts or dur <= 0:
            return float("inf")
        # 行数太少（只有前奏几句的残缺词）不该仅凭「末行刚好落在曲尾」就赢过
        # 一整首的词：12 行以内按缺行折算惩罚，每少一行记 dur/12 秒。
        short = 0.0
        if len(pts) < 12:
            short = (12 - len(pts)) * (dur / 12.0)
        return abs(dur - pts[-1]) + short

    def _maybe_audit_lyric_fit(self, duration, source=""):
        """复审一次（顺带在必要时后台重取）；同一份歌词 + 同一整数时长只算一次。

        tick 一秒八拍，这里的开销必须可忽略：先比 (歌词 id, 整数时长) 这个键，
        再看时长有没有实质变化（±2s 是播放器抖动，不算「时长变了」）。
        """
        try:
            dur = float(duration or 0.0)
        except (TypeError, ValueError):
            return False
        if not self.lines or dur <= 0:
            return False
        try:
            last = float(max(float(r[0]) for r in self.lines))
        except (TypeError, ValueError, IndexError):
            last = 0.0
        # 键里带上行数 + 末行时间：id() 在旧列表被回收后可能被新列表复用，
        # 单靠 id 有机会把「另一份歌词」当成已复审过而漏判。
        key = (id(self.lines), len(self.lines), round(last, 1), int(round(dur)))
        if key == self._fit_key:
            return False
        if self._fit_dur > 0 and abs(dur - self._fit_dur) <= 2.0:
            return False                    # 抖动，不是「时长变了」
        self._fit_key, self._fit_dur = key, dur
        bad, why = self._audit_lyric_fit(dur)
        if not bad:
            return False
        self._refit_lyrics(dur, why, source=source)
        return True

    def _refit_lyrics(self, duration, why, source=""):
        """时间轴对不上 → 带上真时长后台重取一次（每首每档时长只一次）。"""
        song = dict(self.song or {})
        if not song.get("title"):
            return False
        tag = "%s|%s|%d" % (song.get("title") or "", song.get("artist") or "",
                            int(round(float(duration))))
        if tag in self._refit_done:
            return False                    # 已经重取过，别循环打接口
        if len(self._refit_done) > 400:      # 长会话兜底，别无限涨
            self._refit_done.clear()
        self._refit_done.add(tag)
        # 留一份旧歌词的引用：重取回来的若仍然对不上，就直接丢弃新结果
        # （_on_fetched 里在改动任何状态**之前**返回，所以旧歌词原样留着）。
        self._refit_old = (self.lines, self.words, self.trans, self.roma,
                           self.song)
        log("歌词时间轴与曲目时长不符（%s）→ 后台重取%s"
            % (why, "（巡回复审发现）" if source == "巡回复审" else ""))
        # 让 _start_fetch 拿到真时长：它读的正是 song["duration"]。
        song["duration"] = float(duration)
        self.song = song
        self._start_fetch(song)
        self._refit_req = self._req_id       # 标记这次请求的身份
        return True

    def _apply_cover_bytes(self, data: bytes) -> bool:
        """封面字节 -> cover_pix，联动失效缩放缓存并重算主色。"""
        pix = QPixmap()
        if not data or not pix.loadFromData(data):
            return False
        self.cover_pix = pix
        self._cover_scaled = None
        self._vinyl_pix = None
        self._resolve_accent()
        return True

    def _on_cover_ready(self, payload):
        """封面补发通道：晚于歌词到达，只在仍是当前请求且确实没封面时才用。

        期间用户可能已经切歌/停止（req_id 变了）或播放器已送来封面
        （cover_pix 已有值），这两种情况都必须丢弃，否则会把上一首的
        封面糊到当前歌上。
        """
        req_id, data = payload[:2]
        if req_id != self._req_id or self.song is None or self.cover_pix is not None:
            return
        if self._apply_cover_bytes(data):
            self._relayout()

    # ---------------- 翻译歌词 / 暂停淡出 ----------------

    def _build_trans_map(self) -> dict:
        """行号 -> 翻译文本：按时间最近（±1.2s）匹配，原文与译文相同的丢弃"""
        if not self.show_trans or not self.trans or not self.lines:
            return {}
        out = {}
        for i, (t, txt) in enumerate(self.lines):
            best, bd = "", 1.2
            for tt, tx in self.trans:
                d = abs(tt - t)
                if d < bd:
                    bd, best = d, tx
            if best and norm_text(best) != norm_text(txt):
                out[i] = best
        return out

    def _build_roma_map(self) -> dict:
        """行号 -> 罗马音文本（与翻译同一匹配规则；仅在开启显示时构建）"""
        if not self.show_roma or not self.roma or not self.lines:
            return {}
        out = {}
        for i, (t, txt) in enumerate(self.lines):
            best, bd = "", 1.2
            for tt, tx in self.roma:
                d = abs(tt - t)
                if d < bd:
                    bd, best = d, tx
            if best and norm_text(best) != norm_text(txt):
                out[i] = best
        return out

    def _trans_for(self, idx: int) -> str:
        return self._trans_map.get(idx, "")

    def _apply_pause_opacity(self, anim: bool = True):
        """暂停时把窗口整体淡下来，播放时恢复（音频软件的通用做法）；空闲等待态保持正常亮度"""
        keep = (self.status == "PLAYING") or (self.song is None) or (not self.pause_fade)
        target = self.opacity if keep else max(0.28, self.opacity * 0.5)
        if not anim:
            self._pause_anim.stop()
            self.setWindowOpacity(target)
            return
        if abs(self.windowOpacity() - target) < 0.02:
            return
        self._pause_anim.stop()
        self._pause_anim.setStartValue(self.windowOpacity())
        self._pause_anim.setEndValue(target)
        self._pause_anim.start()

    @staticmethod
    def _fmt_time(sec: float) -> str:
        sec = max(0, int(sec))
        return "%d:%02d" % (sec // 60, sec % 60)

    # ---------------- 主循环 ----------------

    def _current_pos(self) -> float:
        if self.status == "PLAYING":
            return self.anchor_pos + (time.monotonic() - self.anchor_ts)
        return self.anchor_pos

    def _lyric_pos(self) -> float:
        """歌词时间轴位置 = 真实进度 + 全局偏移 + 本曲偏移（正值让歌词提前出现）"""
        return self._current_pos() + self.offset + self.song_offset

    def _on_line_anim(self, v):
        self._line_t = v
        self.update()

    def _apply_line_anim(self, p: QPainter):
        """切行动画：按所选样式对整行做变换（逐字上浮始终保留）"""
        t = self._line_t
        if self.anim_style == "none" or t >= 0.999:
            return
        if self.anim_style == "zoom":
            e = 0.86 + 0.14 * _out_back(t)
            c = QPointF(self.width() / 2, self.height() / 2)
            p.translate(c)
            p.scale(e, e)
            p.translate(-c)
            p.setOpacity(p.opacity() * _smoothstep(t))
        elif self.anim_style in ("fade", "pop", "wave", "fan", "typer"):
            # 这几种效果由 _draw_karaoke 逐字完成，整行只做柔和淡入
            p.setOpacity(p.opacity() * _smoothstep(t))
        else:  # slide / rise：流光滑入
            p.translate(0, (1.0 - _out_cubic(t)) * 12.0)
            p.setOpacity(p.opacity() * _smoothstep(t))

    def _set_rate(self, ms: int):
        """动态帧率：播放/动画时 30fps，暂停或等待时降到低频，省 CPU"""
        if self._timer.interval() != ms:
            self._timer.setInterval(ms)

    def _needs_repaint(self) -> bool:
        """本帧是否真的需要重绘

        旧实现每帧无脑 update()：暂停时画面一秒都没变，却照样按 10fps 让 Qt 走完
        整套「半透明窗 + 投影 + 圆角裁剪」的合成；窗口隐藏了也照跑（实测仍有 1.6% CPU）。
        这里逐项问一句「到底有没有东西在动」，没有就一个像素都不画。
        """
        if not self.isVisible():
            return False
        if self.song and self.status == "PLAYING":
            return True                      # 进度 / 逐字 / 黑胶 / 光晕都在动
        # 暂停 / 无歌（静态待机卡，10.1.2.10 静态语义）只在有动画跑时才画：
        # 旧版曾让「等待态呼吸动画」无条件重绘（6.7fps 常驻），而待机卡在商店
        # 审核改静态后已无任何动画元素，这条是无谓的常驻功耗，已删。
        return (self._line_anim.state() == QVariantAnimation.Running
                or self._size_anim.state() == QPropertyAnimation.Running
                or self._pause_anim.state() == QPropertyAnimation.Running
                or self._ctrl_anim.state() == QVariantAnimation.Running)

    def _cursor_global(self) -> QPoint:
        """全局光标位置。单独包一层：测试要打桩（PySide6 原生类型的
        静态方法没法 monkeypatch），轮询逻辑也因此可测。"""
        return QCursor.pos()

    def _reduce_motion(self) -> bool:
        """系统「减少动画」是否开启。跟随 ThemeManager（其 reduce_motion=None
        时回退到 ui_theme.system_animations_enabled()）。theme_manager 尚未建好时
        按「不减少」处理，行为与旧版一致。"""
        tm = getattr(self, "theme_manager", None)
        try:
            return bool(tm and tm.reduce_motion())
        except Exception:
            return False

    def _on_frame(self):
        # 悬停淡出靠轮询而不是 leaveEvent（原因见 leaveEvent 注释）：
        # 光标真的出了窗口矩形才开始收胶囊，落在透明间隙上时保持悬停。
        if self._hovered and not self.frameGeometry().contains(self._cursor_global()):
            self._animate_ctrl(0.0)
        self._sig_tick += 1
        if self._sig_tick >= 15:
            self._sig_tick = 0
            if os.path.exists(RESTART_SIG):
                ver = "?"
                try:
                    with open(RESTART_SIG, encoding="utf-8") as f:
                        first = (f.readline() or "").strip()
                    if "ver=" in first:
                        ver = first.split("ver=", 1)[1].split()[0]
                except OSError:
                    pass
                log("收到 v%s 接管请求，当前 v%s 退出让位" % (ver, APP_VERSION))
                try:
                    os.remove(RESTART_SIG)
                except OSError:
                    pass
                self._quit()
                return
        if not self.song:
            # 静态待机卡：无任何动画元素，不重绘；定时器只做低频巡检
            # （restart.sig 接管哨兵 / 悬停收胶囊），重绘全部由事件驱动
            self._set_rate(500)
            if self._needs_repaint():
                self.update()
            return
        pos = self._lyric_pos()
        changed = abs(pos - self._last_frame_pos) > 0.02   # 时间轴动了 → 逐字高亮要跟着动
        self._last_frame_pos = pos
        if self.lines:
            idx = -1
            for i, (t, _) in enumerate(self.lines):
                if t <= pos:
                    idx = i
                else:
                    break
            if idx == -1:
                idx = 0
                current, nxt = self._prelude_texts()
            else:
                current = self.lines[idx][1]
                nxt = self.lines[idx + 1][1] if idx + 1 < len(self.lines) else ""
            # 触发条件必须带上「文本变了」：换歌/重抓词后行号可能相同而文本不同
            if idx != self.cur_idx or current != self._current_text:
                self.cur_idx = idx
                self._current_text = current
                self._next_text = nxt
                self._fill = 0.0
                self._relayout()
                changed = True
                if self.anim_style == "none" or self._reduce_motion():
                    self._line_t = 1.0
                else:
                    self._line_anim.stop()
                    self._line_anim.start()
        animating = (self._line_anim.state() == QVariantAnimation.Running
                     or self._size_anim.state() == QPropertyAnimation.Running)
        now = time.monotonic()
        dt = min(0.2, now - self._vinyl_ts)
        self._vinyl_ts = now
        if self.style_mode == "vinyl" and self.status == "PLAYING":
            # 33⅓ 转/分 ≈ 200°/s，取 1/8 速更耐看；按真实时间积分，帧率变化也不抖
            self._vinyl_ang = (self._vinyl_ang + dt * 25.0) % 360.0
        if self.glow and self.status == "PLAYING" and not self._reduce_motion():
            self._glow_ph = (self._glow_ph + dt * 0.9) % (math.pi * 2)
        # 逐字高亮是否真的在推进：pos 还没越过当前行最后一个字的结束点。
        # 拿不准（无逐字数据 / 异常）就按「在动」处理，宁可多画也不冻结。
        karaoke_moving = True
        if 0 <= self.cur_idx < len(self.lines):
            w = (self.words or {}).get(self.cur_idx)
            if w:
                try:
                    last_end = max(float(a[0]) + float(a[1]) for a in w)
                    karaoke_moving = pos < last_end
                except (TypeError, ValueError, IndexError):
                    karaoke_moving = True
        if self.status == "PLAYING" or animating:
            if animating or karaoke_moving or self.style_mode == "vinyl":
                self._set_rate(self._frame_ms)
            else:
                # 句间空隙：逐字已唱完，只剩光晕在慢呼吸（0.9rad/s，肉眼无感）。
                # 降到 ~12fps 省 CPU，但取「到下一句的剩余时间」与 80ms 的较小值，
                # 保证在下一句开始前醒来，不会让新句首字延迟点亮。
                ms = 80
                if 0 <= self.cur_idx + 1 < len(self.lines):
                    ms = max(16, min(80,
                                     int((self.lines[self.cur_idx + 1][0] - pos) * 1000)))
                self._set_rate(ms)
        elif self._needs_repaint():
            self._set_rate(100)
        else:
            # 完全静止（暂停且无动画）：定时器只做低频巡检，画面由「变化」驱动重绘
            self._set_rate(250)
        if changed or self._needs_repaint():
            self.update()

    def _line_fraction(self) -> float:
        if self.cur_idx < 0 or self.cur_idx >= len(self.lines):
            return 0.0
        t0 = self.lines[self.cur_idx][0]
        if self.cur_idx + 1 < len(self.lines):
            t1 = self.lines[self.cur_idx + 1][0]
        else:
            end = float(self.song.get("duration") or 0.0)
            t1 = min(t0 + 8.0, end) if end > t0 else t0 + 8.0
        if t1 <= t0:
            return 1.0
        return (self._lyric_pos() - t0) / (t1 - t0)

    # ---------------- 长空档淡化 ----------------

    def _gap_dim_plan(self, idx: int):
        """本行是不是「后面空了一大段」；是则返回该开始淡化的位置（秒）。

        参照物用**这首歌自己的中位行间隔**，而不是写死的秒数：慢歌一句唱 8 秒很
        正常，快歌 8 秒已经空了三句。只有「本行时长 > max(12s, 中位×2.5)」才认作
        空档——不然正常行也会被淡，那就成了随机闪烁。
        """
        n = len(self.lines)
        if idx < 0 or idx + 1 >= n:
            return None                 # 最后一句：后面没有「该换行」可比，不淡
        try:
            t0 = float(self.lines[idx][0])
            t1 = float(self.lines[idx + 1][0])
        except (TypeError, ValueError, IndexError):
            return None
        span = t1 - t0
        if span <= 0:
            return None
        gaps = sorted(float(self.lines[i + 1][0]) - float(self.lines[i][0])
                      for i in range(n - 1))
        med = gaps[len(gaps) // 2] if gaps else 0.0
        hold = max(GAP_DIM_MIN_HOLD, med * GAP_DIM_SPAN_RATIO)
        if span <= hold:
            return None
        return t0 + hold

    def _gap_dim(self) -> float:
        """当前这句的不透明度系数（1.0 = 不淡）。

        缓存按 (行号, 行数, 本行起始时间) 失效：换行、换歌、重抓词都会变其中一项，
        不必去挂每次 lines 赋值的地方。否则每帧都要排序一次中位间隔（30fps 纯浪费）。
        """
        if self.status != "PLAYING" or not self.lines:
            return 1.0
        try:
            t0 = float(self.lines[self.cur_idx][0])
        except (TypeError, ValueError, IndexError):
            return 1.0
        key = (self.cur_idx, len(self.lines), t0)
        if key != self._gap_key:
            self._gap_key = key
            self._gap_from = self._gap_dim_plan(self.cur_idx)
        if self._gap_from is None:
            return 1.0
        held = self._lyric_pos() - self._gap_from
        if held <= 0:
            return 1.0
        k = _smoothstep(held / GAP_DIM_FADE)
        return 1.0 - (1.0 - GAP_DIM_ALPHA) * k

    # ---------------- 逐字时间轴 ----------------

    def _char_spans(self, idx: int, text: str):
        """返回每个字符的 (起, 止) 秒；无逐字数据时按行内均匀分布（结果按行缓存）"""
        cached = self._spans_cache.get(idx)
        if cached is not None and cached[0] == text:
            return cached[1]
        spans = self._build_char_spans(idx, text)
        self._spans_cache[idx] = (text, spans)
        return spans

    def _build_char_spans(self, idx: int, text: str):
        n = len(text)
        spans = [None] * n
        wl = self.words.get(idx) or []
        k = 0
        for (t0, dur, chunk) in wl:
            L = max(1, len(chunk))
            for j in range(L):
                if k >= n:
                    break
                spans[k] = (t0 + dur * (j / L), t0 + dur * ((j + 1) / L))
                k += 1
        missing = [i for i in range(n) if spans[i] is None]
        if missing:
            line_t0 = self.lines[idx][0]
            line_t1 = self.lines[idx + 1][0] if idx + 1 < len(self.lines) else line_t0 + 8.0
            covered = [s for s in spans if s is not None]
            if covered:
                start = max(s[1] for s in covered)
                # 逐字数据本身若已接近/超出行尾，先夹回来，否则后面全排到行外
                start = min(start, max(line_t0, line_t1 - 0.5))
            else:
                start = line_t0
            # 关键：未覆盖到的字必须在「本行结束前」唱完。
            # 旧逻辑是从 start 再往后摊固定 spread 秒，会溢出到下一行的时间轴上，
            # 导致后半句永远点不亮 —— 表现为「只亮前几个字就跳下一行」。
            end_by = max(start + 0.30, line_t1 - 0.15)
            remain = end_by - start
            for j, i in enumerate(missing):
                spans[i] = (start + remain * j / len(missing),
                            start + remain * (j + 1) / len(missing))
        self._fit_spans_to_line(spans, idx)
        return spans

    def _fit_spans_to_line(self, spans, idx):
        """把逐字时间轴等比缩放，铺满「行的实际时长」。

        逐字数据（网易云 YRC / 增强 LRC）通常只标到人声唱完为止，而行的时间戳
        一直排到下一句开始（中间常夹着尾奏、间奏，一句话唱完挂着几十秒很常见）。
        两者对不齐时，高亮会在行首一两秒就全部点亮，然后整行静止到换行 ——
        看上去就是「进度三四秒才更新一次」「看不到播放到哪了」。

        这里保持每个字之间的相对节奏不变，把整段跨度等比拉伸到行时长
        （尾部留 8% 余韵），让高亮像进度条一样从头到尾持续推进。
        本来就贴合的时间轴（ratio 0.90~1.05）不动；拉伸不设上限——
        「高亮贴着播放进度走」比「贴着人声走」更重要，人声只占行首
        一小截时长，按人声走就等于行尾长时间静止。
        """
        cov = [s for s in spans if s is not None]
        if len(cov) < 2 or idx < 0 or idx >= len(self.lines):
            return
        t0 = self.lines[idx][0]
        t1 = self.lines[idx + 1][0] if idx + 1 < len(self.lines) else t0 + 8.0
        span = t1 - t0
        if span <= 0.4:
            return
        ws = min(s[0] for s in cov)
        we = max(s[1] for s in cov)
        if we <= ws:
            return
        ratio = (we - ws) / span
        if 0.90 <= ratio <= 1.05:          # 本来就跟行时长贴合，别去动它
            return
        scale = (span * 0.92) / (we - ws)
        scale = max(0.5, min(30.0, scale))  # 下限防数据毛刺；上限只挡荒谬值
        for i, s in enumerate(spans):
            if s is None:
                continue
            spans[i] = (t0 + (s[0] - ws) * scale, t0 + (s[1] - ws) * scale)
        # 逐字数据可能整体早于/晚于行时间戳，缩放后仍可能探到下一行，收一下尾
        tail = max(s[1] for s in spans if s is not None)
        if tail > t1 - 0.05:
            k = max(0.05, (t1 - 0.05 - t0) / max(0.05, tail - t0))
            for i, s in enumerate(spans):
                if s is None:
                    continue
                spans[i] = (t0 + (s[0] - t0) * k, t0 + (s[1] - t0) * k)

    def _accent_at(self, t: float) -> QColor:
        t = min(1.0, max(0.0, t))
        a, b = self.accent1, self.accent2
        return QColor(int(a.red() + (b.red() - a.red()) * t),
                      int(a.green() + (b.green() - a.green()) * t),
                      int(a.blue() + (b.blue() - a.blue()) * t))

    def _halo_pens(self, w: float) -> tuple:
        """柔和描边笔。halo_layers=2：宽而淡外圈 + 细而深内圈（原方案，最耐看）；
        =1：单支折中笔（够宽托起 + 够深定边缘），strokePath 少一趟（paint 的 67% 在这）。
        默认 1（性能优先，观感轻微取舍）；config 里 "halo_layers": 2 可回双层。
        """
        if w <= 0:
            return ()
        try:
            layers = int(self.cfg.get("halo_layers", 1))
        except (TypeError, ValueError):
            layers = 1
        layers = 2 if layers >= 2 else 1
        key = (round(w, 2), layers)
        cached = _HALO_PENS_CACHE.get(key)
        if cached is not None:
            return cached
        if layers == 1:
            # 折中：宽度取内外之间、alpha 也居中，一层同时负责「托起」和「定边缘」。
            pens = (QPen(tints.black(120), w * 1.15),)
        else:
            pens = (QPen(tints.black(88), w * 1.45),
                    QPen(tints.black(150), w * 0.88))
        for pen in pens:
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
        _HALO_PENS_CACHE[key] = pens
        return pens

    def _halo_cache_enabled(self) -> bool:
        # 默认关：实测（确定性单帧 + live 60s）轮廓缓存省下的 strokePath 被每帧
        # 重算包围盒/查表开销抵消，无可测 CPU 收益，而它要拿逐字上浮动画去换——
        # 纯亏，故默认关，保留代码与 [16x] 像素等值测试供日后启用。
        try:
            return bool(int(self.cfg.get("halo_cache", 0)))
        except (TypeError, ValueError):
            return False

    def _halo_layer_cached(self, p, paths, halo, halo_w, text, font, dim_alpha):
        """把整行的外描边光栅化成一张位图缓存，返回 (pixmap, blit_x, blit_y) 或 None。

        仅当几何**静态**时可用：rise/slide 样式、入场动画已结束、rise 已归零。
        命中就省掉每帧 strokePath（paint 的大头）。缓存渲染与现算渲染必须逐像素
        一致（smoke [16x] 硬验），否则不合入。不可用时返回 None，调用方走原 strokePath。
        """
        if not self._halo_cache_enabled():
            return None
        if self.anim_style not in ("rise", "slide") or self._line_t < 0.999:
            return None
        if not paths:
            return None
        minx = miny = 1e18
        maxx = maxy = -1e18
        for tp in paths:
            r = tp.boundingRect()
            if r.left() < minx:
                minx = r.left()
            if r.top() < miny:
                miny = r.top()
            if r.right() > maxx:
                maxx = r.right()
            if r.bottom() > maxy:
                maxy = r.bottom()
        if minx > maxx:
            return None
        pad = int(self._px(halo_w) * 1.15 / 2.0) + 3
        bx = int(minx) - pad
        by = int(miny) - pad
        w = int(maxx) - bx + pad + 1
        h = int(maxy) - by + pad + 1
        if w <= 0 or h <= 0 or w > 4000 or h > 4000:
            return None
        key = (text, font.family(), font.pixelSize(), round(halo_w, 2),
               dim_alpha, bx, by)
        hit = _HALO_LAYER_CACHE.get(key)
        if hit is not None:
            return hit
        pm = QPixmap(w, h)
        pm.fill(Qt.transparent)
        gp = QPainter(pm)
        gp.setRenderHints(p.renderHints())      # 与主 painter 同 AA，保证像素一致
        gp.translate(-bx, -by)
        line = QPainterPath()
        for tp in paths:
            line.addPath(tp)
        for pen in halo:
            gp.strokePath(line, pen)
        gp.end()
        layer = (pm, bx, by)
        if len(_HALO_LAYER_CACHE) > 64:
            _HALO_LAYER_CACHE.clear()
        _HALO_LAYER_CACHE[key] = layer
        return layer

    def _on_ctrl_anim(self, v):
        if self._ctrl_setting_up:
            # QVariantAnimation 在 setEndValue（甚至 state 还是 Stopped 时）会
            # 同步发一次 valueChanged(起始值)——从 ctrl_t=0 淡入时这个值就是
            # 0.0，旧判定把它当成「淡出结束」，立刻复位 _hovered 并收回 48px
            # 预留行，结果窗口塌回矮高度、胶囊却淡到全不透明，36px 只露出几
            # 像素（用户看到的「控制条只展开一半」）。装弹期间的脉冲一律忽略。
            return
        self._ctrl_t = v
        if v <= 0.0:
            # 胶囊收了，残留的悬停/按压格也要清掉：否则下次展开时那格
            # 一出现就是「被按住」的样子。
            self._hover_cell = -1
            self._flash_cell = -1
        if v <= 0.0 and self._hovered:
            # 悬停结束：等胶囊完全淡出之后才收回底部预留行，
            # 否则胶囊会在收缩过程中叠回歌词上淡出（旧版就是这么闪的）
            self._hovered = False
            self._relayout()
        self.update()

    def _animate_ctrl(self, target: float):
        self._ctrl_setting_up = True
        try:
            self._ctrl_anim.stop()
            self._ctrl_anim.setStartValue(self._ctrl_t)
            self._ctrl_anim.setEndValue(target)
            self._ctrl_anim.start()
        finally:
            self._ctrl_setting_up = False

    def _show_ctrl_if_hover(self):
        if self._hovered:
            self._animate_ctrl(1.0)

    def enterEvent(self, e):
        # 先把窗口加高（动画 300ms），胶囊再淡入 —— 胶囊一出现就已经在自己的
        # 预留行里，不会像旧版那样直接画在下一句歌词 / 进度条上
        self._hovered = True
        self._relayout()
        if self._size_anim.state() == QPropertyAnimation.Running:
            # 那一行还在长：此刻淡入，胶囊底部会被窗口边切掉一截（加高到 45%
            # 前位置不够）。等加高过半再淡入，视觉上是「先让位、再出现」。
            QTimer.singleShot(150, self._show_ctrl_if_hover)
        else:
            self._animate_ctrl(1.0)

    def leaveEvent(self, e):
        # 不在这里淡出。分层窗口按「像素 alpha」命中：鼠标从内容移向胶囊要跨过
        # 中间的透明间隙（内容下缘到胶囊之间的 6px、边距等），OS 会判定光标
        # 「已离开窗口」并发 leave —— 但光标明明还悬在悬浮层上。若立刻淡出，
        # 就会进入 进入→加高→离开→收回→再进入 的循环（悬停乱跳的另一半根因）。
        # 淡出改由 _on_frame 轮询全局光标位置触发：真出了窗口矩形才收。
        pass

    def showEvent(self, e):
        super().showEvent(e)
        t = getattr(self, "_timer", None)
        if t is not None and not t.isActive():
            t.start()                    # 重新可见：恢复帧定时器（隐藏期间它是停的）
        self._last_frame_pos = -1e9      # 强制下一帧重绘一次
        self._clamp_into_screen()        # 期间显示器可能变了/配置里存着屏外坐标
        if getattr(self, "hide_from_capture", False):
            # 原生句柄可能因 setWindowFlag / 重新 show 被重建，每次显示都补一次。
            if not self._apply_capture_affinity():
                self.hide_from_capture = False
                self._save_position()
        self.update()

    def _clamp_into_screen(self):
        """把窗口整个夹回所在屏幕的工作区（availableGeometry，去掉任务栏）。

        用户实测：自由摆放的窗口停在屏幕边缘外时，卡片被屏幕裁掉一块；悬停
        为控制条加高的那 48px 又朝屏幕外侧长，胶囊整行落到屏幕外"出不来"。
        任何尺寸变化 / 拖拽 / 显示 / 恢复配置后都调它，保证窗口永远完整可见。
        """
        scr = self.screen()
        if scr is None:
            return
        avail = scr.availableGeometry()
        w, h = self.width(), self.height()
        nx = min(max(self.x(), avail.left()),
                 max(avail.left(), avail.right() - w + 1))
        ny = min(max(self.y(), avail.top()),
                 max(avail.top(), avail.bottom() - h + 1))
        if nx != self.x() or ny != self.y():
            self.move(nx, ny)

    def hideEvent(self, e):
        super().hideEvent(e)
        # 隐藏（托盘「隐藏歌词」）：整条帧定时器停掉，空转开销归零。
        # 旧实现里隐藏后仍按 33ms 跑 _on_frame，实测白烧 1.6% CPU。
        t = getattr(self, "_timer", None)
        if t is not None:
            t.stop()
        # 定时器停了，悬停轮询也就停了 —— 隐藏时把悬停态直接复位，
        # 否则再次显示会带着一块未淡出的旧胶囊
        self._ctrl_anim.stop()
        self._ctrl_t = 0.0
        self._hovered = False

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # 贴边预设要跟着新尺寸重新落位：悬停为控制条加高的那几十像素，必须朝
        # 屏幕内侧长，不能越过锚点往任务栏方向顶（free = 用户拖的，保持左上角不动）
        if getattr(self, "_restore_position_done", False) and self.pos_preset != POS_FREE:
            self.move(*self._preset_point(self.pos_preset))
        # 自由摆放贴着屏幕下缘时，悬停加高会把窗口底压出屏幕外 —— 每次尺寸
        # 变化都夹回工作区，控制条才不会"长到屏幕外面去"
        self._clamp_into_screen()

    # ---------------- 悬浮控制条（一键播放控制） ----------------

    CTRL_CELL = 34
    CTRL_N = 6          # 上一首 播放/暂停 下一首 屏保 锁定 设置
    CTRL_H = 36         # 胶囊高度（悬停时窗口底部为它预留 CTRL_H + 12 的一行）

    def _ctrl_reserve(self) -> int:
        """悬停时窗口底部额外预留的高度；非悬停为 0（内容几何完全不变）"""
        return (self.CTRL_H + 12) if self._hovered else 0

    def _ctrl_min_window_w(self) -> int:
        """悬停时窗口宽度下限：至少装得下整条胶囊（左右各留 4px）。

        胶囊宽 6*CTRL_CELL+8=212 不随字号缩放，而各主题的窗口最小宽都比它
        窄（原生浮字短句 + font_scale 0.7 时仅约 202px，ios 约 207px）——
        `_ctrl_rect` 右锚定 `width - m - 212` 会算出负的左边，胶囊左端
        （上一首按钮整格）被窗口裁掉。悬停加宽由 300ms 尺寸动画顺带完成，
        收回悬停后窗口照旧缩回窄尺寸，非悬停观感不变。"""
        return self.CTRL_N * self.CTRL_CELL + 8 + 2 * 4

    def _content_rect(self) -> QRectF:
        """内容卡片区域：glass/ios/spotify 的卡片、vinyl 的内容中线都从这里推导。

        这是「几何即真相」的单一来源 —— 绘制与回归测试读同一个矩形，
        悬停时底部让出的那条就是控制条的位置。

        尺寸取 `_relayout` 存下的 `_layout_size` 而不是从窗口尺寸反推：
        反推会把 300ms 的加高动画当成内容变化，卡片先塌陷一整行再弹回来。
        """
        m = self._margin()
        pw, ph = self._layout_size
        return QRectF(m, m, pw, ph)

    def _ctrl_rect(self) -> QRectF:
        """锚在「内容区下缘 + 6px」而不是窗口底边。

        悬停时窗口要往下长高 48px（300ms 动画）：若锚窗口底边，胶囊会跟着
        底边一路滑走，鼠标原指着的那个点在动画结束后变成透明像素 —— 而本窗口
        是逐像素命中的分层窗口（透明处直接穿透），于是 leave → 收回 → 再进入
        无限循环，表现就是用户看到的「悬停时乱跳」。锚到内容区下缘后，胶囊
        在屏幕上的位置从出现到消失一个像素都不动。
        """
        w = self.CTRL_N * self.CTRL_CELL + 8
        m = self._margin()
        top = self._content_rect().bottom() + 6.0
        # 右锚定可能算出负的左边（窗口比胶囊还窄的窄窗场景）：夹回窗口内，
        # 优先保证右侧贴边距、左侧至少 4px，两端都不许出窗被裁
        left = min(self.width() - m - w, self.width() - w - 4.0)
        left = max(left, 4.0)
        return QRectF(left, top, w, self.CTRL_H)

    def _bar_hovered(self) -> bool:
        """指针停在悬浮条上（胶囊已展开）时，进度轨道加粗、滑珠变大。

        和播放器刻度带同一个意思：让「这一条可以被针对」看得出来。
        """
        return self._ctrl_t > 0.5 and self._hovered

    def _ctrl_button_at(self, pos) -> int:
        r = self._ctrl_rect()
        if self._ctrl_t < 0.5 or not r.contains(QPointF(pos)):
            return -1
        idx = int((pos.x() - r.left() - 4) // self.CTRL_CELL)
        return idx if 0 <= idx < self.CTRL_N else -1

    def _cell_rect(self, i: int, r: QRectF) -> QRectF:
        return QRectF(r.left() + 4 + i * self.CTRL_CELL, r.top(),
                      self.CTRL_CELL, r.height())

    def _stroke(self, p: QPainter, path: QPainterPath, pen: QPen):
        """只描边，不填充。

        QPainter.drawPath() 会顺带用「当前画刷」填充路径 —— 如果前面某个绘制
        （例如进度条白色滑块）留下了未复位的有色画刷，本想画 1px 边框的
        drawPath 会把整块区域涂成实色。控制条变白块就是这么来的。这里统一
        在描边前强制 NoBrush，让所有描边调用都不受上游画笔状态影响。
        """
        p.save()
        p.setBrush(Qt.NoBrush)
        p.setPen(pen)
        p.drawPath(path)
        p.restore()

    def _paint_controls(self, p: QPainter):
        r = self._ctrl_rect()
        p.save()
        p.setOpacity(p.opacity() * self._ctrl_t)
        bg = QPainterPath()
        bg.addRoundedRect(r, r.height() / 2, r.height() / 2)      # 胶囊形，比圆角矩形更现代
        # 胶囊底改成竖向渐变 + 上缘内高光：纯平色读起来像一块塑料，渐变的"上亮下暗"
        # 加上顶部那条细亮线，才像一块有厚度、有受光的玻璃。
        cg = QLinearGradient(0, r.top(), 0, r.bottom())
        cg.setColorAt(0.0, tints.with_alpha(tints.GLASS_PANEL_TOP, 226))
        cg.setColorAt(0.55, tints.with_alpha(tints.GLASS_PANEL_MID, 218))
        cg.setColorAt(1.0, tints.with_alpha(tints.GLASS_PANEL_BOTTOM, 228))
        p.fillPath(bg, QBrush(cg))
        self._stroke(p, bg, QPen(tints.white(38), 1))
        if r.height() > 16:
            # 顶部内高光：把内缩 1px 的同一胶囊描边裁到上半部，只剩一条上缘亮弧
            hi = QPainterPath()
            hi.addRoundedRect(r.adjusted(1, 1, -1, -1),
                              r.height() / 2 - 1, r.height() / 2 - 1)
            p.save()
            p.setClipRect(QRectF(r.left(), r.top(), r.width(), r.height() * 0.5))
            self._stroke(p, hi, QPen(tints.white(34), 1))
            p.restore()
        # 全部矢量绘制，不用符号字体
        white = tints.white(232)
        accent = QColor(self.accent1)
        # 每格都是一枚实体键：静默时只剩图标，指针压上去才浮出键面，按下再压暗
        # 一点 —— 和主播放器的按压键同一套「有厚度」的观感，不再是六个飘着的
        # 大字形（用户反馈「按钮没有新版本播放器做得好」）。
        glyphs = {0: "prev", 2: "next", 3: "saver", 5: "gear"}
        for i in range(self.CTRL_N):
            cr = self._cell_rect(i, r)
            cc = cr.center()
            rad = max(11.0, min(cr.width(), cr.height()) / 2.0 - 4.0)
            pressed = (i == self._flash_cell)
            hovered = (i == self._hover_cell and not pressed)
            if i == 1:
                if self.status == "PLAYING":
                    halo = QColor(accent)
                    halo.setAlpha(70)
                    p.setPen(Qt.NoPen)
                    p.setBrush(halo)
                    p.drawEllipse(cc, rad + 2.6, rad + 2.6)
                # 主键也吃 hover / press：悬停微涨 0.8px，按下把「厚度」压到 0.6px 并压暗
                pr = rad + (0.8 if hovered else 0.0) - (1.0 if pressed else 0.0)
                depth = 0.6 if pressed else 2.0
                face = accent.darker(122) if pressed else accent
                p.setPen(Qt.NoPen)
                p.setBrush(face.darker(116))
                p.drawEllipse(QPointF(cc.x(), cc.y() + depth), pr, pr)
                p.setBrush(face)
                p.drawEllipse(QPointF(cc.x(), cc.y() - depth), pr, pr)
                p.save()
                p.setClipRect(QRectF(cc.x() - pr, cc.y() - pr, pr * 2, pr * 0.9))
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(tints.white(58 if not pressed else 34), 1))
                p.drawEllipse(QRectF(cc.x() - pr + 1.0, cc.y() - pr + 1.0,
                                     pr * 2 - 2.0, pr * 2 - 2.0))
                p.restore()
            elif hovered or pressed:
                p.setPen(Qt.NoPen)
                p.setBrush(tints.white(66 if pressed else 44))
                p.drawEllipse(cc, rad, rad)
            else:
                # 静默时也留一枚极淡的键面：否则「一颗蓝圆 + 五个飘着的字形」
                # 读起来轻重不均，像是只有播放键是按钮。
                p.setPen(Qt.NoPen)
                p.setBrush(tints.white(13))
                p.drawEllipse(cc, rad, rad)
            # 图标框比键面小一档：四周留呼吸位，字形不顶着胶囊边
            side = rad * 1.34
            box = QRectF(cc.x() - side / 2, cc.y() - side / 2, side, side)
            if i == 1:
                draw_media_glyph(p, "pause" if self.status == "PLAYING" else "play",
                                 box, tints.white(246))
            elif i == 4:
                draw_lock_glyph(p, box, self.locked)
            else:
                draw_media_glyph(p, glyphs[i], box,
                                 white if i != 3 else tints.white(200))
        p.restore()

    # ---------------- 布局 ----------------

    def _title_text(self):
        return "%s · %s" % (self.song.get("title") or _tr("未知歌曲"),
                            self.song.get("artist") or _tr("未知歌手"))

    NO_LYRIC_HINT_KEY = "♫ 纯音乐或暂无歌词"   # 占位文案原文（i18n key）；布局与绘制必须同源

    def _idle_current_text(self) -> str:
        """当前行空位时的回退文案，按情况区分：

        · 有歌词但还没唱到（前奏/间奏）→ 「♪ 歌名」。前奏期显示「纯音乐或暂无
          歌词」会让人以为第一句歌词丢了（用户反馈的"不显示第一行歌词"就是这个）。
        · 真没歌词 → 纯音乐占位。
        布局（_pill_size 估宽）与绘制必须同源，都走这里。
        """
        if self.lines:
            return "♪ " + self._title_text()
        # 歌词全部源失败、自动重试进行中：别再显示「纯音乐或暂无歌词」——
        # 那会让用户以为这首歌本来没词，实际是网络没连上（2026-11-11 实测：
        # 本机到 Cloudflare 整段不通时，欧美歌就是这个表现）。
        # 2026-11-14：再区分「网络不可用」（≥2 源网络级失败）与「无匹配」，
        # 断网时用户一眼知道该去检查网络而不是以为歌没词。
        if getattr(self, "_retry_timer", None) is not None and self._retry_timer.isActive():
            if getattr(self, "_net_down", False):
                return _tr("♪ 网络不可用，正在自动重试…")
            return _tr("♪ 歌词获取失败，正在自动重试…")
        return _tr(self.NO_LYRIC_HINT_KEY)

    def _tr_text(self) -> str:
        # 当前行没内容（无歌词 / 歌词未加载）时不垫翻译
        if self.cur_idx < 0 or not self._current_text:
            return ""
        t = self._trans_for(self.cur_idx)
        if t:
            return t
        # 该行没有译文时回落到罗马音（日/韩歌跟唱；二者不会同时占一行）
        if self.show_roma:
            return self._roma_map.get(self.cur_idx, "")
        return ""

    def _prelude_texts(self):
        """前奏/间奏期（还没唱到第一句）的 (当前行, 下一行) 文案。

        第一句直接放进当前行、以「未唱态」显示（逐字进度按 pos 实时计算，此刻
        全暗，唱到自然点亮），下一行挂第二句。旧设计把第一句压在"下一行"小字里、
        当前行显示歌名/纯音乐占位 —— 用户会当成"第一行歌词不显示"（纯音乐占位
        更是误导，明明有歌词）。第一句入场动画改在歌词加载完成时播，唱到时不再
        重播（行已经就在位置上）。
        """
        nxt = self.lines[1][1] if len(self.lines) > 1 else ""
        return self.lines[0][1], nxt

    def _time_text(self) -> str:
        if not self.show_time:
            return ""
        # 曲末播放器上报的 position 会略微超过 end_time，会画成「1:51 / 1:50」
        # （进度条已满还要再涨一秒）。当前值 clamp 到总长。
        pos = self._current_pos()
        if self.duration > 0:
            pos = min(pos, self.duration)
        cur = self._fmt_time(pos)
        if self.duration > 0:
            t = "%s / %s" % (cur, self._fmt_time(self.duration))
        elif self.status in ("PLAYING", "PAUSED") and self._current_pos() > 0.5:
            # 总长不可信（播放器把 end_time 报得比已播放还小，见 _apply_tick 的
            # 脏数据防护）：只显示「已播放多久」，别显示错误的「6:53 / 0:34」。
            t = cur
        else:
            return ""
        # 暂停时给可辨识的标记（2026-11-14）：原来只把整窗淡到 50%，
        # 在壁纸色块上很难看出差别，用户会把「按了暂停」当成「歌词卡住」。
        if self.status != "PLAYING" and self.song:
            return _tr("已暂停") + " · " + t
        return t

    def _song_text_metrics(self, fm_c, fm_n, fallback=""):
        """整首歌的稳定文字宽度（2026-11-15）。

        为什么需要：卡片尺寸原来取「当前句 / 下一句 / 译文」的宽度，于是每换一句
        就重新排版一次 —— 真机实测 3.2 次/分钟、宽度 572↔911（跨度 339px），高度
        在有/无译文的行之间 315↔288 反复跳（同一首歌里 8 次）。这里按整首算一遍
        并缓存，卡片整首歌纹丝不动，只在换歌/改字号/开关译文时重算。

        返回 (最宽行@当前字号, 最宽行@次行字号, 最宽译文@次行字号, 有无译文, 有无下一句)。
        """
        if not self.lines:
            fb = fallback or ""
            return (fm_c.horizontalAdvance(fb), fm_n.horizontalAdvance(fb), 0.0,
                    False, False)
        # 缓存键必须覆盖**所有会影响尺寸的输入**：译文/罗马音的映射条数也在内
        # —— 只按 self.trans 计数时，`set_show_trans(False)` 清空 _trans_map 后键没变，
        # 会命中旧缓存，高度不减一行（2026-11-15 被 205 巡检揪出来）。
        key = (self._req_id, len(self.lines), len(self.trans or []),
               len(getattr(self, "_trans_map", {}) or {}),
               len(getattr(self, "_roma_map", {}) or {}), self.style_mode,
               round(self.font_scale, 3), bool(self.show_trans),
               bool(self.show_roma), self.font_family)
        c = getattr(self, "_size_cache", None)
        if c and c[0] == key:
            return c[1]
        w_c = w_n = w_tr = 0.0
        for item in self.lines:
            try:
                txt = item[1] or ""
            except (IndexError, TypeError):
                txt = ""
            if txt:
                w_c = max(w_c, fm_c.horizontalAdvance(txt))
                w_n = max(w_n, fm_n.horizontalAdvance(txt))
        # 译文宽度必须取**绘制真源** `_trans_map`（`_trans_for` 读的就是它）。
        # 早先直接读原始 self.trans，遇到"只有映射没原始列表"的状态会把行数算少。
        tm = getattr(self, "_trans_map", None) or {}
        if tm:
            tr_texts = [v for v in tm.values() if v]
        else:
            tr_texts = [it[1] for it in (self.trans or [])
                        if len(it) > 1 and it[1]]
        for txt in tr_texts:
            w_tr = max(w_tr, fm_n.horizontalAdvance(txt))
        if self.show_roma:
            for v in (getattr(self, "_roma_map", {}) or {}).values():
                if v:
                    w_tr = max(w_tr, fm_n.horizontalAdvance(v))
        has_tr = w_tr > 0 and (bool(self.show_trans) or bool(self.show_roma))
        out = (w_c, w_n, w_tr, has_tr, len(self.lines) > 1)
        self._size_cache = (key, out)
        return out

    def _pill_size(self):
        """卡片尺寸入口：内核按整首算好，再夹到屏幕可用宽度。

        夹屏这步不能省 —— 宽度改成"按整首最宽句定值"后，长句会让卡片整首都很宽，
        窄屏上就会横向溢出；而 `_clamp_into_screen` 只能挪位置、缩不了尺寸
        （smoke_test 的「窗口夹回屏幕工作区」就是被这条揪出来的）。
        """
        w, h = self._pill_size_core()
        scr = self.screen()
        if scr is not None:
            limit = scr.availableGeometry().width() - 2 * self._margin()
            w = min(w, max(self._px(200), limit))
        return w, h

    def _pill_size_core(self):
        m = self._margin()
        if not self.song:
            if self.style_mode == "native":
                fm_c = QFontMetrics(self._font_cur(self._px(30)))
                fm_n = QFontMetrics(self._font_reg(self._px(15)))
                _it, _is = idle_texts()[:2]
                w = max(fm_c.horizontalAdvance(_it),
                        fm_n.horizontalAdvance(_is))
                return (w + 2 * m, fm_c.height() + 5 + fm_n.height() + 2 * m)
            if self.style_mode == "vinyl":
                disc = self._px(VINYL_DISC)
                fm_c = QFontMetrics(self._font_cur(self._px(20)))
                w = 2 * m + disc + self._px(VINYL_GAP)
                w += fm_c.horizontalAdvance(idle_texts()[2])
                return (w, 2 * m + disc)
            if self.style_mode == "ios":
                return self._px(340), self._px(96)
            if self.style_mode == "spotify":
                return self._px(320), self._px(80)
            return self._px(330), self._px(78)
        if self.style_mode == "native":
            fm_c = QFontMetrics(self._font_cur(self._px(32)))
            fm_n = QFontMetrics(self._font_reg(self._px(16)))
            cov_gap = (self._px(COVER_N) + self._px(GAP_N)) if self.show_cover else 0
            avail = self._px(940) - 2 * m - cov_gap
            fb = self._current_text or ("♪ " + self._title_text())
            _w_c, _w_n, _w_tr, has_tr, has_nxt = self._song_text_metrics(fm_c, fm_n, fb)
            # 宽度跟当前句走（理由同 glass 分支）：整首最宽句会把卡片永久撑宽。
            w_cur = min(fm_c.horizontalAdvance(fb), avail)
            w_nxt = (min(fm_n.horizontalAdvance(self._next_text or ""),
                         w_cur + self._px(120)) if self._next_text else 0)
            w_trc = (min(fm_n.horizontalAdvance(self._tr_text() or ""), avail)
                     if self._tr_text() else 0)
            w = max(w_cur, w_nxt, w_trc, self._px(220)) + self._px(10)
            rows = fm_c.height()
            if has_tr:
                rows += 4 + fm_n.height()
            if has_nxt:
                rows += 4 + fm_n.height()
            block = w
            return (2 * m + cov_gap + block, rows + 2 * m)
        if self.style_mode == "ios":
            f_t, f_c, f_n = (self._font_med(self._px(12)), self._font_cur(self._px(26)),
                             self._font_reg(self._px(14)))
            fm_t, fm_c, fm_n = QFontMetrics(f_t), QFontMetrics(f_c), QFontMetrics(f_n)
            pad, cov, gap = self._px(18), self._px(IOS_COVER), self._px(IOS_GAP)
            cov_w = (cov + gap) if self.show_cover else 0
            # 宽度按「当前这句 + 译文 + 下一句 + 标题」贴合内容，而不是整首最宽的
            # 那一句：否则一首歌里只要有一句很长，卡片就长期撑到最宽，当前句很短
            # 时右边空出一大片，还占屏幕。换句时的宽度变化由 _relayout 的尺寸动画平滑。
            avail = self._px(560)
            cur = self._current_text or self._title_text()
            w_c = min(fm_c.horizontalAdvance(cur), avail)
            w_title = min(fm_t.horizontalAdvance(self._title_text()), avail)
            w_tr = (min(fm_n.horizontalAdvance(self._tr_text() or ""), avail)
                    if self.show_trans else 0)
            w_n = (min(fm_n.horizontalAdvance(self._next_text or ""), avail)
                   if self._next_text else 0)
            w_text = max(w_title, w_c, w_tr, w_n, self._px(200))
            w = min(pad * 2 + cov_w + w_text, self._px(620))
            block_h = fm_t.height() + 10 + fm_c.height()
            if w_tr:
                block_h += 4 + fm_n.height()
            if w_n:
                block_h += 4 + fm_n.height()
            # 高度取「封面 / 文字块」较高者 + 上下内边距 + 底部进度条区：
            # 让封面与文字块都垂直居中，不再出现封面贴边、文字偏上。
            h = max(cov, block_h) + 2 * pad + 12
            return w, h
        if self.style_mode == "vinyl":
            disc = self._px(VINYL_DISC)
            f_c, f_n = self._font_cur(self._px(24)), self._font_reg(self._px(14))
            fm_c, fm_n = QFontMetrics(f_c), QFontMetrics(f_n)
            avail = self._px(560)
            w_c, w_n, w_tr, has_tr, has_nxt = self._song_text_metrics(
                fm_c, fm_n, self._current_text or self._title_text())
            w_text = max(min(w_c, avail),
                         min(w_n, avail) if has_nxt else 0,
                         min(w_tr, avail) if has_tr else 0,
                         self._px(220))
            rows = fm_c.height()
            if has_tr:
                rows += 4 + fm_n.height()
            if has_nxt:
                rows += 4 + fm_n.height()
            return (2 * m + disc + self._px(VINYL_GAP) + w_text,
                    2 * m + max(disc, rows + self._px(28)))
        if self.style_mode == "spotify":
            f_t, f_c, f_n = (self._font_med(self._px(11)), self._font_cur(self._px(22)),
                             self._font_reg(self._px(13)))
            fm_t, fm_c, fm_n = QFontMetrics(f_t), QFontMetrics(f_c), QFontMetrics(f_n)
            pad_l, pad_r = self._px(SP_PAD_L), self._px(SP_PAD_R)
            cov_gap = (self._px(SP_COVER) + self._px(SP_GAP)) if self.show_cover else 0
            avail = self._px(720) - pad_l - pad_r - cov_gap
            w_c, w_n, w_tr, has_tr, has_nxt = self._song_text_metrics(
                fm_c, fm_n, self._current_text or self._title_text())
            w_text = max(min(w_c, avail),
                         min(w_n, avail) if has_nxt else 0,
                         min(w_tr, avail) if has_tr else 0,
                         self._px(240))
            w = pad_l + cov_gap + w_text + pad_r
            h = 12 + fm_t.height() + 6 + fm_c.height()
            if has_tr:
                h += 4 + fm_n.height()
            if has_nxt:
                h += 4 + fm_n.height()
            h += 26
            return max(self._px(320), min(w, self._px(760))), h
        # glass：高度按字体度量推导，随字号缩放
        f_med, f_cur, f_next = (self._font_med(self._px(12)), self._font_cur(self._px(23)),
                                self._font_reg(self._px(13)))
        fm_t, fm_c, fm_n = QFontMetrics(f_med), QFontMetrics(f_cur), QFontMetrics(f_next)
        pad_l, pad_r = self._px(PAD_L), self._px(PAD_R)
        cov_gap = (self._px(COVER) + self._px(GAP)) if self.show_cover else 0
        avail = self._px(800) - pad_l - pad_r - cov_gap
        # 宽度贴合「当前这一句」，行数仍按整首算（2026-12-07 用户反馈右侧空白过宽）：
        # 旧版宽度取整首最宽那句，只要歌里有一句特别长，卡片整首就撑在最宽档，
        # 换到短句时右边空出一大片。现在宽度只跟当前句 / 译文 / 标题走，长句仍原样
        # 放得下；高度继续吃 has_tr / has_nxt（整首），换句时不会上下跳；宽度的变化
        # 由 _relayout 的尺寸动画平滑（和 ios / spotify 同一套）。
        title = self._title_text()
        cur = self._current_text or self._idle_current_text()
        _w_c, _w_n, _w_tr, has_tr, has_nxt = self._song_text_metrics(fm_c, fm_n, cur)
        w_c = min(fm_c.horizontalAdvance(cur), avail)
        w_tr = (min(fm_n.horizontalAdvance(self._tr_text() or ""), avail)
                if self.show_trans else 0)
        # 下一句是提示行：只给「当前句 + 一点余量」，整句参与撑宽会让卡片
        # 每换一行就抖一次；超出余量的部分由绘制端 elide。
        w_nxt = (min(fm_n.horizontalAdvance(self._next_text or ""),
                     w_c + self._px(120)) if self._next_text else 0)
        w_text = max(min(fm_t.horizontalAdvance(title), avail),
                     w_c, w_tr, w_nxt, self._px(240)) + self._px(10)
        w = pad_l + w_text + pad_r + cov_gap
        h = 12 + fm_t.height() + 8 + fm_c.height()
        if has_tr:
            h += 4 + fm_n.height()
        if has_nxt:
            h += 4 + fm_n.height()
        h += 30
        return max(self._px(320), min(w, self._px(830))), h

    def _relayout(self):
        pw, ph = self._pill_size()
        # 内容几何在这里定死一份：绘制（含黑胶中线、黑胶封面居中、控制条落点）
        # 一律读它，而不是拿「当前窗口高」去反推 —— 否则悬停加高的 300ms 动画里，
        # 窗口还是旧高度、预留行却已生效，卡片会先被压掉一整行再弹回来。
        self._layout_size = (pw, ph)
        w, h = (pw + 2 * self._margin(),
                ph + 2 * self._margin() + self._ctrl_reserve())
        if self._hovered:
            w = max(w, self._ctrl_min_window_w())   # 窄窗也要装得下整条胶囊
        if abs(self.width() - w) > 2 or abs(self.height() - h) > 2:
            if self._reduce_motion():
                # 减少动画：直接落位，不走尺寸补间
                self._size_anim.stop()
                self.resize(int(w), int(h))
            else:
                self._size_anim.stop()
                self._size_anim.setStartValue(self.size())
                self._size_anim.setEndValue(QSize(w, h))
                self._size_anim.start()

    def _relayout_instant(self):
        """立刻落到目标尺寸（无事件循环的离屏渲染 / 预览脚本用）。

        与 _relayout 共用同一份几何真相，避免预览里另算一遍尺寸而与真实观感分叉。
        """
        pw, ph = self._pill_size()
        self._layout_size = (pw, ph)
        m = self._margin()
        self._size_anim.stop()
        w = max(pw + 2 * m, self._ctrl_min_window_w()) if self._hovered \
            else pw + 2 * m
        self.resize(int(w), int(ph + 2 * m + self._ctrl_reserve()))

    # ---------------- 绘制 ----------------

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.TextAntialiasing)

        if self.status != "PLAYING" and not self.pause_fade:
            p.setOpacity(0.88)  # 未开自动淡出时，暂停仍在画面层压暗

        try:
            if self.style_mode == "native":
                self._paint_native(p)
            elif self.style_mode == "vinyl":
                self._paint_vinyl(p)
            elif self.style_mode == "ios":
                self._paint_ios(p)
            elif self.style_mode == "spotify":
                self._paint_spotify(p)
            else:
                self._paint_glass(p)
        except Exception:
            # 绘制异常只降级当帧，不拖崩整个程序
            log("paint error:\n" + traceback.format_exc())

        if self._ctrl_t > 0.01:
            self._paint_controls(p)

    def _paint_glow(self, p: QPainter, card: QRectF):
        """氛围光晕：卡片外圈铺一层封面主色径向渐变，播放时轻微呼吸

        只在**卡片之外**画（2026-12-02 修）：原来整窗铺渐变，卡片本体是半透明的，
        红底封面时卡片边缘一圈就是满色渐变 —— 看着像给悬浮条描了红边（用户报障
        「周围有红晕」）。裁掉卡片本体后，圆角外只剩一圈很淡的余晖；卡片样式
        （玻璃 / iOS / Spotify）干脆不画，只有黑胶那圈小圆盘还留得住光。

        注：渐变半径 = max(卡片宽, 高) × 0.6，对「宽卡片」来说其外接矩形本就覆盖
        整个窗口（四角也在渐变末端有极淡余量），所以这里不做收窄——省不到像素，
        收窄反而会把四角的余晖切出硬边。
        """
        if not self.glow or not self.song or not self.glow_usable():
            return
        c = card.center()
        r = max(card.width(), card.height()) * 0.60
        pulse = 0.80 + 0.20 * (0.5 + 0.5 * math.sin(self._glow_ph))
        a = int(104 * pulse)
        grad = QRadialGradient(c, r)
        grad.setColorAt(0.00, tints.with_alpha(self.accent1, a))
        grad.setColorAt(0.55, tints.with_alpha(self.accent2, int(a * 0.45)))
        grad.setColorAt(1.00, tints.with_alpha(self.accent2, 0))
        outer = QPainterPath()
        outer.addRect(QRectF(0, 0, self.width(), self.height()))
        hole = QPainterPath()
        hole.addRoundedRect(card, min(card.width(), card.height()) / 2.0,
                            min(card.width(), card.height()) / 2.0)
        p.save()
        p.setClipPath(outer.subtracted(hole))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(grad))
        p.drawRect(0, 0, self.width(), self.height())
        p.restore()

    def _paint_native(self, p: QPainter):
        m = self._margin()
        if not self.song:
            fm_c = QFontMetrics(self._font_cur(self._px(30)))
            fm_n = QFontMetrics(self._font_reg(self._px(15)))
            t1, t2 = idle_texts()[:2]
            self._draw_plain(p, t1, (self.width() - fm_c.horizontalAdvance(t1)) / 2,
                             m + fm_c.ascent(), self._font_cur(self._px(30)), fm_c,
                             HALO_BARE, 238)
            self._draw_plain(p, t2, (self.width() - fm_n.horizontalAdvance(t2)) / 2,
                             m + fm_c.height() + 5 + fm_n.ascent(),
                             self._font_reg(self._px(15)), fm_n, 2.4, 176)
            return

        x = m
        if self.show_cover:
            cov = self._px(COVER_N)
            c = self._content_rect()    # 封面在内容区里居中（悬停加高时不跟歌词错位）
            self._paint_cover(p, x, c.top() + (c.height() - cov) / 2, cov, 10)
            x += cov + self._px(GAP_N)

        avail = self.width() - x - m
        f_next = self._font_reg(self._px(16))
        fm_n = QFontMetrics(f_next)
        raw_cur = self._current_text or ("♪ " + self._title_text())
        f_cur, fm_c = self._fit_font(self._font_cur, self._px(32), raw_cur, avail)
        cur = fm_c.elidedText(raw_cur, Qt.ElideRight, max(60, avail))

        p.save()
        self._apply_line_anim(p)
        if self.cur_idx >= 0 and self.lines and self._current_text:
            self._draw_karaoke(p, cur, x, m + fm_c.ascent(), f_cur, fm_c,
                               self.cur_idx, halo_w=HALO_BARE, dim_alpha=DIM_BARE, rise=5.0)
        else:
            self._draw_plain(p, cur, x, m + fm_c.ascent(), f_cur, fm_c, HALO_BARE, 238)
        y_row = m + fm_c.height() + 4 + fm_n.ascent()
        tr = self._tr_text()
        if tr:
            self._draw_trans(p, fm_n.elidedText(tr, Qt.ElideRight, max(60, avail)),
                             x, y_row, f_next, fm_n)
            y_row += fm_n.height() + 2
        if self._next_text:
            nxt = fm_n.elidedText(self._next_text, Qt.ElideRight, max(60, avail))
            # 无卡片底的样式，下一句在浅色壁纸上要更实才读得清（v2.4.18: 176→204）
            self._draw_plain(p, nxt, x, y_row, f_next, fm_n, 2.6, 204)
        p.restore()

    def _paint_glass(self, p: QPainter):
        m = self._margin()
        pill = self._content_rect()     # 悬停时底部让出一条给控制条
        # 不再铺氛围光晕（2026-12-02）：玻璃条几乎占满窗口，光晕只会沿卡片边缘
        # 留一圈封面主色的红边，看着像描边没描干净。要光晕请用黑胶样式。
        path = QPainterPath()
        path.addRoundedRect(pill, PILL_RADIUS, PILL_RADIUS)

        top = QColor(self.bg_color)
        top.setAlpha(198)
        bottom = QColor(self.bg_color)
        bottom.setAlpha(226)
        bg_grad = QLinearGradient(pill.topLeft(), pill.bottomLeft())
        bg_grad.setColorAt(0, top)
        bg_grad.setColorAt(1, bottom)
        p.fillPath(path, QBrush(bg_grad))
        self._stroke(p, path, QPen(tints.with_alpha(self.accent1, 55), 1))

        if not self.song:
            p.setOpacity(1.0)
            self._paint_waiting(p, pill)
            return

        pad_l, pad_r = self._px(PAD_L), self._px(PAD_R)
        cov = self._px(COVER)
        f_med, f_cur, f_next = (self._font_med(self._px(12)), self._font_cur(self._px(23)),
                                self._font_reg(self._px(13)))
        fm_t, fm_c, fm_n = QFontMetrics(f_med), QFontMetrics(f_cur), QFontMetrics(f_next)

        x = m + pad_l
        if self.show_cover:
            self._paint_cover(p, x, pill.y() + (pill.height() - cov) / 2 - 4, cov, 13)
            x += cov + self._px(GAP)

        avail = pill.right() - pad_r - x

        # 标题行 + 均衡器（基线按字体度量推导，随字号缩放）
        y_title = pill.y() + 12 + fm_t.ascent()
        y_cur = y_title + fm_t.descent() + 8 + fm_c.ascent()
        tr = self._tr_text()
        y_row = y_cur + fm_c.descent() + 4 + fm_n.ascent()
        y_tr = y_row if tr else 0.0
        if tr:
            y_row += fm_n.height() + 2
        y_next = y_row

        title = fm_t.elidedText(self._title_text(), Qt.ElideRight, max(60, avail - 40))
        p.setFont(f_med)
        # 标题行不随切行动画闪：旧版 alpha 绑了 _line_t，每切一次行标题就跟着闪一下
        p.setPen(tints.white(150))
        p.drawText(QPointF(x, y_title), title)
        self._paint_equalizer(p, x + fm_t.horizontalAdvance(title) + 10,
                              y_title - 9, self.status == "PLAYING")

        p.save()
        self._apply_line_anim(p)
        raw_cur = self._current_text or self._idle_current_text()
        f_cur2, fm_c2 = self._fit_font(self._font_cur, self._px(23), raw_cur, avail)
        cur = fm_c2.elidedText(raw_cur, Qt.ElideRight, max(60, avail))
        # 只有当前行真的有歌词才走卡拉OK —— 前奏期 cur_idx 已指向第 0 行而
        # _current_text 还是空，旧版会把进度填色画到占位/歌名回退文本上
        if self.cur_idx >= 0 and self.lines and self._current_text:
            self._draw_karaoke(p, cur, x, y_cur, f_cur2, fm_c2,
                               self.cur_idx, halo_w=HALO_CARD, dim_alpha=DIM_CARD, rise=4.0)
        else:
            self._draw_plain(p, cur, x, y_cur, f_cur2, fm_c2, HALO_CARD, 232)
        if tr:
            txt = fm_n.elidedText(tr, Qt.ElideRight, max(60, avail))
            self._draw_trans(p, txt, x, y_tr, f_next, fm_n)
        if self._next_text:
            nxt = fm_n.elidedText(self._next_text, Qt.ElideRight, max(60, avail))
            self._draw_plain(p, nxt, x, y_next, f_next, fm_n, 2.0, 138)
        p.restore()

        # 底部进度条 + 时间（统一走 _draw_progress，与 iOS / Spotify 同一套观感）
        if self.duration > 0:
            frac = max(0.0, min(1.0, self._current_pos() / self.duration))
            bar_y = pill.bottom() - 11
            bar_w = self._paint_time(p, pill.right() - pad_r, bar_y, frac)
            self._draw_progress(p, x, bar_y, max(40.0, bar_w - x), frac, 3.0, knob=True,
                                hovered=self._bar_hovered())

    def _draw_progress(self, p: QPainter, x: float, y: float, w: float,
                       frac: float, h: float = 3.0, knob: bool = False,
                       c1: QColor = None, c2: QColor = None, dark_track: bool = False,
                       hovered: bool = False):
        """细进度条（可选圆点滑块），配色默认取封面主色渐变

        dark_track：无卡片底的样式（黑胶）用。单用白色轨道会在浅色壁纸上消失，
        单用黑色轨道会在深色壁纸上消失，所以这里先铺一圈略大的深色「垫底」再叠
        浅色轨道——两种壁纸上都看得见。

        hovered：指针在悬浮条上时轨道加粗、滑珠变大 —— 和播放器刻度带一样，
        看得出「这一条是可以被针对的」，而不是一根静态细线。
        """
        # 整个函数用 save/restore 包住：滑块最后会 setBrush(纯白)，若不还原，
        # 后续任何 drawPath() 描边都会被这把白刷子填满（控制条整条变白块的根因）。
        p.save()
        hh = h * 1.45 if hovered else h
        track = QRectF(x, y - (hh - h) / 2.0, w, hh)
        h = hh
        p.setPen(Qt.NoPen)
        if dark_track:
            p.setBrush(tints.black(96))
            p.drawRoundedRect(track.adjusted(-1.5, -1.5, 1.5, 1.5),
                              h / 2 + 1.5, h / 2 + 1.5)
            p.setBrush(tints.white(92))
        else:
            p.setBrush(tints.white(34 if hovered else 30))
        p.drawRoundedRect(track, h / 2, h / 2)
        # 轨道内上缘一道暗线：细轨道平涂会像贴纸，压一条内阴影才像凹槽
        p.setBrush(tints.black(26))
        p.drawRoundedRect(track.adjusted(0.6, 0.4, -0.6, -h * 0.55), h / 2, h / 2)
        if frac > 0.003:
            grad = QLinearGradient(track.topLeft(), track.topRight())
            grad.setColorAt(0, c1 or self.accent1)
            grad.setColorAt(1, c2 or self.accent2)
            p.setBrush(QBrush(grad))
            p.drawRoundedRect(QRectF(track.left(), track.y(),
                                     max(h, track.width() * frac), h), h / 2, h / 2)
            # 已播部分的上缘提亮：让亮色段读成「正在发光」而不是平色块
            p.setBrush(tints.white(52))
            p.drawRoundedRect(QRectF(track.left() + 0.8, track.y() + 0.4,
                                     max(h - 1.6, track.width() * frac - 1.6),
                                     max(0.6, h * 0.34)), h / 2, h / 2)
        if knob:
            # iOS 风小白珠：主题色柔光晕 + （无卡片样式）深色垫边 + 白珠发丝描边
            # ky 取轨道中心而不是 y+h/2：悬停加粗时轨道是上下对称长的，
            # 用 y+h/2 会让珠子比轨道中心低半档。
            kx, ky = x + w * frac, track.center().y()
            kr = h * (1.62 if hovered else 1.5)
            glow = QColor(c1 or self.accent1)
            glow.setAlpha(60)
            p.setPen(Qt.NoPen)
            p.setBrush(glow)
            p.drawEllipse(QPointF(kx, ky), kr + 2.4, kr + 2.4)
            if dark_track:
                p.setBrush(tints.black(96))
                p.drawEllipse(QPointF(kx, ky), kr + 1.2, kr + 1.2)
            p.setBrush(tints.white())
            p.setPen(QPen(tints.black(64), 0.8))
            p.drawEllipse(QPointF(kx, ky), kr, kr)
            p.setPen(Qt.NoPen)
        p.restore()

    # ---------------- 专辑卡片 ----------------

    def _paint_ios(self, p: QPainter):
        m = self._margin()
        card = self._content_rect()     # 悬停时底部让出一条给控制条
        # 卡片型样式不铺氛围光晕：卡片几乎占满窗口，裁掉本体后只剩窗口边一圈色边
        path = QPainterPath()
        path.addRoundedRect(card, IOS_RADIUS, IOS_RADIUS)
        bg = QLinearGradient(card.topLeft(), card.bottomLeft())
        bg.setColorAt(0, tints.with_alpha(tints.GLASS_PANEL_ALT_TOP, 214))
        bg.setColorAt(1, tints.with_alpha(tints.GLASS_PANEL_ALT_BOTTOM, 232))
        p.fillPath(path, QBrush(bg))
        self._stroke(p, path, QPen(tints.white(30), 1))

        if not self.song:
            p.setFont(self._font_cur(self._px(18)))
            p.setPen(tints.white(150))
            p.drawText(card, Qt.AlignCenter, idle_texts()[2])
            return

        f_t, f_c, f_n = (self._font_med(self._px(12)), self._font_cur(self._px(26)),
                         self._font_reg(self._px(14)))
        fm_t, fm_c, fm_n = QFontMetrics(f_t), QFontMetrics(f_c), QFontMetrics(f_n)
        pad, cov, gap = self._px(18), self._px(IOS_COVER), self._px(IOS_GAP)
        tr = self._tr_text()
        block_h = fm_t.height() + 10 + fm_c.height()
        if tr:
            block_h += 4 + fm_n.height()
        if self._next_text:
            block_h += 4 + fm_n.height()
        content_h = max(1.0, card.height() - 12)     # 底部预留进度条区
        cover_y = card.y() + (content_h - cov) / 2.0

        x = m + pad
        if self.show_cover:
            self._paint_cover(p, x, cover_y, cov, 12)
            x += cov + gap
        avail = card.right() - pad - x - self._px(4)

        text_top = card.y() + (content_h - block_h) / 2.0
        y_t = text_top + fm_t.ascent()
        y_c = y_t + fm_t.descent() + 10 + fm_c.ascent()
        y_row = y_c + fm_c.descent() + 6 + fm_n.ascent()
        y_tr = y_row if tr else 0.0
        if tr:
            y_row += fm_n.height() + 2
        y_n = y_row

        # 顶部小标题（iOS 式大写灰色小字）
        title = fm_t.elidedText(self._title_text(), Qt.ElideRight, max(60, avail))
        p.setFont(f_t)
        p.setPen(tints.with_alpha(tints.GLASS_INK, 130))
        p.drawText(QPointF(x, y_t), title)

        p.save()
        self._apply_line_anim(p)
        raw_cur = self._current_text or self._title_text()
        f_c2, fm_c2 = self._fit_font(self._font_cur, self._px(26), raw_cur, avail)
        cur = fm_c2.elidedText(raw_cur, Qt.ElideRight, max(60, avail))
        if self.cur_idx >= 0 and self.lines and self._current_text:
            self._draw_karaoke(p, cur, x, y_c, f_c2, fm_c2, self.cur_idx,
                               halo_w=0, dim_alpha=DIM_CARD, rise=4.0, halo_on=False)
        else:
            self._draw_plain(p, cur, x, y_c, f_c2, fm_c2, 0, 245, halo_on=False)
        if tr:
            self._draw_trans(p, fm_n.elidedText(tr, Qt.ElideRight, max(60, avail)),
                             x, y_tr, f_n, fm_n)
        if self._next_text:
            nxt = fm_n.elidedText(self._next_text, Qt.ElideRight, max(60, avail))
            p.setFont(f_n)
            p.setPen(tints.with_alpha(tints.GLASS_INK, 82))
            p.drawText(QPointF(x, y_n), nxt)
        p.restore()

        # 细进度条 + 圆点滑块 + 时间（iOS Now Playing 式）
        if self.duration > 0:
            frac = max(0.0, min(1.0, self._current_pos() / self.duration))
            y_bar = card.bottom() - 10
            bar_right = self._paint_time(p, card.right() - pad, y_bar - 2, frac)
            self._draw_progress(p, x, y_bar, max(40.0, bar_right - x), frac, 3.0, knob=True,
                                hovered=self._bar_hovered())

    # ---------------- 黑胶唱片 ----------------

    def _paint_vinyl(self, p: QPainter):
        m = self._margin()
        disc = self._px(VINYL_DISC)
        content = self._content_rect()  # 悬停时底部让出一条给控制条
        cx, cy = m + disc / 2, content.top() + content.height() / 2
        self._paint_glow(p, QRectF(cx - disc / 2, cy - disc / 2, disc, disc))
        self._draw_vinyl(p, cx, cy, disc / 2)

        if not self.song:
            f = self._font_cur(self._px(20))
            fm = QFontMetrics(f)
            self._draw_plain(p, idle_texts()[2], m + disc + self._px(VINYL_GAP),
                             cy + fm.ascent() / 2 - 2, f, fm, HALO_BARE, 224)
            return

        f_c, f_n = self._font_cur(self._px(24)), self._font_reg(self._px(14))
        fm_c, fm_n = QFontMetrics(f_c), QFontMetrics(f_n)
        x = m + disc + self._px(VINYL_GAP)
        avail = self.width() - x - m
        raw_cur = self._current_text or ("♪ " + self._title_text())
        f_c, fm_c = self._fit_font(self._font_cur, self._px(24), raw_cur, avail)
        cur = fm_c.elidedText(raw_cur, Qt.ElideRight, max(60, avail))
        tr = self._tr_text()
        block_h = fm_c.height()
        if tr:
            block_h += 4 + fm_n.height()
        if self._next_text:
            block_h += 4 + fm_n.height()
        top = cy - block_h / 2

        p.save()
        self._apply_line_anim(p)
        if self.cur_idx >= 0 and self.lines and self._current_text:
            self._draw_karaoke(p, cur, x, top + fm_c.ascent(), f_c, fm_c,
                               self.cur_idx, halo_w=HALO_BARE, dim_alpha=DIM_BARE, rise=4.0)
        else:
            self._draw_plain(p, cur, x, top + fm_c.ascent(), f_c, fm_c, HALO_BARE, 238)
        y_row = top + fm_c.height() + 4 + fm_n.ascent()
        if tr:
            self._draw_trans(p, fm_n.elidedText(tr, Qt.ElideRight, max(60, avail)),
                             x, y_row, f_n, fm_n)
            y_row += fm_n.height() + 2
        if self._next_text:
            nxt = fm_n.elidedText(self._next_text, Qt.ElideRight, max(60, avail))
            # 无卡片底的样式，下一句在浅色壁纸上要更实才读得清（v2.4.18: 172→200）
            self._draw_plain(p, nxt, x, y_row, f_n, fm_n, 2.6, 200)
        p.restore()

        # 歌词块下方的细进度线 + 时间（无卡片底，用深色轨道 + 描边文字）
        if self.duration > 0:
            frac = max(0.0, min(1.0, self._current_pos() / self.duration))
            y_bar = top + block_h + 9
            bar_right = self._paint_time(p, min(x + self._px(440), self.width() - m),
                                         y_bar - 1, frac, halo=True)
            self._draw_progress(p, x, y_bar, max(60.0, bar_right - x), frac, 2.8,
                                knob=True, dark_track=True,
                                hovered=self._bar_hovered())

    def _draw_vinyl(self, p: QPainter, cx: float, cy: float, r: float):
        p.save()
        p.translate(cx, cy)
        # 盘体
        p.setPen(Qt.NoPen)
        p.setBrush(tints.GLASS_PANEL_DEEP)
        p.drawEllipse(QPointF(0, 0), r, r)
        # 唱纹（同心细环）
        p.setPen(QPen(tints.white(13), 1))
        p.setBrush(Qt.NoBrush)
        for i in range(1, 7):
            rr = r * (0.50 + 0.08 * i)
            p.drawEllipse(QPointF(0, 0), rr, rr)
        # 固定光泽带（不随盘转，模拟环境反光）
        p.save()
        clip = QPainterPath()
        clip.addEllipse(QPointF(0, 0), r - 1, r - 1)
        p.setClipPath(clip)
        sheen = QLinearGradient(-r, -r, r, r)
        sheen.setColorAt(0.0, tints.white(0))
        sheen.setColorAt(0.42, tints.white(0))
        sheen.setColorAt(0.5, tints.white(34))
        sheen.setColorAt(0.58, tints.white(0))
        sheen.setColorAt(1.0, tints.white(0))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(sheen))
        p.drawEllipse(QPointF(0, 0), r, r)
        p.restore()
        # 中心标签 = 专辑封面，随盘旋转
        p.save()
        p.rotate(self._vinyl_ang)
        lr = r * 0.36
        label = QPainterPath()
        label.addEllipse(QPointF(0, 0), lr, lr)
        p.setClipPath(label)
        if self.cover_pix and not self.cover_pix.isNull():
            want = int(lr * 4)
            if self._vinyl_pix is None or self._vinyl_pix_size != want:
                self._vinyl_pix = self.cover_pix.scaled(
                    want, want, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                self._vinyl_pix_size = want
            p.drawPixmap(QPointF(-lr, -lr), self._vinyl_pix)
        else:
            g = QLinearGradient(-lr, -lr, lr, lr)
            g.setColorAt(0, self.accent1)
            g.setColorAt(1, self.accent2)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(g))
            p.drawEllipse(QPointF(0, 0), lr, lr)
        p.setPen(Qt.NoPen)
        p.setBrush(tints.GLASS_PANEL_DEEP2)
        p.drawEllipse(QPointF(0, 0), r * 0.035, r * 0.035)   # 中孔
        p.restore()
        # 标签环 + 外缘高光
        p.setPen(QPen(tints.white(26), 1))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0, 0), r * 0.36, r * 0.36)
        p.setPen(QPen(tints.white(30), 1.2))
        p.drawEllipse(QPointF(0, 0), r - 0.8, r - 0.8)
        p.restore()

    # ---------------- 声波频谱卡片 ----------------

    def _paint_spotify(self, p: QPainter):
        m = self._margin()
        card = self._content_rect()     # 悬停时底部让出一条给控制条
        # 卡片型样式不铺氛围光晕（同 iOS / 玻璃：只会沿卡片边留一圈色边）
        path = QPainterPath()
        path.addRoundedRect(card, SP_RADIUS, SP_RADIUS)
        bg = QLinearGradient(card.topLeft(), card.bottomLeft())
        bg.setColorAt(0, tints.with_alpha(tints.GLASS_PANEL_FLAT_TOP, 234))
        bg.setColorAt(1, tints.with_alpha(tints.GLASS_PANEL_FLAT_BOTTOM, 240))
        p.fillPath(path, QBrush(bg))
        self._stroke(p, path, QPen(tints.white(22), 1))

        if not self.song:
            p.setFont(self._font_cur(self._px(18)))
            p.setPen(tints.white(150))
            p.drawText(card, Qt.AlignCenter, idle_texts()[2])
            return

        f_t, f_c, f_n = (self._font_med(self._px(11)), self._font_cur(self._px(22)),
                         self._font_reg(self._px(13)))
        fm_t, fm_c, fm_n = QFontMetrics(f_t), QFontMetrics(f_c), QFontMetrics(f_n)
        pad_l, pad_r = self._px(SP_PAD_L), self._px(SP_PAD_R)
        cov, gap = self._px(SP_COVER), self._px(SP_GAP)

        x = m + pad_l
        if self.show_cover:
            self._paint_cover(p, x, card.y() + (card.height() - cov) / 2 - 3, cov, 8)
            x += cov + gap
        avail = card.right() - pad_r - x

        y_t = card.y() + 12 + fm_t.ascent()
        y_c = y_t + fm_t.descent() + 6 + fm_c.ascent()
        tr = self._tr_text()
        y_row = y_c + fm_c.descent() + 4 + fm_n.ascent()
        y_tr = y_row if tr else 0.0
        if tr:
            y_row += fm_n.height() + 2
        y_n = y_row

        # 顶部：播放指示点 + 正在播放 + 标题（上下文行式样）
        # 指示点跟随配色主题（v2.0 起 14 套主题共用这条卡片，固定绿点会和
        # 玫瑰/琥珀这类暖色主题打架）；无封面取色的默认蓝紫下也协调。
        dot_y = y_t - fm_t.ascent() + fm_t.height() / 2
        p.setPen(Qt.NoPen)
        p.setBrush(self.accent1)
        p.drawEllipse(QPointF(x + 3.2, dot_y), 3.2, 3.2)
        p.setFont(f_t)
        p.setPen(tints.white(130))
        top_text = fm_t.elidedText("正在播放  ·  " + self._title_text(),
                                   Qt.ElideRight, max(60, avail - 16))
        p.drawText(QPointF(x + 13, y_t), top_text)

        p.save()
        self._apply_line_anim(p)
        raw_cur = self._current_text or self._title_text()
        f_c2, fm_c2 = self._fit_font(self._font_cur, self._px(22), raw_cur, avail)
        cur = fm_c2.elidedText(raw_cur, Qt.ElideRight, max(60, avail))
        if self.cur_idx >= 0 and self.lines and self._current_text:
            self._draw_karaoke(p, cur, x, y_c, f_c2, fm_c2, self.cur_idx,
                               halo_w=0, dim_alpha=DIM_CARD, rise=4.0, halo_on=False)
        else:
            self._draw_plain(p, cur, x, y_c, f_c2, fm_c2, 0, 245, halo_on=False)
        if tr:
            self._draw_trans(p, fm_n.elidedText(tr, Qt.ElideRight, max(60, avail)),
                             x, y_tr, f_n, fm_n)
        if self._next_text:
            nxt = fm_n.elidedText(self._next_text, Qt.ElideRight, max(60, avail))
            p.setFont(f_n)
            p.setPen(tints.white(76))
            p.drawText(QPointF(x, y_n), nxt)
        p.restore()

        # 底部细进度条 + 时间（封面主色；绿色小点已并入顶部）
        if self.duration > 0:
            frac = max(0.0, min(1.0, self._current_pos() / self.duration))
            y_bar = card.bottom() - 16
            bar_right = self._paint_time(p, card.right() - pad_r, y_bar - 2, frac)
            self._draw_progress(p, x, y_bar, max(40.0, bar_right - x), frac, 3.0, knob=True,
                                hovered=self._bar_hovered())

    def _draw_karaoke(self, p: QPainter, text: str, x: float, y: float, font: QFont,
                      fm: QFontMetrics, idx: int, halo_w: float,
                      dim_alpha: int = 100, rise: float = 5.0, halo_on: bool = True):
        """逐字卡拉OK：字符按各自时间轴上浮 + 由暗变亮（封面主色渐变）"""
        if not text:
            return
        pos = self._lyric_pos()
        # 长空档淡化：只淡当前这句，下一句（_draw_plain 画的）保持全亮，
        # 画面读起来就是「这句唱完了、后面还没词」，而不是「卡在这句上」。
        _gap_a = self._gap_dim()
        if _gap_a < 0.999:
            p.save()
            p.setOpacity(p.opacity() * _gap_a)
        spans = self._char_spans(idx, text)
        line_w = max(1.0, fm.horizontalAdvance(text))
        halo = self._halo_pens(halo_w)
        rise = self._px(rise)
        if self._halo_cache_enabled() or self._reduce_motion():
            rise = 0.0          # 轮廓缓存需静态几何；减少动画同理不浮动
        style = self.anim_style
        f = _smoothstep(self._line_t)                 # 整行入场进度（切行时 0 → 1）
        cxp = x + line_w / 2.0                        # 整行中线
        fan_r = max(line_w * FAN_R_FACTOR, FAN_R_MIN)
        wave_amp = self._px(WAVE_AMP)
        paths = []          # 本行各字的绝对坐标字形 path（halo 合并 + fill 共用）
        fills = []          # (path, brush)——逐字渐变波前，不能合并 fill
        for k, ch in enumerate(text):
            if ch in (" ", "　"):
                continue
            sp = spans[k] if k < len(spans) else None
            if sp is None:
                prog = 1.0
            else:
                t0, t1 = sp
                prog = 1.0 if t1 <= t0 else min(1.0, max(0.0, (pos - t0) / (t1 - t0)))
            e = 1.0 - (1.0 - prog) ** 3
            cx = x + fm.horizontalAdvance(text[:k])
            g = self._accent_at((cx + fm.horizontalAdvance(ch) / 2 - x) / line_w)

            # ---- 逐字变换：不同动画样式给不同位移/旋转/缩放 ----
            dxc = dyc = deg = 0.0
            scal = 1.0
            filled_e = e
            if style == "rise" or style not in ("pop", "wave", "fan", "typer"):
                dyc = rise * (1.0 - e)                 # 未唱到的字略低，唱到即上浮归位
            elif style == "pop":
                sv = 1.0 + 0.46 * (1.0 - e)
                scal = min(1.9, sv)
                dyc = -self._px(5.0) * (1.0 - e)       # 从上方落下 + 弹性放大
            elif style == "wave":
                dyc = -wave_amp * math.sin(k * 0.60 - pos * 2.8)
            elif style == "fan":
                d = (cx + fm.horizontalAdvance(ch) / 2.0) - cxp
                phi = d / fan_r                        # 目标弧角（整扇展开时）
                tx = cxp + fan_r * math.sin(phi)
                ty = y + fan_r * (1.0 - math.cos(phi))
                dxc = f * (tx - cx - fm.horizontalAdvance(ch) / 2.0)
                dyc = f * (ty - y)
                deg = math.degrees(f * phi)
            elif style == "typer":
                filled_e = 1.0 if prog > 0 else 0.0     # 硬切入字，不渐变

            # 正在唱的这一个字：沿字宽铺一条横向渐变，把"唱过/未唱"的边界铺软。
            # 原来整字一个平色，视线扫过去是"一格一格跳"；改成渐变后相邻字的渐变
            # 互相搭接，整行读起来是一道连续推进的波前（typer 走硬切，保持打字机感）。
            # 方向不能搞反：波前从字左往字右推进，所以**左端是已唱（t 大）、右端是未唱（t 小）**。
            if KARAOKE_SOFT_EDGE and 0.0 < filled_e < 1.0:
                cw = fm.horizontalAdvance(ch)
                gr = QLinearGradient(cx, 0.0, cx + cw, 0.0)
                gr.setColorAt(0.0, karaoke_color(g, filled_e + 0.5, dim_alpha))
                gr.setColorAt(1.0, karaoke_color(g, filled_e - 0.5, dim_alpha))
                fill = QBrush(gr)
            else:
                fill = QBrush(karaoke_color(g, filled_e, dim_alpha))

            # 字形 path 从缓存取（归一化基线原点），按本字的动画变换映射到绝对
            # 坐标——不再每帧每字 addText 重建轮廓（py-spy 实测 paint 大头）。
            ch_path = glyph_path(font, ch)
            ch_w = fm.horizontalAdvance(ch)
            tr = char_transform(cx, y, ch_w, dxc, dyc, deg, scal)
            ch_abs = tr.map(ch_path)
            paths.append(ch_abs)
            fills.append((ch_abs, fill))
        # halo 合并成**一个**行级 path：旧实现每字各描 2 趟（py-spy 实测
        # strokePath 占 paint 37%），合并后整行只描 2 趟，且字身统一盖在
        # halo 之上，邻字描边不再切进已唱字的字身。
        if halo_on and halo:
            layer = self._halo_layer_cached(p, paths, halo, halo_w, text, font, dim_alpha)
            if layer is not None:
                pm, bx, by = layer
                p.drawPixmap(bx, by, pm)
            else:
                halo_line = QPainterPath()
                for tp in paths:
                    halo_line.addPath(tp)
                for pen in halo:
                    p.strokePath(halo_line, pen)
        for ch_abs, fill in fills:
            p.fillPath(ch_abs, fill)
        if _gap_a < 0.999:
            p.restore()

    def _draw_plain(self, p: QPainter, text: str, x: float, y: float, font: QFont,
                    fm: QFontMetrics, halo_w: float, alpha: int, halo_on: bool = True):
        if not text:
            return
        # 整行 path 走缓存（行文本在播放中稳定；归一化 + translate，见 glyph_path）
        path = text_path(font, text)
        if halo_on:
            for pen in self._halo_pens(halo_w):
                p.strokePath(path.translated(x, y), pen)
        p.fillPath(path.translated(x, y), tints.white(alpha))

    def _draw_trans(self, p: QPainter, text: str, x: float, y: float,
                    font: QFont, fm: QFontMetrics):
        """翻译 / 音译行：比原文小一号；封面色向白色提亮后再用，避免像超链接"""
        if not text:
            return
        c = self.accent2
        # 向白提亮 72%（v2.4.16 起，原为 48%）：保留一丝封面色的温度，但整体读起来是
        # 柔和的中性浅灰，不会像超链接。提亮比例跟着描边一起调——描边变淡之后，
        # 翻译行必须自身更"实"才不会跟着糊掉。
        k = 0.72
        r = int(c.red() * (1 - k) + 255 * k)
        g = int(c.green() * (1 - k) + 255 * k)
        b = int(c.blue() * (1 - k) + 255 * k)
        path = text_path(font, text)
        tpath = path.translated(x, y)
        for pen in self._halo_pens(self._px(2.4)):
            p.strokePath(tpath, pen)
        p.fillPath(tpath, tints.ink(r, g, b, 196))

    def _paint_time(self, p: QPainter, right: float, bar_y: float, frac: float,
                    halo: bool = False) -> float:
        """在进度条右端画「当前 / 总长」，返回进度条可用的最右 x

        halo：无卡片底的样式用，加黑色描边保证浅色桌面上也能读
        """
        tstr = self._time_text()
        if not tstr:
            return right
        f = self._font_reg(self._px(11))
        fm = QFontMetrics(f)
        tw = fm.horizontalAdvance(tstr)
        pos = QPointF(right - tw, bar_y + fm.ascent() - 3)
        path = text_path(f, tstr)
        tpath = path.translated(pos)
        if halo:
            for pen in self._halo_pens(self._px(2.2)):
                p.strokePath(tpath, pen)
            p.fillPath(tpath, tints.white(212))
        else:
            p.fillPath(path, tints.white(142))
        return right - tw - 10

    def _paint_equalizer(self, p: QPainter, x: float, y: float, playing: bool):
        p.save()
        p.setPen(Qt.NoPen)
        now = time.monotonic()
        for i in range(3):
            if playing:
                h = 4.5 + ((3.5 * abs(1.7 + i * 0.9 + now * (3.1 + i * 0.7))) % 3.5)
            else:
                h = (2.5, 4.0, 2.0)[i]
            alpha = 205 if playing else 110
            p.setBrush(QColor(self.accent2.red(), self.accent2.green(),
                              self.accent2.blue(), alpha))
            p.drawRoundedRect(QRectF(x + i * 6, y + 9 - h, 3.5, h), 1.5, 1.5)
        p.restore()

    def _paint_cover(self, p: QPainter, x: float, y: float, size: float = COVER, radius: float = 13):
        path = QPainterPath()
        path.addRoundedRect(QRectF(x, y, size, size), radius, radius)
        p.save()
        p.setClipPath(path)
        if self.cover_pix and not self.cover_pix.isNull():
            want = int(size * 2)
            if self._cover_scaled is None or self._cover_scaled_size != want:
                # 缩放结果缓存，避免每帧 SmoothTransformation
                self._cover_scaled = self.cover_pix.scaled(
                    want, want, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                self._cover_scaled_size = want
            scaled = self._cover_scaled
            # 从放大图里取「居中」的正方形区域再画到 size×size。旧代码直接把
            # 2 倍大图从左上角贴上去、被圆角裁掉后只剩左上 1/4，看着就是
            # 「封面裁切不对 / 放大偏了」。
            src_x = max(0.0, (scaled.width() - want) / 2.0)
            src_y = max(0.0, (scaled.height() - want) / 2.0)
            p.drawPixmap(QRectF(x, y, size, size), scaled,
                         QRectF(src_x, src_y, want, want))
        else:
            grad = QLinearGradient(x, y, x + size, y + size)
            grad.setColorAt(0, tints.with_alpha(self.accent1, 90))
            grad.setColorAt(1, tints.with_alpha(self.accent2, 70))
            p.fillPath(path, QBrush(grad))
            p.setPen(QPen(tints.white(160)))
            f = QFont("Noto Sans SC")
            f.setPixelSize(int(size * 0.42))
            p.setFont(f)
            p.drawText(QRectF(x, y, size, size), Qt.AlignCenter, "♪")
        p.restore()
        self._stroke(p, path, QPen(tints.white(34), 1))

    def _paint_waiting(self, p: QPainter, pill: QRectF):
        p.setFont(self._font_cur(self._px(22)))
        p.setPen(tints.white(170))
        _wt, _ws = idle_texts()[:2]
        p.drawText(pill.adjusted(0, 10, 0, -26), Qt.AlignCenter, _wt)
        p.setFont(self._font_reg(self._px(13)))
        p.setPen(tints.white(95))
        p.drawText(pill.adjusted(0, 34, 0, -6), Qt.AlignCenter, _ws)

    # ---------------- 交互 ----------------

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            idx = self._ctrl_button_at(e.position())
            if idx >= 0:
                # 点击立刻生效（媒体键不该等），但键面留 120ms 的按压态：
                # 否则六个键「按下去什么都不动」，读起来像贴纸而不是按钮。
                self._flash_cell = idx
                QTimer.singleShot(120, self._clear_flash_cell)
                self.update()
            if idx == 0:
                self.media_command("prev")
                return
            if idx == 1:
                self.media_command("toggle")
                return
            if idx == 2:
                self.media_command("next")
                return
            if idx == 3:
                self.open_saver()
                return
            if idx == 4:
                self._toggle_lock()
                return
            if idx == 5:
                self._open_panel()
                return
            if not self.locked:
                self._drag_offset = (e.globalPosition().toPoint()
                                     - self.frameGeometry().topLeft())
        elif e.button() == Qt.RightButton:
            self._show_menu(e.globalPosition().toPoint())

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.media_command("toggle")

    def mouseMoveEvent(self, e):
        idx = self._ctrl_button_at(e.position())
        if idx != self._hover_cell:
            self._hover_cell = idx
            self.setCursor(Qt.PointingHandCursor if idx >= 0 else Qt.ArrowCursor)
            self.update()
        if self._drag_offset is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag_offset)
            self._clamp_into_screen()    # 拖不到屏幕外面去（松手也不会留一半在外）

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._drag_offset is not None:
            self._drag_offset = None
            if self._current_position_key() == POS_FREE:
                self.pos_preset = POS_FREE       # 手动拖过就不再套预设
            self._clamp_into_screen()
            self._save_position()

    def _clear_flash_cell(self):
        if self._flash_cell != -1:
            self._flash_cell = -1
            self.update()

    def _toggle_action(self, menu, text, checked, slot):
        a = menu.addAction(text)
        a.setCheckable(True)
        a.setChecked(checked)
        a.triggered.connect(lambda: slot(a.isChecked()))
        return a

    def _build_context_menu(self) -> QMenu:
        """构建右键菜单（与托盘菜单共用一套皮肤）。

        单独拆成一个方法是为了**可测**：`_show_menu` 里的 `exec()` 会阻塞，
        测试没法驱动，拆开后测试可以直接拿到菜单对象、断言它确实套了 `menu_qss`
        ——右键菜单曾经漏掉这一步，于是弹出的是系统原生白底菜单。
        """
        menu = QMenu(self)
        # 菜单项配图标（选中态自动换深色，见 make_menu_icon）：纯文字的菜单一眼扫不出
        # 类别，加了图标列之后"播放控制 / 刷新 / 退出"能瞬间分辨。
        act_panel = menu.addAction(make_menu_icon("gear"), _tr("设置面板…"))
        act_panel.triggered.connect(self._open_settings)
        menu.addSeparator()
        a_prev = menu.addAction(make_menu_icon("prev"), _tr("上一首"))
        a_prev.triggered.connect(lambda: self.media_command("prev"))
        _playing = self.status == "PLAYING"
        a_toggle = menu.addAction(make_menu_icon("pause" if _playing else "play"),
                                  "暂停" if _playing else "播放")
        a_toggle.triggered.connect(lambda: self.media_command("toggle"))
        a_next = menu.addAction(make_menu_icon("next"), _tr("下一首"))
        a_next.triggered.connect(lambda: self.media_command("next"))
        a_refetch = menu.addAction(make_menu_icon("refresh"), _tr("重新获取歌词"))
        a_refetch.triggered.connect(self._refresh_lyrics)
        a_calib = menu.addAction(make_menu_icon("refresh"), _tr("按播放器界面校准进度"))
        a_calib.triggered.connect(lambda *_: self._calibrate_from_qq())
        # 换源要排在校准项之后：菜单顺序有回归测试钉着（校准必须紧跟重新获取）
        a_cycle = menu.addAction(
            _tr("换一个歌词源（当前：%s）")
            % _lyrics_choice.label(_lyrics_choice.get(self.song or {},
                                                      self.duration)))
        a_cycle.triggered.connect(self.cycle_lyric_source)
        # 同上：只在真错配时露出「只认这一版」
        if getattr(self, "singer_mismatch", False):
            a_refetch_strict = menu.addAction(
                make_menu_icon("refresh"), _tr("重新获取（只认当前歌手）"))
            a_refetch_strict.triggered.connect(
                lambda: self._refresh_lyrics(strict_artist=True))
        menu.addSeparator()

        m_style = menu.addMenu(_tr("样式"))
        for key, name in STYLE_NAMES.items():
            a = m_style.addAction(_tr(name))
            a.setCheckable(True)
            a.setChecked(self.style_mode == key)
            a.triggered.connect(lambda _=False, k=key: self.set_style_mode(k))

        m_dm = menu.addMenu(_tr("显示模式"))
        for name, key in ((_tr("常驻桌面"), "desktop"), (_tr("置顶悬浮"), "topmost")):
            a = m_dm.addAction(name)
            a.setCheckable(True)
            a.setChecked(self.display_mode == key)
            a.triggered.connect(lambda _=False, k=key: self.set_display_mode(k))

        m_off = menu.addMenu(_tr("歌词偏移（当前 %+.1fs）") % self.offset)
        a_early = m_off.addAction(_tr("提前 0.5 秒"))
        a_early.triggered.connect(lambda: self.set_offset(self.offset + 0.5))
        a_late = m_off.addAction(_tr("延后 0.5 秒"))
        a_late.triggered.connect(lambda: self.set_offset(self.offset - 0.5))
        a_zero = m_off.addAction(_tr("偏移归零"))
        a_zero.triggered.connect(lambda: self.set_offset(0.0))
        m_off.addSeparator()
        # 单曲偏移：把当前偏移记到这首歌，以后播它自动套回来（不影响别的歌）。
        a_keep = m_off.addAction(
            _tr("把当前偏移记到本曲") if abs(self.song_offset) < 0.05
            else _tr("更新本曲偏移（当前 %+.1fs）") % self.song_offset)
        a_keep.triggered.connect(self.remember_song_offset)
        a_forget = m_off.addAction(_tr("清除本曲偏移"))
        a_forget.setEnabled(abs(self.song_offset) >= 0.05)
        a_forget.triggered.connect(self.clear_song_offset)
        m_float = menu.addMenu(_tr("悬浮窗"))
        self._toggle_action(m_float, _tr("显示专辑封面"), self.show_cover, self.set_show_cover)
        self._toggle_action(m_float, _tr("显示翻译 / 音译"), self.show_trans, self.set_show_trans)
        self._toggle_action(m_float, _tr("显示罗马音（日韩歌）"), self.show_roma, self.set_show_roma)
        m_float.addSeparator()
        self._toggle_action(m_float, _tr("歌词繁体→简体"), self.lyric_t2s,
                            lambda on: self.set_lyric_conv("t2s", on))
        self._toggle_action(m_float, _tr("歌词简体→繁体"), self.lyric_s2t,
                            lambda on: self.set_lyric_conv("s2t", on))
        m_float.addSeparator()
        self._toggle_action(m_float, _tr("显示进度时间"), self.show_time, self.set_show_time)
        self._toggle_action(m_float, _tr("氛围光晕"), self.glow, self.set_glow)
        self._toggle_action(m_float, _tr("暂停自动淡出"), self.pause_fade, self.set_pause_fade)
        self._toggle_action(m_float, _tr("鼠标点击穿透"), self.click_through, self.set_click_through)
        self._toggle_action(m_float, _tr("锁定位置（禁止拖动）"), self.locked, self.set_locked)
        m_float.addSeparator()
        act_clear = m_float.addAction(_tr("清空歌词缓存"))
        act_clear.triggered.connect(self._clear_cache)

        # 摆放位置（借鉴 FluentFlyout 的浮层位置定制）
        self._build_pos_menu(menu)
        menu.addSeparator()
        act_quit = menu.addAction(make_menu_icon("quit"), _tr("退出"))
        act_quit.triggered.connect(self._quit)
        # 右键菜单每次弹出重建，但**必须套皮肤**：不套就是系统原生白底菜单，
        # 和整套深色 UI 直接打架。子菜单（样式/显示模式/摆放位置…）会继承这份样式表。
        menu.setStyleSheet(menu_qss(self.accent1, self._current_theme()))
        return menu

    def _show_menu(self, global_pos):
        self._build_context_menu().exec(global_pos)

    def _clear_cache(self):
        for name in os.listdir(CACHE_DIR):
            if name.endswith(".json"):
                try:
                    os.remove(os.path.join(CACHE_DIR, name))
                except OSError:
                    pass

    # ---------------- QQ 音乐进度校准（只读 UIA，手动触发） ----------------

    def read_qq_queue(self) -> dict:
        """读取 QQ 音乐「播放队列」的可见行（调用方应在后台线程里用）。"""
        return _QQMusicProbe().read_queue(8.0)

    def play_qq_queue(self, track) -> dict:
        """点击队列行的播放按钮，让 QQ 音乐切到该曲（调用方放在后台线程）。"""
        track = track or {}
        return _QQMusicProbe().play_queue_item(track.get("title") or "",
                                               track.get("artist") or "")

    def _calibrate_from_qq(self):
        """菜单入口：后台只读一次 QQ 音乐进度，回到主线程再确认。

        为什么不在主线程直接读：UIA 跨进程调用最坏会阻塞数百毫秒，商店版还可能
        被沙箱拒绝。这里一律丢给独立线程，UI 立刻返回；失败什么都不改。
        """
        log("QQ 进度校准：菜单触发（status=%s, song=%r, busy=%s）"
            % (self.status, (self.song or {}).get("title"), self._probe_busy))
        # busy 兜底：探针线程若在极端情况下没回来，15 秒后允许重新发起，
        # 否则一次异常就会让菜单永久失效。
        if self._probe_busy and time.monotonic() - self._probe_started < 15.0:
            return
        self._probe_busy = False
        if not self.song or self.status not in ("PLAYING", "PAUSED"):
            self._notify(_tr("桌面歌词"),
                                  _tr("当前没有正在播放的歌曲，无法校准"),
                                  QSystemTrayIcon.Information, 2000)
            return
        # 当前显示的不是 QQ 音乐就不该拿 QQ 的进度来校准（2026-12-02 实测：
        # 网易云在放，QQ 音乐停在 0:48，点这一项会把歌词整体拽错 11 秒，
        # 还弹出一个和曲目完全无关的确认框）。
        src = ((self.song or {}).get("source") or "").lower()
        if "qqmusic" not in src:
            who = (self.song or {}).get("source") or _tr("其它播放器")
            log("QQ 进度校准跳过：当前源是 %r，不是 QQ 音乐" % src)
            self._notify(_tr("桌面歌词"),
                         _tr("当前播的是 %s，不需要按播放器校准") % who,
                         QSystemTrayIcon.Information, 2600)
            return
        self._probe_busy = True
        self._probe_started = time.monotonic()
        self._notify(_tr("桌面歌词"),
                              _tr("正在读取播放器进度…"),
                              QSystemTrayIcon.Information, 1500)
        expected = ((self.song or {}).get("title") or "",
                    (self.song or {}).get("artist") or "")

        def worker():
            try:
                res = _QQMusicProbe().read(
                    timeout=5.0,
                    duration_hint=float(self.duration or 0.0),
                    playing=(self.status == "PLAYING"))
            except Exception:
                log("QQ 进度校准失败:\n" + traceback.format_exc())
                res = {"ok": False, "reason": "exception"}
            res["expected"] = expected
            self.probe_done.emit(res)

        threading.Thread(target=worker, daemon=True, name="qq-calib").start()

    @staticmethod
    def qq_autocal_decision(res, song, duration, cur_pos, now_mono,
                            drift_limit=2.0):
        """自动校准该不该套用这次探针结果，返回 ``(apply, target, reason)``。

        判定完全沿用「从 QQ 音乐校准进度」那条手动链路的门槛：歌曲身份一致、
        总时长一致、补上采样延迟、最小偏差。自动校准只是省掉「点确认」这一步，
        绝不放宽任何一条 —— 误校比不校更糟（歌词会整体跳走一截）。
        """
        if not isinstance(res, dict) or not res.get("ok"):
            return False, 0.0, (res or {}).get("reason") or "not-ok"
        expected = res.get("expected") or ("", "")
        if expected != ((song or {}).get("title") or "",
                        (song or {}).get("artist") or ""):
            return False, 0.0, "song-changed"
        qq_dur = float(res.get("duration") or 0.0)
        if qq_dur > 0 and duration > 0 and abs(qq_dur - duration) > 8.0:
            return False, 0.0, "duration-mismatch"
        at = float(res.get("at") or now_mono)
        target = float(res.get("pos") or 0.0) + max(0.0, now_mono - at)
        if abs(target - cur_pos) < drift_limit:
            return False, target, "aligned"
        return True, target, "drift"

    def _maybe_auto_calibrate(self):
        """QQ 音乐：定期用「播放器自己界面上的进度」把锚点拉回来。

        为什么必须这么做：QQ 音乐的 SMTC 会双向撒谎 —— 报 PAUSED 其实在放
        （2026-11-12 实测位置冻在 104.7s）、报 PLAYING 其实已停、位置偶尔整体
        偏几秒。它自己界面上的时间是与这些声明**无关**的唯一真相，手动校准
        早就这么用了；这里把它变成常驻自愈，否则用户得反复点菜单。

        代价是每 30 秒一次 UIA 读取（探针自带独立 STA 线程 + 超时 + 令牌闸门，
        卡死只会超时，不会拖住采集线程或界面）。
        """
        if not getattr(self, "_qc_enabled", True):
            return
        if self.status != "PLAYING":
            return
        if "qqmusic" not in ((self.song or {}).get("source") or "").lower():
            return
        if self._probe_busy or self._qc_busy:
            return
        now = time.monotonic()
        if now - self._qc_last < 30.0:
            return
        self._qc_last = now
        # 复审优先（用户点名的「探针不管歌词配不配」）：先做纯本地检查，命中就
        # 走和 _apply_tick 相同的后台重取。这里**不额外增加** UIA 读取次数。
        self._maybe_audit_lyric_fit(float(self.duration or 0.0), source="巡回复审")
        self._qc_busy = True
        expected = ((self.song or {}).get("title") or "",
                    (self.song or {}).get("artist") or "")
        dur = float(self.duration or 0.0)

        def worker():
            try:
                res = _QQMusicProbe().read(
                    timeout=4.0, duration_hint=dur, playing=True)
            except Exception:
                log("QQ 自动校准探针失败:\n" + traceback.format_exc())
                res = {"ok": False, "reason": "exception"}
            res["expected"] = expected
            self.autocal_done.emit(res)

        threading.Thread(target=worker, daemon=True,
                         name="qq-autocal").start()

    def _on_autocal_done(self, res):
        """主线程：套用自动校准结果（绝不弹窗）。"""
        self._qc_busy = False
        cur = self._current_pos()
        apply, target, reason = self.qq_autocal_decision(
            res, self.song, float(self.duration or 0.0), cur, time.monotonic())
        now = time.monotonic()
        if apply:
            log("QQ 自动校准：界面 %.1fs vs 当前 %.1fs（差 %+.1fs）→ 硬对齐"
                % (target, cur, target - cur))
            self._qc_log_last = now
            self._apply_calibration(target, label="自动校准")
            return
        # 没纠正也要留下「它确实跑过、量到多少」的证据：否则偏差本来就小的时候
        # 日志一片安静，用户完全无法判断自动校准有没有在工作。节流 60 秒。
        if reason in ("busy", "timeout"):
            return                       # 探针忙/超时属于正常噪音，不记
        if now - self._qc_log_last < 60.0:
            return
        self._qc_log_last = now
        probe_pos = float((res or {}).get("pos") or 0.0)
        if reason == "aligned":
            log("QQ 自动校准检查：界面 %.1fs vs 当前 %.1fs（差 %+.1fs）→ 已对齐，不动"
                % (probe_pos, cur, probe_pos - cur))
        else:
            log("QQ 自动校准未采用：%s（界面约 %.1fs / 当前 %.1fs / 时长 %.1f vs %.1f）"
                % (reason, probe_pos, cur, float((res or {}).get("duration") or 0.0),
                   float(self.duration or 0.0)))

    def _on_probe_done(self, res):
        """主线程：展示候选值，用户确认后才改锚点。"""
        self._probe_busy = False
        if not isinstance(res, dict) or not res.get("ok"):
            reason = (res or {}).get("reason") if isinstance(res, dict) else ""
            msg = {
                "no-window": _tr("没有找到播放器窗口（可能已收进托盘）"),
                "timeout": _tr("读取播放器超时，请稍后再试"),
                "ambiguous": _tr("播放器进度暂时无法确定（暂停或页面在动）"),
                "few-times": _tr("播放器界面没有显示进度时间"),
                "no-duration": _tr("当前歌曲总时长未知，暂时无法用进度条校准"),
                "capture": _tr("播放器窗口最小化或无法截取，请展开窗口后重试"),
                "no-bar": _tr("没有找到播放器进度条，请切换到播放页后重试"),
                "bar-unreadable": _tr("播放器进度条暂时无法识别，请重试"),
                "bar-stalled": _tr("播放器进度条没有移动，请确认正在播放"),
                "com-init": _tr("系统组件不可用，无法读取播放器进度"),
                "uia-create": _tr("系统组件不可用，无法读取播放器进度"),
                "busy": _tr("上一次读取尚未结束，请稍后再试"),
            }.get(reason, _tr("读取失败，请稍后再试"))
            log("QQ 进度校准未完成：reason=%s" % reason)
            self._notify(_tr("桌面歌词"), msg,
                                  QSystemTrayIcon.Information, 2600)
            return
        # 采样期间切了歌：这次结果对应的是上一首，直接作废，绝不能套到新歌上
        expected = res.get("expected") or ("", "")
        if expected != ((self.song or {}).get("title") or "",
                        (self.song or {}).get("artist") or ""):
            log("QQ 进度校准作废：采样期间歌曲已切换")
            self._notify(_tr("桌面歌词"),
                                  _tr("读取期间歌曲已切换，请重新校准"),
                                  QSystemTrayIcon.Information, 2400)
            return
        qq_pos = float(res.get("pos") or 0.0)
        qq_dur = float(res.get("duration") or 0.0)
        if qq_dur > 0 and self.duration > 0 and abs(qq_dur - self.duration) > 8.0:
            # 总时长对不上，说明读到的可能是另一个窗口/另一首歌：宁可放弃
            log("QQ 进度校准作废：总时长不符（QQ %.1fs vs SMTC %.1fs）"
                % (qq_dur, self.duration))
            self._notify(_tr("桌面歌词"),
                                  _tr("播放器的歌曲与当前歌词不一致，未校准"),
                                  QSystemTrayIcon.Information, 2600)
            return
        # 探针结果里的 at 是采样时的单调时钟：补上回到主线程这段延迟
        elapsed = max(0.0, time.monotonic() - float(res.get("at") or time.monotonic()))
        qq_pos += elapsed
        cur = self._current_pos()
        diff = qq_pos - cur
        if abs(diff) < 0.8:
            self._notify(_tr("桌面歌词"),
                                  _tr("进度已经对齐（差 %.1fs），无需校准") % diff,
                                  QSystemTrayIcon.Information, 2200)
            return
        if self._calib_dialog(qq_pos, qq_dur, cur, diff):
            self._apply_calibration(qq_pos)

    def _build_calib_dialog(self, qq_pos: float, qq_dur: float,
                            cur: float, diff: float) -> QMessageBox:
        """构造（但不弹出）校准确认框：可测、可截图，逻辑与样式分离。"""
        box = build_message_box(
            self, _tr("按播放器界面校准进度"),
            _tr("播放器进度：%s") % self._fmt_time(qq_pos),
            accent=self.accent1)
        # ⚠️ 全部说明必须一次性写进 informativeText：build_message_box 之后
        # 再 setInformativeText 会把前面传进去的内容整体覆盖掉（实测确认框
        # 因此只剩 QQ 进度，看不到当前歌词和偏差）。
        detail = _tr("当前歌词：%s（%s%0.1f 秒）") % (
            self._fmt_time(cur),
            _tr("偏慢") if diff > 0 else _tr("偏快"), abs(diff))
        detail += "\n" + (
            _tr("校准只调整歌词时间基准，不会操作 QQ 音乐。\n总时长：%s")
            % self._fmt_time(qq_dur) if qq_dur > 0 else
            _tr("校准只调整歌词时间基准，不会操作播放器。"))
        box.setInformativeText(detail)
        box.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
        box.button(QMessageBox.Ok).setText(_tr("校准"))
        box.button(QMessageBox.Cancel).setText(_tr("取消"))
        box.setDefaultButton(QMessageBox.Ok)
        return box

    def _calib_dialog(self, qq_pos: float, qq_dur: float,
                      cur: float, diff: float) -> bool:
        """确认框：把「QQ 音乐看到的值 / 当前歌词的值 / 偏差」摆清楚再让用户点。

        必须置顶并抢一次前台（2026-12-02 事故）：exec() 的模态框若被别的播放器
        窗口盖住，主窗口已经 setEnabled(False) 却又看不到按钮 —— 用户表现为
        「软件卡死，完全点不动」，只能强杀进程。
        """
        box = self._build_calib_dialog(qq_pos, qq_dur, cur, diff)
        box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        QTimer.singleShot(0, lambda: (box.raise_(), box.activateWindow()))
        return box.exec() == QMessageBox.Ok

    def _apply_calibration(self, pos: float, label: str = "手动校准"):
        """一次性硬对齐到 QQ 音乐的真实进度，并锁住旧 SMTC 快照。

        label 只影响日志（手动点菜单 / 自动校准走同一套对齐逻辑）。
        """
        self.anchor_pos = float(pos)
        self.anchor_ts = time.monotonic()
        # ⚠️ 不能把 _last_tick_pos 清成 None：那会让下一拍走 `da=True` 直接硬对齐，
        # 立刻把刚校准好的锚点拽回僵死的 SMTC 旧值。保留它，让旧快照判定去拦。
        self._frozen_report = False
        self._drift_n = 0
        # 记下校准瞬间 SMTC 的原始位置：只要它还停在这里，就说明是旧快照
        self._calib_smtc_pos = self._last_tick_pos
        self._calib_blocked_logged = False
        log("%s：歌词进度硬对齐到 QQ 音乐 %.1fs（旧快照 %.1fs 将被忽略）"
            % (label, pos,
               self._calib_smtc_pos if self._calib_smtc_pos is not None else -1.0))
        self._spans_cache.clear()
        self.update()

LyricOverlay._restore_position_done = False

# ======================================================================
# 设置面板（深色玻璃质感，跟随封面主色换肤）
# ======================================================================

from ui.widgets import (  # noqa: F401
    Segmented,
    Switch,
    ThemeSwatches,
    _FocusRingByKeyboard,
    _WheelToScroll,
    _qss_color,
)

from ui.saver import AmbientSaver, SaverPreview  # noqa: F401

def _make_settings_panel(ov, *args, **kwargs):
    from ui.panels.settings import SettingsPanel
    return SettingsPanel(ov, *args, **kwargs)

def __getattr__(name):
    if name == "SettingsPanel":
        from ui.panels.settings import SettingsPanel
        return SettingsPanel
    raise AttributeError("module %r has no attribute %r" % (__name__, name))

def _request_takeover(timeout: float = 8.0) -> bool:
    """写接管哨兵请求旧实例退出，并轮询等它真的关掉（升级替换时使用）

    旧实例在主循环里发现 restart.sig 就正常退出（含停机哨兵，守护进程不会复活它）。
    返回 True = 旧实例已让位，可以继续启动。
    """
    try:
        with open(RESTART_SIG, "w", encoding="utf-8") as f:
            f.write("ver=%s\npid=%d\nts=%d" % (APP_VERSION, os.getpid(), int(time.time())))
    except OSError:
        return False
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.25)
        h = _instance_alive()
        _close_handle(h)
        if not h:
            try:
                if os.path.exists(RESTART_SIG):
                    os.remove(RESTART_SIG)
            except OSError:
                pass
            return True
    return False

def _selftest() -> int:
    """打包后自检：验证运行时依赖（winsdk / Qt / 字体 / 5 种样式渲染）是否齐全。

    用法：Desktop-sing.exe --selftest
    结果同时写日志（%APPDATA%\\Desktop-sing\\desktop-lyrics.log），无控制台也能看。
    注意：这里不调用任何会写配置的 setter，也不会拉起守护进程，避免污染用户设置。
    """
    import asyncio
    os.environ[SUPERVISED_ENV] = "1"        # 抑制守护进程拉起
    # 结果单独落一份文件：无控制台打包下日志是唯一出口，但不能连日志都写不出来
    _st = [os.path.join(CFG_DIR, "selftest.txt")]

    def _mark(line):
        try:
            with open(_st[0], "a", encoding="utf-8") as f:
                f.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), line))
        except OSError:
            pass

    try:
        with open(_st[0], "w", encoding="utf-8") as f:
            f.write("selftest v%s %s\n" % (APP_VERSION, time.strftime("%Y-%m-%d %H:%M:%S")))
    except OSError:
        pass
    _mark("start")

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("桌面歌词")
    app.setApplicationVersion(APP_VERSION)
    _mark("qt ok")

    res = []
    try:
        async def _probe():
            # winsdk 返回的是 IAsyncOperation（不是 coroutine），必须在 async 函数里 await
            if not _load_smtc():
                raise RuntimeError("SMTC 绑定缺失（winsdk / winrt 未安装）")
            # 与采集线程同一铁律：WinRT await 一律 wait_for（2026-11-13 事故教训）。
            # 沙箱/坏驱动下不挂超时的话，--selftest 会永远卡死在这里。
            mgr = await asyncio.wait_for(_media_w.MediaManager.request_async(), 20.0)
            sessions = mgr.get_sessions() or []
            names = []
            cur_dur = 0.0
            cur_status = ""
            try:
                _cur = mgr.get_current_session()
                cur_aumid = (_cur.source_app_user_model_id or "") if _cur else ""
            except Exception:
                cur_aumid = ""
            for s in sessions:                  # 读属性触发 WinRT 类型解析，顺带验证裁剪
                try:
                    prop = await asyncio.wait_for(s.try_get_media_properties_async(), 10.0)
                    names.append(prop.title or "?")
                    # winrt 每次 get_current_session() 都可能返回新的包装对象，
                    # 不能用 `is` 比较实例；按 AUMID 认当前会话。
                    if cur_aumid and (s.source_app_user_model_id or "") == cur_aumid:
                        tl = s.get_timeline_properties()
                        cur_dur = _to_seconds(tl.end_time)
                        cur_status = _status_name(
                            s.get_playback_info().playback_status)
                except Exception:
                    names.append("<read fail>")
            return len(sessions), names, cur_dur, cur_status

        n, names, cur_dur, cur_status = asyncio.run(_probe())
        res.append("SMTC ok (sessions=%d%s)" % (n, (": " + ", ".join(names)) if names else ""))
    except Exception:
        cur_dur, cur_status = 0.0, ""
        res.append("SMTC FAIL: " + (traceback.format_exc().strip().splitlines()[-1]))
    _mark(res[-1])

    try:
        _load_fonts()
        res.append("fonts ok")
    except Exception:
        res.append("fonts FAIL: " + (traceback.format_exc().strip().splitlines()[-1]))

    try:
        # 冻结包必须真的能整形韩文：中文版 Windows 默认不把 Malgun Gothic
        # 暴露给 Qt，只有显式登记后这里才会出现 Malgun 字形 run。
        from PySide6.QtGui import QTextLayout
        _load_fonts()
        probe_text = "더는 망설이지 마 제발"
        probe_font = _font_with_fallback("DingTalk JinBuTi", 24)
        layout = QTextLayout(probe_text, probe_font)
        layout.beginLayout()
        line = layout.createLine()
        line.setLineWidth(2000)
        layout.endLayout()
        runs = [(r.rawFont().familyName(), len(r.glyphIndexes()))
                for r in line.glyphRuns()]
        if any(name == "Malgun Gothic" for name, _n in runs):
            res.append("font-fallback ok")
        elif "Malgun Gothic" in set(QFontDatabase.families()):
            res.append("font-fallback FAIL: Malgun 已登记但整形没命中")
        else:
            res.append("font-fallback skip (系统无韩文字体)")
    except Exception:
        res.append("font-fallback FAIL: "
                   + traceback.format_exc().strip().splitlines()[-1])

    try:
        ov = LyricOverlay(MediaWatcher())
        # 手动校准链路：确认菜单入口与状态字段都在
        assert hasattr(ov, "_calibrate_from_qq")
        assert ov._calib_smtc_pos is None
        # 真读一次 QQ 音乐窗口（只读，不点击/不激活）。没有窗口/暂停时读不到
        # 属于正常情况，记 skip 不算失败；只有抛异常才是真故障。
        probe = _QQMusicProbe().read(
            timeout=6.0, duration_hint=cur_dur,
            playing=(cur_status == "PLAYING"))
        if probe.get("ok"):
            res.append("qq-probe ok (pos=%.1f dur=%.1f)"
                       % (probe["pos"], probe["duration"]))
        else:
            res.append("qq-probe skip (%s)" % probe.get("reason"))
    except Exception:
        res.append("qq-probe FAIL: " + (traceback.format_exc().strip().splitlines()[-1]))

    try:
        ov = LyricOverlay(MediaWatcher())
        ov.song = {"title": "自检", "artist": "selftest", "source": "qq", "cover": None}
        ov.lines = [[0.0, "第一句"], [3.0, "自检歌词一行"], [9.0, "末句"]]
        ov.words = {1: [(3.0, 1.5, "自检歌词"), (4.5, 1.5, "一行")]}
        ov.status = "PLAYING"
        ov.cur_idx = 1
        ov._current_text = "自检歌词一行"
        ov._next_text = "末句"
        ov._line_t = 1.0
        ov.anchor_pos = 4.0
        ov.anchor_ts = time.monotonic()
        ov.resize(760, 200)
        for s in STYLE_NAMES:
            ov.style_mode = s                 # 直接赋值，不走 setter（不写配置）
            ov._relayout()
            img = QImage(ov.width(), ov.height(), QImage.Format_ARGB32)
            img.fill(tints.black(0))
            p = QPainter(img)
            getattr(ov, "_paint_" + s)(p)
            p.end()
        res.append("render ok (%d styles)" % len(STYLE_NAMES))
        ov.hotkeys.unregister()
    except Exception:
        res.append("render FAIL: " + (traceback.format_exc().strip().splitlines()[-1]))
    _mark(res[-1])

    try:
        ov = LyricOverlay(MediaWatcher())
        ov.song = {"title": "播放器自检", "artist": "selftest",
                   "source": "qq", "cover": None, "duration": 180.0}
        ov.lines = [[0.0, "第一句"], [4.0, "主窗口歌词舞台"],
                    [9.0, "报告与历史页"], [14.0, "沉浸模式"]]
        ov._trans_map = {1: "Player lyric stage", 2: "Report and history"}
        ov.status = "PLAYING"
        ov.anchor_pos = 6.0
        ov.anchor_ts = time.monotonic()
        ov.duration = 180.0
        player = lyrics_view.MainPlayerWindow(ov)
        player.setAttribute(Qt.WA_DontShowOnScreen, True)
        player.resize(1280, 820)
        player.show()
        app.processEvents()
        player._refresh_now(force=True)
        player.now.update_progress(6.0, 180.0, True)
        app.processEvents()
        assert player.isVisible()
        assert player.stack.count() == 4
        assert player.now.backdrop.isVisible()
        assert player.now.backdrop.geometry() == player.now.rect()
        assert player.now.canvas._content_rect is not None
        assert not player.grab().isNull()
        player.navigate("report")
        app.processEvents()
        assert player.stack.currentWidget() is player.report
        assert not player.grab().isNull()
        player.navigate("history")
        app.processEvents()
        assert player.stack.currentWidget() is player.history
        assert not player.grab().isNull()
        player.navigate("now")
        player.toggle_immersive()
        app.processEvents()
        assert player._immersive and not player.sidebar.isVisible()
        assert not player.grab().isNull()
        player.toggle_immersive()
        player._timer.stop()
        player.close()
        player.deleteLater()
        ov._timer.stop()
        for timer_name in ("_zorder_timer", "_idle_timer"):
            timer = getattr(ov, timer_name, None)
            if timer is not None:
                timer.stop()
        ov.hotkeys.unregister()
        ov.tray.hide()
        ov.hide()
        ov.deleteLater()
        app.processEvents()
        res.append("player-ui ok (now/report/history/immersive)")
    except Exception:
        res.append("player-ui FAIL: "
                   + traceback.format_exc().strip().splitlines()[-1])
    _mark(res[-1])

    ok = not any("FAIL" in r for r in res)
    line = "[selftest] v%s %s :: %s" % (APP_VERSION, "PASS" if ok else "FAIL", " | ".join(res))
    log(line)
    _mark("RESULT " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1

def main():
    # 守护进程模式：不建 GUI，只负责监护 / 拉起主程序
    if SUPERVISE_FLAG in sys.argv:
        watch = 0
        startup = any(a.lower() == "--startup" for a in sys.argv[1:])
        if WATCH_PID_FLAG in sys.argv:
            try:
                watch = int(sys.argv[sys.argv.index(WATCH_PID_FLAG) + 1])
            except (IndexError, ValueError):
                watch = 0
        # 打包产物优先转发给原生 watchdog（~10KB / 1-2MB 内存），别再起
        # 一份完整 Qt 应用当监工。老版本升级留下的自启项写的是
        # 「Desktop-sing.exe --supervise」，在这里转发保证它们也走原生版。
        wd = _watchdog_exe()
        if wd:
            import subprocess
            flags = 0x00000008 | 0x08000000   # DETACHED_PROCESS | CREATE_NO_WINDOW
            cmd = [wd] + ([WATCH_PID_FLAG, str(watch)] if watch else [])
            if startup:
                cmd.append("--startup")
            try:
                subprocess.Popen(cmd, creationflags=flags, close_fds=True)
                return 0
            except Exception:
                log("原生 watchdog 拉起失败，回落 Python 守护进程:\n"
                    + traceback.format_exc())
        return run_supervisor(watch)

    # 打包后自检：Desktop-sing.exe --selftest（验证依赖收全，不拉守护进程、不改配置）
    if SELFTEST_FLAG in sys.argv:
        # 自检的日志必须落在临时目录：以前它和生产日志共用一个文件，
        # 用户日志里塞满「测试歌曲 - 测试歌手」「字体镜像失败 t.ttf」上千行。
        os.environ.setdefault("DS_LOG_FILE", os.path.join(
            tempfile.gettempdir(), "desktop-lyrics-selftest.log"))
        return _selftest()

    from app.bootstrap import run

    return run(sys.argv)

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        # 打包成无控制台 exe 后，异常没地方看，额外落一份文件便于排查
        try:
            with open(os.path.join(CFG_DIR, "fatal.txt"), "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
        except OSError:
            pass
        log("fatal:\n" + traceback.format_exc())
        raise
