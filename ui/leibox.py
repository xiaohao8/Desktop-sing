# -*- coding: utf-8 -*-
"""LeiBox 组件在本项目里的 Qt 移植（不引入 WebView / Node 运行时）。

本项目界面是 PySide6，LeiBox 的组件包是 React/Vue/vanilla DOM，无法直接挂载，
所以这里按「同一套视觉语言 + 同一套运动参数」用 QPainter 重画。保留组件来源
与署名，具体见 docs/leibox/README.md。

1) DotGridLoader ← LeiBox「点阵加载」ai-generating
   https://leibox.pantoria.cn/docs/animations/ai-generating
   移植自本站 vanilla 包 AiImageGenerationEngine.js 的计算部分：
   20×20 点阵、两个移动焦点的椭圆轨道（rx/ry/速度/相位/呼吸）、
   作用半径 110px、intensity = (1 - d / R) ** 1.4 * weight、
   缩放 0.333 → 0.65、底色到亮色按强度插值。颜色改为本项目主题令牌。

2) paint_vinyl_sleeve ← LeiBox「黑胶唱片书架」deadwax-vinyl-shelf
   https://leibox.pantoria.cn/docs/animations/deadwax-vinyl-shelf
   只移植静态画面语言：纸质封套 + 从封套右侧抽出的黑胶 + 封套上的排版。
   没有搬运 React/GSAP 场景，也不使用示例封面（示例封面版权归各权利人）。
   设计参考：Filatov Design https://demo.filatov.design/deadwax/
"""
from __future__ import annotations

import math
import random
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from ui import tints
from ui_glass import qcolor

# 「减少动态效果」开关已移除：动效永远开启（项目硬约束）。
# 仍保留 set_reduce_motion/reduce_motion 两个接口，避免旧调用点报错。
_REDUCE_MOTION = False


def set_reduce_motion(on: bool) -> None:
    """兼容旧接口：忽略设置，动效不因系统/旧配置关闭。"""
    return


def reduce_motion() -> bool:
    return False

# 两个焦点的轨道参数，排序与数值取自 ai-generating 的 orbs 定义。
_ORBS = (
    # rx, ry, sx, sy, px, py, pulse_speed
    (90.0, 70.0, 0.7, 1.1, 0.0, 0.0, 0.0),
    (70.0, 95.0, -1.2, 0.8, 2.0, 1.5, 0.35),
)
# 原组件的焦点坐标是 20×20×18 画布里的绝对坐标（以左上角为原点）。本类把点
# 挪到以控件中心为原点，所以焦点按控件中心直接算；早先额外减了一次画布中心，
# 把整团光压到左上角，看起来像整块点阵没居中（208px 控件上偏 17×35px）。
_EFFECT_RADIUS = 110.0
_MIN_SCALE = 0.333
_MAX_SCALE = 0.65
_TIME_GAIN = 0.0012

_GRAIN_TILE = None


def _grain_brush() -> QBrush:
    """纸纹：一张 48×48 的随机白点小图平铺。

    早先用等距横线，放大看是一板一眼的条纹（像 CRT 扫描线），换成随机点
    才读得出「纸」。整份只生成一次。
    """
    global _GRAIN_TILE
    if _GRAIN_TILE is None:
        rnd = random.Random(20261207)
        tile = QPixmap(48, 48)
        tile.fill(Qt.transparent)
        tp = QPainter(tile)
        for _ in range(320):
            tp.setPen(QPen(QColor(255, 255, 255, rnd.choice((7, 10, 13))), 1))
            tp.drawPoint(rnd.randrange(48), rnd.randrange(48))
        tp.end()
        _GRAIN_TILE = tile
    return QBrush(_GRAIN_TILE)


# 舞台封面里封套与黑胶的比例（StageCover 贴阴影时也要用同一组数）
SLEEVE_RATIO = 0.60
DISC_RATIO = 0.31


