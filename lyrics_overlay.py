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
    QRectF, QEasingCurve, QVariantAnimation, Signal, QSize, QLocale,
)
from PySide6.QtGui import (
    QAction, QBrush, QColor, QFont, QFontDatabase,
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
    extract_accent, fetch_cover_image, fetch_cover_with_retry,
    fetch_kugou_lyric, fetch_kugou_search,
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

# Windows 进程侧杂活（单实例/守护/自启/锁屏）已搬到 app/win_process.py（v2.1.4 结构重构）
from app.win_process import (  # noqa: F401
    DESKTOP_READOBJECTS, DESKTOP_SWITCHDESKTOP,
    ENTRY_SCRIPT, INSTANCE_MUTEX, LANZOU_MIRRORS, RESTART_SIG, SELFTEST_FLAG,
    STOP_SENTINEL, STORE_MODE, SUPERVISED_ENV, SUPERVISE_FLAG, SUPERVISOR_PID,
    WAKE_SIG, WATCH_PID_FLAG, _LASTINPUTINFO, _SYNCHRONIZE, _RUN_KEY,
    _acquire_instance_mutex, _app_command, _clear_wake, _close_handle,
    _cleanup_pid_file, _instance_alive, _pid_alive, _request_takeover,
    _request_wake, _startup_command, _watchdog_exe, autostart_enabled,
    ensure_idna_codec, idle_seconds, is_msix_packaged, lanzou_mirror,
    run_supervisor, session_locked, set_autostart, spawn_supervisor,
    stop_supervisor, supervisor_alive,
)

# ======================================================================
# 悬浮窗
# ======================================================================

# 几何常量 / 字形缓存 / 纯绘制小件已抽到独立模块（v2.1.4 结构重构第一刀）
from ui.lyric_geometry import (  # noqa: F401
    MARGIN, PILL_RADIUS, PAD_L, PAD_R, GAP, COVER, H_NORMAL, H_WAITING,
    MARGIN_N, COVER_N, GAP_N, MARGIN_IOS, IOS_COVER, IOS_GAP, IOS_RADIUS,
    MARGIN_SP, SP_PAD_L, SP_PAD_R, SP_GAP, SP_COVER, SP_RADIUS, SPOTIFY_GREEN,
    VINYL_DISC, VINYL_GAP, MARGIN_V, HALO_CARD, HALO_BARE, DIM_CARD, DIM_BARE,
    GAP_DIM_ALPHA, GAP_DIM_FADE, GAP_DIM_MIN_HOLD, GAP_DIM_SPAN_RATIO,
    KARAOKE_SOFT_EDGE, STYLE_NAMES, THEME_DROP_SHADOW, POSITION_MARGIN,
    POS_FREE, POSITION_PRESETS, POSITION_PRESET_NAMES, ANIM_STYLES, WEEKDAY_CN,
    FAN_R_FACTOR, FAN_R_MIN, WAVE_AMP, IDLE_TITLE, IDLE_TITLE_EN, IDLE_HINT,
    IDLE_HINT_EN, IDLE_LINE, IDLE_SUB, idle_texts, pill_bg_color, _font_sig,
    glyph_path, text_path, char_transform, draw_lock_glyph, _out_back,
    _out_cubic, _smoothstep, karaoke_color, _GLYPH_CACHE, _GLYPH_CACHE_LIMIT,
    _HALO_PENS_CACHE, _HALO_LAYER_CACHE,
)

# UI 质感令牌（面板 / 控件 / 菜单 / 浮层共用「光从上方来」的假设）。
# 面板与巡检脚本都按 `lyrics_overlay.UI_*` 取，故在本模块保留这层转出。
from ui_theme import (  # noqa: F401
    UI_R_CARD, UI_R_CTRL, UI_R_ICONBTN, UI_CARD_TOP, UI_CARD_BODY,
    UI_CARD_BOT, UI_CTRL_TOP, UI_CTRL_BOT, UI_EDGE_HI, UI_EDGE_LO,
    UI_EDGE_MID, UI_GROOVE, UI_R_PREVIEW,
)


APP_VERSION = "2.1.3"

# 版本号仍是「入口唯一真源」（构建脚本按本行正则取版本），进程侧模块在运行时读取
# 注入值，避免 app/win_process.py 反向 import 入口成环。
import app.win_process as _win_process  # noqa: E402

_win_process.APP_VERSION = APP_VERSION

# LRCLIB 的 User-Agent：Desktop-sing/<版本>，随 APP_VERSION 走（隐私声明里
# 描述为「自己的名称标识 + 版本号」，改版本不用再动声明）。
_LRCLIB_UA = "Desktop-sing/%s" % APP_VERSION


from ui.winframe import open_startup_settings  # noqa: E402  系统设置页（外壳集成件）

# ---------------- 发布仓库元数据 ----------------
# 仅供构建/发布脚本和 update.json 维护使用；应用运行时不读取、不联网检查、
# 也不向用户展示更新入口。蓝奏云表：版本号 → {"setup": 安装版, "portable": 免安装版}。
UPDATE_REPO = "xiaohao8/Desktop-sing"        # GitHub（源码主仓）
GITHUB_RELEASES_PAGE = "https://github.com/%s/releases" % UPDATE_REPO


# 精选适合听歌场景的字体（按本机安装情况过滤；覆盖中英文）
CURATED_FONTS = [
    "Noto Sans SC", "DingTalk JinBuTi", "Alibaba PuHuiTi 3.0",
    "Alibaba PuHuiTi", "Source Han Sans CN", "LXGW WenKai",
    "Poppins", "Montserrat", "Nunito",
]


# ======================================================================
# 进程保活：守护进程（--supervise）+ 心跳哨兵
#   Windows 上线程救不了「进程整个挂掉」，所以保活必须有一个外部监工：
#   监工只做一件事 —— 拉起主程序、盯着它，非正常退出就退避后重拉。
#   用户点「退出」是正常退出（exit 0），监工随之收工，不会诈尸。
# ======================================================================


# ======================================================================
# 空闲 / 锁屏检测：氛围屏保用
# ======================================================================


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


from app.config import _salvage_json, load_config, save_config  # noqa: F401


# 绘制层（度量 / 布局 / 描边缓存 / 五种样式）已搬到独立模块（v2.1.4 结构重构）
from ui.overlay_paint import OverlayPaintMixin  # noqa: E402

# 五种样式的实际绘制已单独成层（v2.1.4 结构重构）
from ui.overlay_styles import OverlayStylesMixin  # noqa: E402

# 胶囊尺寸与布局已单独成层（v2.1.4 结构重构）
from ui.overlay_layout import OverlayLayoutMixin  # noqa: E402

# 设置/外观开关已搬到独立模块（v2.1.4 结构重构）
from ui.overlay_settings import OverlaySettingsMixin  # noqa: E402

# 歌词抓取/时间轴已搬到独立模块（v2.1.4 结构重构）
from ui.overlay_lyrics import OverlayLyricsMixin  # noqa: E402

# 播放会话/校准已搬到独立模块（v2.1.4 结构重构）
from ui.overlay_session import OverlaySessionMixin  # noqa: E402
from ui.overlay_session import seek_took_effect  # noqa: F401,E402

# 托盘与右键菜单已搬到独立模块（v2.1.4 结构重构）
from ui.overlay_menu import OverlayMenuMixin  # noqa: E402

# 窗口几何/位置/显示模式已搬到独立模块（v2.1.4 结构重构）
from ui.overlay_window import OverlayWindowMixin  # noqa: E402

class LyricOverlay(OverlayPaintMixin, OverlayStylesMixin, OverlayLayoutMixin,
                  OverlaySettingsMixin, OverlayLyricsMixin, OverlaySessionMixin,
                  OverlayMenuMixin, OverlayWindowMixin, QWidget):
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
        # 换歌风暴：播放器每秒切一首（两个实例抢状态 / 用户狂点下一首）时，
        # 每次换歌都抓词会把线程和 CPU 打满（实测 109 条线程、CPU 116%、
        # 界面 Not Responding）。快速连续换歌先只换界面，等停稳 4 秒再抓词。
        self._media_storm = {"ts": 0.0, "until": 0.0, "pending": None}
        self._storm_timer = QTimer(self)
        self._storm_timer.setSingleShot(True)
        self._storm_timer.timeout.connect(self._flush_storm)
        self._storm_log_t = 0.0
        self._empty_fetch_log_t = 0.0
        self._retry_count = 0
        # ---- 歌词时间轴复审（2026-12-02）----
        # 取词那一刻的时长可能是上一首的（QQ 换曲瞬间实测），按错时长选出来的
        # 词会整首错下去。真时长到位后复审一次，对不上就后台重取。
        self._fit_key = None        # 已复审过的 (歌词 id, 整数时长)
        self._fit_dur = 0.0         # 上次复审用的时长（抖动 ≤2s 不重复算）
        self._refit_done = set()    # 已自动重取过的 "title|artist|整数时长"
        self._refit_old = None      # 自动重取前的那份歌词（重取更差时保留它）
        self._refit_req = None      # 「复审重取」那次请求的 req_id（供 _on_fetched 识别）
        self._prov_map = {}         # req_id -> 取词来源（"songid" / "guess"），worker 写
        # 正在抓取的歌词槽：同一首歌重复触发 _start_fetch 时复用它，别再开一条线程。
        # 旧实现每次 mediaChanged 都开新线程（每条最多等 LRCLIB 18s）；实测 12:31
        # SMTC 会话横跳时 4 秒触发了 3 次，线程数一路涨到 142，界面直接卡死。
        self._fetch_slots = {}      # key -> {"req": 最新 req_id}
        self._lyric_prov = ""       # 当前歌词的来源（"songid" 时跳过时长复审重取）
        self._net_down = False             # 最近一次抓取是否网络级失败（区分占位文案）
        self.roma = []                     # [[t, 罗马音], ...]（网易云 romalrc）
        self._roma_map = {}                # 行号 -> 罗马音文本
        self.panel = None           # SettingsPanel 惰性创建
        self._current_text = ""
        self._next_text = ""
        self._spans_cache = {}      # 行号 -> (text, spans)，避免每帧重算逐字时间轴
        self._fit_cache = {}        # 长句字号拟合缓存（见 _fit_font），播放态每帧都查
        self._sig_tick = 0          # 接管哨兵轮询计数（约每 15 帧查一次文件）
        self._last_frame_t = 0.0    # 主线程心跳：上一帧的 monotonic 时刻（>6s 记一次停顿）
        # GUI 线程被卡死时的诊断转储：>20s 没出帧就把所有线程栈写进日志
        # （2026-12-14 12:31 真机：界面 Not Responding、日志停在半句，进程里
        #   142 条线程，事后什么都查不到。下一次卡死要能看见「卡在哪一行」。）
        self._stall_wd = None
        self._stall_dump_t = 0.0
        self._sync_log_t = 0.0      # 「歌词对齐」抽样日志（60s 一条，便于真机核对）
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

        # 收听时长定期落盘。原来只有「开报告页」和「正常退出」才 flush，
        # 强杀 / 崩溃 / 断电会整段丢失，侧栏「今日听歌」一直停在 0 分钟。
        # 30s 提交一次增量，不记播放次数（次数仍只在 final flush 按 20s 计）。
        self._listen_flush_timer = QTimer(self)
        self._listen_flush_timer.setInterval(30000)
        self._listen_flush_timer.timeout.connect(self._flush_listening)
        self._listen_flush_timer.start()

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



    # ---------------- 位置 / 配置 ----------------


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


    def _quit(self):
        # 退出路径里全是「可能在等锁/等 IO」的动作（flush 落盘、注销全局热键、
        # 停守护进程）。2026-12-14 15:21 实测 restart.sig 触发后进程卡在退出里
        # 十几秒不响应（Responding=False），新版本接管只能干等。这里挂一个
        # 硬兜底：4 秒内没走完就直接退，保证「让位」永远不超过 4 秒。
        # 硬兜底只能用「真的在退出」的场景。smoke / 单测里也会主动调 _quit()
        # 来验证哨兵写入，一旦把 os._exit 排进事件循环，4 秒后测试进程会静默
        # 以 exit=0 消失（2026-12-14 22:5x 反复遇到：日志停在某个 check 之后、
        # 无 traceback、退出码 0）。测试进程用 DS_NO_HARD_EXIT=1 关掉它。
        if os.environ.get("DS_NO_HARD_EXIT", "") not in ("1", "true", "yes"):
            try:
                QTimer.singleShot(4000, lambda: os._exit(0))
            except Exception:
                pass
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



    # ---------------- 全局快捷键 ----------------


    def _show_settings_panel(self) -> bool:
        """Create and show the standalone settings window."""
        try:
            # 幂等：面板已经开着时只提到前台。真机日志里同一次打开会打两条
            # 「设置面板已打开」+ 两条原生兜底 —— 双击/两个入口各触发一次，
            # 重复 show 还会再排一轮 120/400ms 的 Win32 兜底定时器。
            if self.panel is not None and self.panel.isVisible():
                self.panel.raise_()
                self.panel.activateWindow()
                return True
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











    # ---------------- 逐字时间轴 ----------------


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


    # ---------------- 布局 ----------------


    NO_LYRIC_HINT_KEY = "♫ 纯音乐或暂无歌词"   # 占位文案原文（i18n key）；布局与绘制必须同源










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


    # ---------------- QQ 音乐进度校准（只读 UIA，手动触发） ----------------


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
        # 探针必须跑在**独立线程**里，不能借用 Qt 主线程。
        # 主线程被 QApplication 初始化成了 STA 公寓，而 WinRT 的
        # MediaManager 及其 session 对象是在别处创建的敏捷对象；在主线程上
        # 直接 await 会偶发 RPC_E_WRONG_THREAD（0x8001010e，faulthandler 抓到的
        # 现场就是 asyncio.run 停在这一行），表现为「日志已 PASS，进程却
        # 0xC0000005 退出」。生产代码一直在自己的采集线程里跑 asyncio，
        # 自检照抄这条路径，既避免公寓冲突，也更接近真实链路。
        def _probe_worker(box: dict):
            async def _probe():
                # winsdk 返回的是 IAsyncOperation（不是 coroutine），必须在 async 函数里 await
                if not _load_smtc():
                    raise RuntimeError("SMTC 绑定缺失（winsdk / winrt 未安装）")
                # 与采集线程同一铁律：WinRT await 一律 wait_for（2026-11-13 事故教训）。
                # 沙箱/坏驱动下不挂超时的话，--selftest 会永远卡死在这里。
                mgr = await asyncio.wait_for(
                    _media_w.MediaManager.request_async(), 20.0)
                sessions = mgr.get_sessions() or []
                names = []
                cur_dur = 0.0
                cur_status = ""
                try:
                    _cur = mgr.get_current_session()
                    cur_aumid = (_cur.source_app_user_model_id or "") if _cur else ""
                except Exception:
                    cur_aumid = ""
                for s in sessions:              # 读属性触发 WinRT 类型解析，顺带验证裁剪
                    try:
                        prop = await asyncio.wait_for(
                            s.try_get_media_properties_async(), 10.0)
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

            try:
                box["val"] = asyncio.run(_probe())
            except BaseException as exc:                       # noqa: BLE001
                box["err"] = exc

        _box: dict = {}
        _th = threading.Thread(target=_probe_worker, args=(_box,), daemon=True,
                               name="selftest-smtc")
        _th.start()
        _th.join(30.0)
        if _th.is_alive():
            raise RuntimeError("SMTC 探针超时（30s 未返回）")
        if "err" in _box:
            raise _box["err"]
        n, names, cur_dur, cur_status = _box["val"]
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

def _hard_exit(code: int):
    """不经 CRT 收尾、直接从内核杀掉自己。

    普通 os._exit 走的是 ExitProcess：它会逐个 DLL 跑 DllMain(DETACH)，Qt 与
    winrt 的静态析构在「还有 Python 线程活着」的现场偶发 abort —— 自检里表现
    为日志已写 PASS、退出码却是 0xC0000005/0xC0000409（10 次里挂 1 次，
    faulthandler 抓到的现场是 `Fatal Python error: Aborted` 停在 os._exit 这一行）。
    TerminateProcess 不跑任何用户态收尾，退出码由我们指定，进程状态本来也要
    丢了，最稳。

    ⚠️ ctypes 原型必须显式声明：GetCurrentProcess() 返回伪句柄 -1（HANDLE 是
    64 位），不写 restype 时 ctypes 默认按 c_int 取，句柄被截成
    0x00000000FFFFFFFF → TerminateProcess 拿到的不是伪句柄，直接失败（返回 0，
    被我们忽略）→ 落到下面的 os._exit 走 ExitProcess。于是这条「最稳」的路径
    其实从来没用上：自检偶发 0xC0000005 还在，2026-12-16 14:48 甚至在
    ExitProcess 里卡死 10 分钟不退出（线程卡在 DllMain，外面 TerminateProcess
    也杀不掉）。现在按 wintypes 原型调用，并在失败时把错误码写进 fault 日志。
    """
    try:
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateProcess.restype = wintypes.BOOL
        # 成功时 TerminateProcess 不返回；能走到下一行就说明失败了
        kernel32.TerminateProcess(kernel32.GetCurrentProcess(),
                                  int(code) & 0xFFFFFFFF)
    except Exception:
        pass
    os._exit(int(code))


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
    # 自检要**硬退出**：它建过 QApplication / COM 探针 / 字体镜像线程，单靠
    # sys.exit 走正常清理，PyInstaller 的 bootloader 父进程会一直等子进程
    # （实测 2026-12-14 10:55 跑完 --selftest 后留下一个 9MB 僵尸 exe 占着
    # 文件句柄，下一次打包直接 WinError 32）。selftest 不写任何用户状态，
    # 直接 os._exit 最安全。
    if SELFTEST_FLAG in sys.argv:
        try:
            # 自检偶尔在「日志已写 PASS」之后以 0xC0000005/0xC0000409 退出
            # （-1073741819 / -1073740791），是哪个线程在什么时候炸的一直没证据。
            # faulthandler 会把崩溃现场的全部线程栈落到文件里，只在自检时开。
            import faulthandler
            faulthandler.enable(open(os.path.join(
                tempfile.gettempdir(), "desktop-lyrics-selftest-fault.log"),
                "w", encoding="utf-8"), all_threads=True)
        except Exception:
            pass
        try:
            _code = main()
        except Exception:
            try:
                with open(os.path.join(CFG_DIR, "fatal.txt"), "w",
                          encoding="utf-8") as f:
                    f.write(traceback.format_exc())
            except OSError:
                pass
            _code = 1
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        # 日志改成异步写盘后，os._exit 会把队列里最后几行（含 PASS 结论）一起带走，
        # 表现为「日志停在 歌词对齐，没有 PASS」却退出码 0。这里先排空。
        try:
            from media.watcher import _AudioProbe
            _AudioProbe.stop_all(2.0)
        except Exception:
            pass
        try:
            from app.env import flush_log
            flush_log(3.0)
        except Exception:
            pass
        _hard_exit(int(_code or 0))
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
