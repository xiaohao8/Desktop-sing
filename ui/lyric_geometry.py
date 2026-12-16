# -*- coding: utf-8 -*-
"""悬浮歌词条的几何常量、字形缓存与纯绘制小件。

从 ``lyrics_overlay.py`` 头部抽出（v2.1.4 结构重构第一刀）：这里只放
「没有 self、没有配置、没有网络」的东西——各种样式的边距/尺寸常量、
字形与描边位图缓存、缓动函数、颜色小工具。绘制模块（``ui/overlay_paint.py``）
和主入口都从这里取，避免两边各存一份。

约定：本模块不得 import ``lyrics_overlay``；它只依赖 Qt、``ui_theme``、
``ui.tints`` 与 ``i18n``，保证任何方向的导入都不会成环。
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QPainter, QPainterPath, QPen,
                           QTransform)

import ui_theme
from i18n import _I18N_TABLES, ui_lang
from ui import tints

# ======================================================================
# 悬浮条尺寸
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


def pill_bg_color(accent: QColor) -> QColor:
    h, s, v, _a = accent.getHsvF()
    if h is None:
        h, s = 0.6, 0.3
    return QColor.fromHsvF(h, min(0.6, s * 0.7), 0.16, 0.80)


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