class DotGridLoader(QWidget):
    """20×20 点阵的等待反馈（LeiBox ai-generating 的 Qt 版）。

    只在 ``active`` 时跑定时器；控件本身不画任何底板，直接叠在页面底色上。
    """

    def __init__(self, parent=None, rows: int = 20, cols: int = 20,
                 cell: float = 18.0, dot: float = 12.0, fps: int = 30):
        super().__init__(parent)
        self._rows = max(3, int(rows))
        self._cols = max(3, int(cols))
        self._cell = float(cell)
        self._dot = float(dot)
        self._base = QColor("#e4e4e7")
        self._hot = QColor("#989898")
        self._active = False
        self._started = time.monotonic()
        self._fade_t0 = self._started
        # 屏幕坐标系里的点位置只跟行列有关，先算一次。
        # 用 (n-1)/2 而不是 n/2 做中心：偶数格时前者对称，后者整块会偏左/偏上
        # 半格（208px 控件上实测偏 17×35px，看起来像「没对齐」）。
        cx = (self._cols - 1) / 2.0
        cy = (self._rows - 1) / 2.0
        self._points = [
            ((c - cx) * self._cell, (r - cy) * self._cell)
            for r in range(self._rows) for c in range(self._cols)
        ]
        self._timer = QTimer(self)
        self._timer.setInterval(max(16, int(1000 / max(1, fps))))
        self._timer.timeout.connect(self.update)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)

    # ---------- 状态 ----------
    def set_colors(self, base, hot):
        self._base = qcolor(base, QColor("#e4e4e7"))
        self._hot = qcolor(hot, QColor("#989898"))
        self.update()

    def set_theme(self, theme):
        """底色用中性描边色，亮点用主色：和卡片材质同源，不另起一套配色。"""
        self.set_colors(getattr(theme, "border_strong", "#d6dbdf"),
                        getattr(theme, "accent_fill", "#2f6f5e"))

    def set_active(self, on: bool):
        on = bool(on)
        if on == self._active:
            return
        self._active = on
        if on:
            self._started = time.monotonic()
            self._fade_t0 = time.monotonic()
            if not reduce_motion():
                self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def is_active(self) -> bool:
        return self._active

    def sizeHint(self) -> QSize:
        return QSize(int(self._cols * self._cell * 0.72),
                     int(self._rows * self._cell * 0.72))

    # ---------- 绘制 ----------
    def paintEvent(self, _e):
        if not self._active:
            return
        w, h = self.width(), self.height()
        if w <= 4 or h <= 4:
            return
        span_x = self._cols * self._cell
        span_y = self._rows * self._cell
        # 留一档余量：整格外扩会让最外一圈点被控件边缘切掉半个。
        scale = min(w / span_x, h / span_y) * 0.86
        ox, oy = w / 2.0, h / 2.0
        t = (time.monotonic() - self._started) * _TIME_GAIN * 1000.0
        focus = []
        for rx, ry, sx, sy, px, py, pulse in _ORBS:
            # 第二个焦点还会按 pulse 呼吸，权重 0.35~1
            weight = (math.sin(t * pulse) + 1.0) / 2.0 if pulse > 0 else 1.0
            focus.append((math.sin(t * sx + px) * rx,
                          math.cos(t * sy + py) * ry,
                          weight))
        br, bg, bb = self._base.red(), self._base.green(), self._base.blue()
        hr, hg, hb = self._hot.red(), self._hot.green(), self._hot.blue()
        # 两级透明度也要一起插值，否则暗点会被刷成实心（浅色主题下满屏墨点）。
        ba, ha = self._base.alpha(), self._hot.alpha()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        base_r = self._dot / 2.0 * scale
        hot_r = base_r * (_MAX_SCALE / _MIN_SCALE)
        # 出现时 180ms 淡入：不然点阵是「啪」地弹出来，像加载失败。
        appear = 1.0
        if not reduce_motion():
            appear = min(1.0, (time.monotonic() - self._fade_t0) / 0.18)
        half_x = max(1.0, span_x / 2.0)
        half_y = max(1.0, span_y / 2.0)
        for dx, dy in self._points:
            px_ = ox + dx * scale
            py_ = oy + dy * scale
            # 底色点按到中心的半径淡出：整块均匀画会读成一块方形点阵，
            # 边缘出现硬直的方框边界。椭圆淡出后只留下中心的雾气。
            rn = math.hypot(dx / half_x, dy / half_y)
            edge = max(0.0, min(1.0, (1.02 - rn) / 0.42))
            edge = edge * edge * (3.0 - 2.0 * edge)
            strength = 0.0
            for fx, fy, weight in focus:
                ddx = fx - dx
                ddy = fy - dy
                dist = (ddx * ddx + ddy * ddy) ** 0.5
                if dist < _EFFECT_RADIUS:
                    v = 1.0 - dist / _EFFECT_RADIUS
                    strength += (v ** 1.4) * weight
            strength = min(1.0, strength)
            if strength <= 0.01:
                if edge <= 0.02:
                    continue
                p.setBrush(QColor(br, bg, bb, int(ba * edge * appear)))
                p.drawEllipse(QPointF(px_, py_), base_r * (0.55 + 0.45 * edge),
                              base_r * (0.55 + 0.45 * edge))
                continue
            radius = base_r + (hot_r - base_r) * strength
            p.setBrush(QColor(int(br + (hr - br) * strength),
                              int(bg + (hg - bg) * strength),
                              int(bb + (hb - bb) * strength),
                              int((ba + (ha - ba) * strength) * appear)))
            p.drawEllipse(QPointF(px_, py_), radius, radius)
        p.end()


def paint_vinyl_sleeve(p: QPainter, block: QRectF, pix, *,
                       accent, title: str = "", artist: str = "",
                       font_family: str = "Microsoft YaHei UI",
                       text_color=None, muted_color=None,
                       sleeve_ratio: float = SLEEVE_RATIO,
                       disc_ratio: float = DISC_RATIO,
                       sleeve_light: bool = False, sleeve_top=None,
                       sleeve_bottom=None):
    """在 ``block`` 里画「纸质封套 + 从右侧抽出的黑胶」。

    ``pix`` 为空时用纸纹封套 + 封套上的排版（歌手小字 + 歌名大字）代替封面。
    黑胶只有一部分露在封套外，右边缘对齐 block 右边，和 deadwax 抽片的中途
    状态一致。
    """
    side = min(block.width(), block.height())
    s = side * sleeve_ratio
    sleeve = QRectF(block.left(), block.center().y() - s / 2.0, s, s)
    disc_r = side * disc_ratio
    disc_c = QPointF(block.right() - disc_r, block.center().y())
    text_color = text_color or tints.white(232)
    muted_color = muted_color or tints.white(150)

    # ---------- 黑胶 ----------
    # 投影：多层逐渐透明的圆，代替高斯模糊（层数太少会看见台阶）
    for i, alpha in ((2.0, 16), (4.0, 11), (7.0, 8), (10.0, 5), (14.0, 3)):
        p.setPen(Qt.NoPen)
        p.setBrush(tints.black(alpha))
        p.drawEllipse(QPointF(disc_c.x() + 3, disc_c.y() + 5),
                      disc_r + i, disc_r + i)
    body = QLinearGradient(disc_c.x() - disc_r, disc_c.y() - disc_r,
                           disc_c.x() + disc_r, disc_c.y() + disc_r)
    body.setColorAt(0.0, QColor("#26272d"))
    body.setColorAt(0.45, QColor("#141519"))
    body.setColorAt(1.0, QColor("#0b0c0f"))
    p.setBrush(body)
    p.setPen(QPen(tints.white(34), 1))
    p.drawEllipse(disc_c, disc_r - 0.5, disc_r - 0.5)
    # 音槽：一圈圈极淡的同心线，只在靠近外缘处画，中心留给唱片标
    p.setBrush(Qt.NoBrush)
    rings = 18
    for i in range(rings):
        frac = 0.42 + 0.56 * (i / float(rings - 1))
        p.setPen(QPen(tints.white(8 if i % 2 == 0 else 4), 1))
        p.drawEllipse(disc_c, disc_r * frac, disc_r * frac)
    # 斜向高光：黑胶的塑料反光，别做成镜面
    sheen = QLinearGradient(disc_c.x() - disc_r, disc_c.y() + disc_r,
                            disc_c.x() + disc_r, disc_c.y() - disc_r)
    sheen.setColorAt(0.0, tints.white(0))
    sheen.setColorAt(0.42, tints.white(16))
    sheen.setColorAt(0.52, tints.white(0))
    sheen.setColorAt(1.0, tints.white(0))
    p.setPen(Qt.NoPen)
    p.setBrush(sheen)
    p.drawEllipse(disc_c, disc_r - 1, disc_r - 1)
    # 唱片标 + 中心孔
    label_r = disc_r * 0.33
    lab = QColor(accent)
    lab.setAlpha(52)
    p.setBrush(lab)
    p.setPen(QPen(tints.white(30), 1))
    p.drawEllipse(disc_c, label_r, label_r)
    ring = QColor(accent)
    ring.setAlpha(120)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(ring, 1))
    p.drawEllipse(disc_c, label_r * 0.72, label_r * 0.72)
    p.setBrush(tints.black(200))
    p.setPen(QPen(tints.white(46), 1))
    p.drawEllipse(disc_c, 2.4, 2.4)

    # ---------- 封套 ----------
    path = QPainterPath()
    path.addRoundedRect(sleeve, 6.0, 6.0)
    p.save()
    p.setClipPath(path)
    if pix is not None and not pix.isNull():
        p.drawPixmap(sleeve.toRect(), pix)
        # 封面压暗一点点，避免纯白封面在深色舞台上刺眼
        p.fillRect(sleeve, tints.black(18))
    else:
        paper = QLinearGradient(sleeve.topLeft(), sleeve.bottomRight())
        top = sleeve_top or tints.COVER_PLACEHOLDER_TOP
        bottom = sleeve_bottom or tints.COVER_PLACEHOLDER_BOTTOM
        paper.setColorAt(0.0, QColor(top).lighter(118 if not sleeve_light else 103))
        paper.setColorAt(1.0, QColor(bottom))
        p.fillRect(sleeve, paper)
        # 纸纹：横向细纤维 + 一条斜向受光
        p.fillRect(sleeve, _grain_brush())
        grain = QLinearGradient(sleeve.topLeft(), sleeve.bottomRight())
        grain.setColorAt(0.0, tints.white(16) if not sleeve_light else tints.white(90))
        grain.setColorAt(0.55, tints.white(0))
        p.fillRect(sleeve, grain)
        _paint_sleeve_caption(p, sleeve, title, artist, font_family,
                              text_color, muted_color)
    # 书脊：左缘一条暗边，让封套读成有厚度的盒子
    spine = QLinearGradient(sleeve.left(), 0, sleeve.left() + 10.0, 0)
    spine.setColorAt(0.0, tints.black(70 if not sleeve_light else 14))
    spine.setColorAt(1.0, tints.black(0))
    p.fillRect(QRectF(sleeve.left(), sleeve.top(), 10.0, sleeve.height()), spine)
    p.restore()

    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(tints.white(40) if not sleeve_light else tints.ink(23, 22, 26, 34), 1))
    p.drawPath(path)
    # 上沿一道极细的高光，替代整片渐变
    p.setPen(QPen(tints.white(46) if not sleeve_light else tints.white(170), 1))
    p.drawLine(QPointF(sleeve.left() + 7, sleeve.top() + 0.5),
               QPointF(sleeve.right() - 7, sleeve.top() + 0.5))


def _paint_sleeve_caption(p: QPainter, sleeve: QRectF, title: str, artist: str,
                          font_family: str, text_color, muted_color):
    """封套下部的排版：歌手小字 + 歌名大字，排版语言取自 deadwax 封套。"""
    pad = max(14.0, sleeve.width() * 0.075)
    inner_w = sleeve.width() - pad * 2
    title = (title or "").strip()
    artist = (artist or "").strip()
    # 小封套（<170px）放不下「歌手 / 歌名 / 页脚」三段：字号缩到 10px 仍会
    # 溢到封套外。但整块退回一个音符又等于一张白纸 —— 1600×1000 窗口下
    # 封面 281px、封套只有 163px，正好落进这一档，空封面就变成一块空白。
    # 改成「一个轻音符 + 单行歌名」，仍像一张唱片，而不是占位色块。
    if sleeve.width() < 170:
        tiny = sleeve.width() < 110
        cx = sleeve.center().x()
        side = sleeve.width() * (0.34 if tiny else 0.20)
        note_y = (sleeve.center().y() - side * 0.55 if tiny
                  else sleeve.top() + sleeve.height() * 0.26)
        _note_glyph(p, QRectF(cx - side / 2, note_y, side, side * 1.15),
                    tints.with_alpha(QColor(muted_color), 66))
        # 封套只有 75px 时，单行歌名连四个字都排不下（只能出「睡前别…」），
        # 而封套右边就是大号曲名。这里只留音符，不做重复又必然截断的排版。
        if tiny or not title:
            return
        pad_s = max(10.0, sleeve.width() * 0.10)
        t_font = QFont(font_family, max(9, int(sleeve.width() * 0.085)))
        t_font.setBold(True)
        p.setFont(t_font)
        p.setPen(QColor(text_color))
        fm = p.fontMetrics()
        box = QRectF(sleeve.left() + pad_s, sleeve.bottom() - pad_s - 30.0,
                     sleeve.width() - pad_s * 2, 30.0)
        p.drawText(box, Qt.AlignHCenter | Qt.AlignBottom,
                   fm.elidedText(title, Qt.ElideRight, int(box.width())))
        return
    if not title and not artist:
        # 连歌名都没有时只留一个很轻的音符，别再堆排版
        side = sleeve.width() * 0.26
        _note_glyph(p, QRectF(sleeve.center().x() - side / 2,
                              sleeve.center().y() - side / 2, side, side * 1.15),
                    tints.with_alpha(QColor(muted_color), 58))
        return
    # 自下而上堆叠：页脚 → 歌名 → 歌手，三段不重叠
    foot_h = 12.0
    foot_rect = QRectF(sleeve.left() + pad, sleeve.bottom() - pad - foot_h,
                       inner_w, foot_h)
    foot_font = QFont(font_family, 7)
    foot_font.setLetterSpacing(QFont.AbsoluteSpacing, 1.6)
    p.setFont(foot_font)
    foot = QColor(muted_color)
    foot.setAlpha(118)
    p.setPen(foot)
    p.drawText(foot_rect, Qt.AlignLeft | Qt.AlignVCenter, "DESKTOP LYRICS")

    title_bottom = foot_rect.top() - 10.0
    if title:
        # 长歌名按可用宽度自动缩字号，最多两行
        # 封套只有 200px 时，13px 起的字号会把歌名顶出封套、压到歌手行上；
        # 下限放到 10px，循环也就有了真正能缩的余地。
        size = int(max(10, min(26, sleeve.width() * 0.075)))
        while size > 9:
            t_font = QFont(font_family, size)
            t_font.setBold(True)
            p.setFont(t_font)
            box_w, box_h = inner_w, size * 2.7
            used = p.boundingRect(QRectF(0, 0, box_w, box_h),
                                  Qt.AlignLeft | Qt.TextWordWrap, title)
            if used.height() <= box_h + 1:
                break
            size -= 2
        title_rect = QRectF(sleeve.left() + pad, title_bottom - box_h,
                            box_w, box_h)
        p.setPen(QColor(text_color))
        p.drawText(title_rect, Qt.AlignLeft | Qt.AlignBottom | Qt.TextWordWrap,
                   title)
        artist_bottom = title_rect.top() - 5.0
    else:
        artist_bottom = title_bottom

    if artist:
        a_font = QFont(font_family, 9)
        a_font.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
        p.setFont(a_font)
        p.setPen(QColor(muted_color))
        fm = p.fontMetrics()
        p.drawText(QRectF(sleeve.left() + pad, artist_bottom - 16, inner_w, 16),
                   Qt.AlignLeft | Qt.AlignBottom,
                   fm.elidedText(artist.upper(), Qt.ElideRight, int(inner_w)))


def _note_glyph(p: QPainter, r: QRectF, color):
    """一个很轻的音符：符头 + 符干 + 符尾，避免再画第三方图标。"""
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    head_r = r.width() * 0.22
    p.drawEllipse(QPointF(r.left() + head_r, r.bottom() - head_r * 0.9),
                  head_r, head_r * 0.86)
    stem_w = max(1.6, r.width() * 0.075)
    p.drawRoundedRect(QRectF(r.left() + head_r * 2 - stem_w * 0.5,
                             r.top() + r.height() * 0.10, stem_w,
                             r.height() * 0.72), stem_w / 2, stem_w / 2)
    flag = QPainterPath()
    flag.moveTo(r.left() + head_r * 2 - stem_w * 0.5, r.top() + r.height() * 0.10)
    flag.cubicTo(r.left() + r.width() * 0.95, r.top() + r.height() * 0.16,
                 r.left() + r.width() * 0.95, r.top() + r.height() * 0.34,
                 r.left() + r.width() * 0.52, r.top() + r.height() * 0.46)
    flag.lineTo(r.left() + r.width() * 0.50, r.top() + r.height() * 0.40)
    flag.cubicTo(r.left() + r.width() * 0.84, r.top() + r.height() * 0.30,
                 r.left() + r.width() * 0.84, r.top() + r.height() * 0.18,
                 r.left() + head_r * 2 - stem_w * 0.5, r.top() + r.height() * 0.16)
    flag.closeSubpath()
    p.setBrush(color)
    p.drawPath(flag)


# ---------------------------------------------------------------------------
# 下面三个是「背景/氛围」类的纯绘制函数，由 StageBackdrop / LyricsCanvas /
# 欢迎窗调用。都是低 alpha 叠加，不改变底色，只加一层可读的结构。
# ---------------------------------------------------------------------------

def paint_cosmic(p: QPainter, rect: QRectF, t: float, accent: QColor, *,
                 alpha: int = 1.0):
    """轨道与点阵（LeiBox cosmic-panels）：几条缓慢进动的椭圆轨道 + 半色调点阵。"""
    if rect.isEmpty() or alpha <= 0:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setClipRect(rect)
    cx = rect.center().x()
    cy = rect.center().y() + rect.height() * 0.04
    base = QColor(accent)
    # 轨道：三层不同倾角的椭圆，转速很慢（相位差 120°）
    for i, (rw, rh, tilt, speed) in enumerate((
            (0.46, 0.30, -16.0, 0.09),
            (0.62, 0.40, 8.0, -0.06),
            (0.80, 0.52, -3.0, 0.04))):
        col = QColor(base)
        col.setAlpha(int((14 - i * 3) * alpha))
        p.save()
        p.translate(cx, cy)
        p.rotate(tilt + math.sin(t * speed) * 6.0)
        pen = QPen(col, 1.0)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0, 0), rect.width() * rw, rect.height() * rh)
        # 轨道上的小行星球：沿椭圆缓慢移动
        ang = t * (0.22 + i * 0.07) + i * 2.0
        px = math.cos(ang) * rect.width() * rw
        py = math.sin(ang) * rect.height() * rh
        dot = QColor(255, 255, 255)
        dot.setAlpha(int(26 * alpha))
        p.setPen(Qt.NoPen)
        p.setBrush(dot)
        p.drawEllipse(QPointF(px, py), 2.2, 2.2)
        p.restore()
    # 半色调点阵：右下角一片渐隐的点（原组件的 halftone 星云）
    p.setPen(Qt.NoPen)
    step = 13.0
    ox = rect.right() - rect.width() * 0.42
    oy = rect.bottom() - rect.height() * 0.30
    for iy in range(12):
        for ix in range(16):
            dx = ox + ix * step
            dy = oy + iy * step
            if dx > rect.right() - 6 or dy > rect.bottom() - 6:
                continue
            fall = 1.0 - (ix / 16.0) * 0.6 - (iy / 12.0) * 0.6
            if fall <= 0.05:
                continue
            a = int(20 * fall * alpha)
            if a <= 2:
                continue
            p.setBrush(QColor(255, 255, 255, a))
            rr = 0.9 + 0.8 * fall
            p.drawEllipse(QPointF(dx, dy), rr, rr)
    p.restore()


def paint_voice_glow(p: QPainter, rect: QRectF, accent: QColor, level: float, *,
                     alpha: int = 1.0):
    """语音浮光（LeiBox voice-glow）：从底边升起的柔光，随播放/暂停强弱呼吸。

    当前歌词行后面铺一层极淡的主色光，越靠近行中心越亮；暂停时降到 35%。
    """
    if rect.isEmpty() or alpha <= 0:
        return
    level = max(0.0, min(1.0, float(level)))
    if level <= 0.01:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    # 必须是无边界的径向衰减：早先用带圆角的矩形铺渐变，画出来是一块
    # 「选中的文本底色」，一眼看成分段高亮。
    # 三层同心椭圆叠加代替单层径向渐变：单层的衰减边界仍然看得见一圈
    # 椭圆轮廓，叠加后边缘是「慢慢化开」的，才像光晕。
    center = QPointF(rect.center().x(), rect.center().y() + rect.height() * 0.06)
    grad = QRadialGradient(center, max(1.0, rect.height() * 0.75))
    grad.setColorAt(0.0, ink_of(accent, int(20 * level * alpha)))
    grad.setColorAt(0.45, ink_of(accent, int(9 * level * alpha)))
    grad.setColorAt(1.0, ink_of(accent, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(grad)
    p.drawEllipse(center, rect.width() * 0.52, rect.height() * 0.78)
    p.restore()


def paint_glass_ripples(p: QPainter, rect: QRectF, t: float, accent: QColor,
                        *, alpha: int = 1.0):
    """同心玻璃波纹（LeiBox glass-ripple-onboarding）：三层错相圆环 + 星芒。"""
    if rect.isEmpty() or alpha <= 0:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setClipRect(rect)
    center = QPointF(rect.center().x(), rect.center().y() - rect.height() * 0.06)
    max_r = min(rect.width(), rect.height()) * 0.46
    for i in range(4):
        phase = (t * 0.16 + i * 0.25) % 1.0
        rr = max_r * (0.30 + 0.70 * phase)
        col = QColor(accent)
        col.setAlpha(int((1.0 - phase) * 34 * alpha))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(col, 1.4))
        p.drawEllipse(center, rr, rr * 0.82)
    # 星芒：八道短线，慢慢转
    p.save()
    p.translate(center)
    p.rotate(t * 8.0)
    for i in range(8):
        p.save()
        p.rotate(i * 45.0)
        col = QColor(255, 255, 255, int(38 * alpha))
        p.setPen(QPen(col, 1.0))
        p.drawLine(QPointF(max_r * 0.72, 0), QPointF(max_r * 0.94, 0))
        p.restore()
    p.restore()
    # 底部一层柔光
    glow = QRadialGradient(center, max_r * 1.1)
    glow.setColorAt(0.0, ink_of(accent, int(24 * alpha)))
    glow.setColorAt(1.0, ink_of(accent, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(glow)
    p.drawEllipse(center, max_r * 1.1, max_r * 0.95)
    p.restore()


def ink_of(color, alpha: int = 255) -> QColor:
    c = QColor(color)
    c.setAlpha(alpha)
    return c
