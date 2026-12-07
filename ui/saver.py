# -*- coding: utf-8 -*-
"""氛围屏保与设置页预览控件。"""
from __future__ import annotations

import math
import random
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QCursor, QFont, QFontMetrics, QPainter, QPainterPath,
    QPen, QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QLabel, QWidget

import fonts as _fonts
from fonts import _font_with_fallback
from lyrics import DEFAULT_ACCENT1
from ui.widgets import _FocusRingByKeyboard
from ui_theme import UI_R_PREVIEW
from ui import tints

WEEKDAY_CN = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


def pick_screen(ov):
    """屏保铺在哪块屏：歌词条所在屏 → 鼠标所在屏 → 主屏 → None。

    抽成纯函数是为了能脱离 QWidget 单测（多显示器下选错屏是用户可见 bug：
    副屏看歌词，屏保却把主屏黑了）。

    歌词条隐藏时 ``ov.screen()`` 可能拿到 None/失效包装，所以每次取用都兜底；
    ``isVisible()`` 为假时直接走鼠标屏 —— 隐藏窗口的 screen() 不代表用户视线。
    """
    scr = None
    try:
        if ov is not None and ov.isVisible():
            scr = ov.screen()
    except Exception:
        scr = None
    if scr is None:
        scr = QApplication.screenAt(QCursor.pos())
    if scr is None:
        scr = QApplication.primaryScreen()
    return scr


class AmbientSaver(QWidget):
    """全屏氛围屏保：黑底防烧屏

    设计要点（OLED 防烧屏）：
      · 纯黑打底 —— 黑像素在 OLED 上不发光，本身就是最省屏的待机态
      · 所有元素（时钟/封面光晕/歌词）都以不同周期缓慢漂移，避免像素长时间静止
      · 亮度低（时钟约 120/255），并做极慢的呼吸，不出现高亮静止块
      · 视频/音频继续播放，但屏保只画极简信息，长时间挂着也不会烧屏
    """

    finished = Signal()

    # ---- 屏保版式常量：所有比例只在这里出现（paintEvent 不再自己写字号与坐标）----
    SAFE_X = 0.055          # 左右安全边距（占宽）
    SAFE_Y = 0.055          # 上下安全边距（占高）
    ZONE_GAP = 0.045        # 文字区与动画带之间的最小空隙（占高）—— 保证两者永不相交
    TEXT_DRIFT = 0.075      # 文字块的横向换位幅度（占宽），从安全边距里预留出来

    # 文字区里**必须**留给 AOD 换位的比例。
    # 没有这条约束时，4 行版式在 16:9 上正好把文字区填满（block_h ≈ tz_h），
    # 换位行程只剩零点几像素 —— 换位代码在跑，但一点位移都没有，等于没写。
    # 于是自动适配会优先缩字号把它让出来，而不是让"防烧屏"悄悄失效。
    TRAVEL_MIN = 0.20
    K_MIN = 0.60            # 为让出行程而缩字号的下限（缩到这里就改走"塞进整区"的退路）
    K_FLOOR = 0.34          # 连整个文字区都塞不下时的极限下限
    # 文字块高度上限（占 min(w,h)）。
    # 没有它的时候，字号的唯一约束是各自风格的文字区高度：particle/orbits 的动画带
    # 占掉上半屏，文字区就小，时钟被压到 ~135px；bars/minimal 的文字区大得多，
    # 同一个时钟能到 183px —— 切主题时时钟会明显跳大跳小。
    # 用一个统一上限锁住，四种风格的时钟尺寸才基本一致（实测 151~164px）。
    # 取值是"观感 vs 防烧屏"的折中：再压小能换到更大换位行程，但时钟会显得单薄。
    TEXT_MAX_H = 0.340

    # AOD 式换位：让同一簇文字长期不在同一处点亮，摊薄每个像素的占空比。
    # 只做几像素的抖动是防不住烧屏的 —— 时钟像素的**平均**位置不变，占空比依旧接近 1。
    ANCHORS = 3             # 文字区内的驻留档位（顶 / 中 / 底）
    ANCHOR_HOLD = 200.0     # 每档驻留秒数
    ANCHOR_MOVE = 8.0       # 换档过渡秒数（smoothstep，不突跳）

    # 长时间空闲渐进变暗（类似显示器的 ASBL）：前 DIM_START 秒满亮，
    # 之后 DIM_RAMP 秒内线性压到 DIM_FLOOR —— 挂机越久越安静，也更省屏。
    DIM_START = 600.0
    DIM_RAMP = 3000.0
    DIM_FLOOR = 0.62

    def __init__(self, ov: object):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.ov = ov
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setCursor(Qt.BlankCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self._t0 = time.monotonic()
        self._done = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update)
        self._timer.start(100)
        # ---- 粒子场（惰性构建，防烧屏：粒子自身极慢漂移 + 低亮度） ----
        self._particles = None          # [(x, y, z, vx, vy, r), ...]
        self._p_geom = None             # 生成时的 (w,h,带顶部,带高)；变化后重建
        self._p_t0 = time.monotonic()   # 粒子相位基准

    # ---------- 生命周期 ----------

    def start(self):
        # 屏保铺在哪块屏：优先跟随歌词条所在的屏（用户在副屏看歌词，屏保就该盖副屏），
        # 歌词条没显示时退到鼠标所在屏，再退主屏。选屏逻辑见模块级 pick_screen()。
        # 旧实现写死 primaryScreen().geometry().center()，多显示器下副屏用户按了屏保
        # 却看到主屏全屏黑掉、副屏毫无动静 —— 像功能没生效。
        scr = pick_screen(self.ov)
        if scr is None:
            return
        self.setGeometry(scr.geometry())
        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.OtherFocusReason)

    def finish(self):
        if self._done:
            return
        self._done = True
        self._timer.stop()
        self.hide()
        self.finished.emit()
        self.deleteLater()

    # ---------- 输入即退出 ----------

    def keyPressEvent(self, e):
        self.finish()

    def mousePressEvent(self, e):
        self.finish()

    def wheelEvent(self, e):
        self.finish()

    def closeEvent(self, e):
        self._done = True
        self._timer.stop()
        self.finished.emit()

    # ---------- 粒子系统（3D 粒子星云，极简不晕） ----------

    def _ensure_particles(self, w: int, h: int, band):
        """懒构建粒子场；尺寸或动画带变化时重建。

        粒子位置**按动画带生成**（不是按整屏）—— 原来按整屏铺，
        结果星云从上到下糊满屏幕，时钟数字上和底部歌词上都压着粒子。
        """
        key = (w, h, round(band.top(), 1), round(band.height(), 1))
        if self._particles is not None and self._p_geom == key:
            return
        n = int(max(160, min(520, (w * h) / 4000)))      # 密度自适应
        cx, cy = w / 2.0, band.center().y()
        rx = min(w * 0.46, band.height() * 1.60)         # 横半径
        ry = band.height() * 0.44                        # 纵半径：一律落在带内
        pts = []
        for _ in range(n):
            z = 0.18 + 0.82 * random.random()            # z∈[0.18,1] 越远越暗
            # 密度剖面：约六成挤进核心（幂次把它压向 0），其余在外层弥散。
            # 旧版是 rr = 0.10 + 0.88*rand 的均匀铺 —— 铺出来是"一盒子灰尘"，
            # 没有星云该有的核心—晕结构。
            if random.random() < 0.60:
                rr = random.random() ** 2.10             # 核心簇
            else:
                rr = 0.24 + 0.76 * random.random()       # 外层弥散
            rr_y = rr * (0.58 + 0.42 * random.random())  # 纵向再压扁些，星云是扁的
            a = random.uniform(0.0, math.pi * 2)
            pts.append([cx + math.cos(a) * rr * rx,
                        cy + math.sin(a) * rr_y * ry,
                        z,
                        random.uniform(-2.6, 2.6), random.uniform(-1.2, 1.2),
                        # 尺寸分层：多数是细尘，少数是亮点（幂次 > 1 压向小值）
                        0.9 + 3.0 * (random.random() ** 2.6),
                        random.uniform(0.0, math.pi * 2.0),
                        1 if random.random() > 0.66 else 0])   # 约 1/3 用副色调
        self._particles = pts
        self._p_geom = key
        self._p_t0 = time.monotonic()

    def _draw_particles(self, p: QPainter, w: int, h: int, plan):
        """3D 粒子「星云」：绕动画带中心缓慢公转 + 一丝呼吸，低亮度不烧屏。

        粒子按带生成、绘制时又裁到带内，并且**越靠带边缘越暗** ——
        个别粒子漂到带边被裁时是"淡出"，不会硬生生切出一条直边。
        """
        band = plan["band"]
        self._ensure_particles(w, h, band)
        t = time.monotonic() - self._p_t0
        # 用 plan 里已经带游移的中心（不是 band 的几何中心）：星云整体缓慢迁移，
        # 核心才不会变成一个长期不动的亮点。
        cxm, cym = plan["bcx"], plan["bcy"]
        breathe, dim = plan["breathe"], plan["dim"]
        rot = t * (2 * math.pi / 44.0)             # 44s 一圈，很慢不易晕
        c1, c2 = self.ov.accent1, self.ov.accent2
        col1 = (c1.red(), c1.green(), c1.blue())
        col2 = (c2.red(), c2.green(), c2.blue())
        half_h = max(1.0, band.height() / 2.0)
        for pt in self._particles:
            x, y, z, vx, vy, r0, ph, tint = pt
            ca, sa = math.cos(rot * z), math.sin(rot * z)
            xr = (x - cxm) * ca - (y - cym) * sa + cxm
            yr = (x - cxm) * sa + (y - cym) * ca + cym
            # 自身缓慢漂移（有界正弦，不越界；避免旧写法用 % 把负向漂移绕到屏幕右侧）
            xr += math.sin(t * 0.11 + ph) * (w * 0.030)
            yr += math.cos(t * 0.08 + ph) * (h * 0.016)
            sc = (0.6 + 0.9 * z)                   # 近大远小
            rr = r0 * sc
            if rr < 0.4:
                continue
            edge = min(1.0, abs(yr - cym) / half_h)   # 0 带中心 → 1 带边缘
            fade = 1.0 - edge * edge
            a = int((24 + 66 * z) * (0.82 + 0.18 * breathe) * fade * dim)
            if a <= 2:
                continue
            ar, ag, ab = col2 if tint else col1    # 双色混合，星云有层次
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(ar, ag, ab, a))
            p.drawEllipse(QPointF(xr, yr), rr, rr)

    @staticmethod
    def _band_drift(t, band: QRectF):
        """动画内容整体的极慢游移（双轴 Lissajous，周期 257s / 173s，互不成整数比）。

        为什么需要它：星云核心、星轨圆心这些元素只绕**自身中心**旋转 ——
        像素的平均位置根本没变，占空比照样接近 1（实测周期内平均亮度到 85/255）。
        让整团内容在带内缓慢迁移，核心才真的换地方。
        振幅刻意压小（宽 5.5%、高 11%），肉眼看是"在漂"，不是"在动"。
        """
        return (math.sin(t * 2 * math.pi / 257.0) * band.width() * 0.055,
                math.cos(t * 2 * math.pi / 173.0) * band.height() * 0.11)

    @staticmethod
    def _fill_band_glow(p: QPainter, band: QRectF, ar: int, ag: int, ab: int, a0: float,
                        cx: float = None, cy: float = None):
        """把一圈径向光晕**内切**进动画带里填满。

        为什么不是直接 `p.fillRect(band, 圆渐变换刷)`：圆的半径按带的长边算，
        到带的上下边时渐变还远没衰减到 0，fillRect 一刀切下去，就在带的边界
        留下一条可见的亮度阶跃（实测阶跃 6~13/255，肉眼能看见一条横向接缝，
        浅色壁纸上尤其明显）。改成先把画布纵向压扁、再填一个内切正方形里的圆：
        椭圆恰好内切于动画带，四条边中点与四个角处 alpha 精确为 0 ——
        接缝不是"调参调到看不见"，而是数学上不存在。
        """
        if cx is None or cy is None:
            cx, cy = band.center().x(), band.center().y()
        hw = max(1.0, band.width() / 2.0)
        hh = max(1.0, band.height() / 2.0)
        p.save()
        p.translate(cx, cy)
        p.scale(1.0, hh / hw)                    # 圆 → 压成带的内切椭圆
        grad = QRadialGradient(QPointF(0.0, 0.0), hw)
        grad.setColorAt(0.0, QColor(ar, ag, ab, int(a0)))
        grad.setColorAt(0.45, QColor(ar, ag, ab, int(a0 * 0.30)))
        grad.setColorAt(1.0, tints.black(0))
        p.setPen(Qt.NoPen)
        p.fillRect(QRectF(-hw, -hw, hw * 2.0, hw * 2.0), QBrush(grad))
        p.restore()

    def _draw_particle_glow(self, p: QPainter, w: int, h: int, plan):
        """粒子模式中央的极淡封面光晕（收在动画带内，文字落在干净的黑上）。"""
        br, dim = plan["breathe"], plan["dim"]
        c = self.ov.accent1
        self._fill_band_glow(p, plan["band"], c.red(), c.green(), c.blue(),
                             (20 + 12 * br) * dim, plan["bcx"], plan["bcy"])

    # ---------- 版式：屏保唯一的布局来源 ----------

    def _anchor_pos(self, t) -> float:
        """文字块在文字区内的归一化纵向位置 0(顶)..1(底)。

        按 ANCHORS 个档位循环驻留，档间用 smoothstep 过渡（不突跳）。
        这是 AOD 的做法：只做几像素抖动是防不住烧屏的 —— 时钟那几个字的像素
        **平均**位置没变，占空比依旧接近 1；整簇换位才真正摊薄了每个像素。
        """
        n = max(2, self.ANCHORS)
        period = self.ANCHOR_HOLD + self.ANCHOR_MOVE
        tt = t % (period * n)
        i = int(tt // period)
        frac = tt - i * period
        a = i / (n - 1.0)
        b = ((i + 1) % n) / (n - 1.0)
        if frac <= self.ANCHOR_HOLD:
            return a
        m = (frac - self.ANCHOR_HOLD) / self.ANCHOR_MOVE
        return a + (b - a) * (m * m * (3.0 - 2.0 * m))

    def _dim(self, t) -> float:
        """长时间空闲后的整体亮度系数（显示器 ASBL 的软件版）"""
        if t <= self.DIM_START:
            return 1.0
        k = min(1.0, (t - self.DIM_START) / self.DIM_RAMP)
        return 1.0 - (1.0 - self.DIM_FLOOR) * k

    def _plan(self, w, h, t):
        """算出这一帧的版式：动画带 / 文字区 / 每行文字的字号·颜色·基线。

        为什么要有这个函数（而不是继续在 paintEvent 里各写各的 y 比例）：
          · 原来各风格的 y 位置按 h 的比例写死，字号却按 min(w,h) 算，两边各算各的，
            从没校验过彼此的实际高度。于是 bars 的日期直接压在歌词上、
            orbits 的日期被挤到屏幕最底部（离下边缘只剩几十像素）、
            particle 的粒子铺满全屏、连时钟数字上都压着粒子。
          · 现在文字块的**真实高度**由 QFontMetrics 量出来，再在文字区里定位；
            动画另占一条带，绘制时裁剪到带内。文字区与动画带之间留 ZONE_GAP，
            两者在构造上就不可能相交 —— 遮挡是被结构杜绝的，不是调参凑出来的。
          · paintEvent 与回归测试读同一个函数，「断言不重叠」与「画出来不重叠」
            才是同一件事，不会各算各的然后悄悄漂移。
        """
        ov = self.ov
        style = ov.saver_style if ov.saver_style in ("particle", "minimal", "bars", "orbits") \
            else "particle"
        sx, sy = w * self.SAFE_X, h * self.SAFE_Y
        m = min(w, h)
        gap = h * self.ZONE_GAP
        # 面板里的实时预览只有 252x142：按正常比例画出来字会小到看不清。
        # 小尺寸切「紧凑模式」——少一行、字号相对放大。
        compact = m < 260

        cur = ov._current_text or ""
        nxt = ov._next_text or ""

        # ---- 1. 动画带 与 文字可用区（都夹在安全边距之内）----
        # 带高比上一版各收 2~3 个百分点：文字区跟着变高，自动适配就不必为了
        # 让出 TRAVEL_MIN 的换位行程把字号缩得太狠。
        if style == "particle":
            band = QRectF(0.0, 0.0, float(w), h * 0.49)
            tz_top, tz_bot = band.bottom() + gap, h - sy
        elif style == "bars":
            band = QRectF(0.0, h * 0.735, float(w), h * 0.265)
            tz_top, tz_bot = sy, band.top() - gap
        elif style == "orbits":
            band = QRectF(0.0, sy * 0.6, float(w), h * 0.47)
            tz_top, tz_bot = band.bottom() + gap, h - sy
        else:                                   # minimal：没有动画，整块安全区都给文字
            band = None
            tz_top, tz_bot = h * 0.14, h * 0.86

        now = time.localtime()
        hhmm = time.strftime("%H:%M", now)
        date_s = "%s  %s" % (time.strftime("%Y 年 %m 月 %d 日", now), WEEKDAY_CN[now.tm_wday])

        def build(k):
            cpx = max(12, int(m * 0.170 * k))
            f_c = _font_with_fallback(ov.font_family or _fonts.FONT_CUR)
            f_c.setPixelSize(cpx)
            f_c.setBold(False)
            fm_c = QFontMetrics(f_c)
            dpx = max(10, int(m * 0.0215 * k))
            f_d = _font_with_fallback(ov.font_family or _fonts.FONT_REG)
            f_d.setPixelSize(dpx)
            fm_d = QFontMetrics(f_d)
            lpx = max(12, int(m * 0.0285 * k))
            f_l = _font_with_fallback(ov.font_family or _fonts.FONT_CUR)
            f_l.setPixelSize(lpx)
            fm_l = QFontMetrics(f_l)
            npx = max(10, int(m * 0.0195 * k))
            f_n = _font_with_fallback(ov.font_family or _fonts.FONT_REG)
            f_n.setPixelSize(npx)
            fm_n = QFontMetrics(f_n)

            # 面板缩略图（252x142 那档）只放 clock + lyric：屏保的看点是歌词，
            # 空间不够时该让位的是日期，不是歌词（旧版正好相反，缩略图里只剩日期）。
            rows = [("clock", f_c, fm_c, hhmm)]
            if compact:
                rows.append(("lyric", f_l, fm_l, cur) if cur
                            else ("date", f_d, fm_d, date_s))
            else:
                rows.append(("date", f_d, fm_d, date_s))
                if cur:
                    rows.append(("lyric", f_l, fm_l, cur))
                if nxt:
                    rows.append(("next", f_n, fm_n, nxt))
            # 行距整体收紧（原 0.013/0.050/0.016）：把省下的高度还给字号和换位行程
            gs = [max(5.0, m * 0.011), max(10.0, m * 0.034), max(4.0, m * 0.013)]
            gs = gs[:max(0, len(rows) - 1)]
            hh = sum(fm.height() for _, _, fm, _ in rows) + sum(gs)
            return rows, gs, hh

        # ---- 2. 量高 + 自动适配（三级退路）----
        #   ① 缩字号，先把 TRAVEL_MIN 的换位行程留出来（防烧屏优先）
        #   ② 字号缩到 K_MIN 还让不出行程 → 继续缩到能塞进整个文字区（不丢行）
        #   ③ 连整区都塞不下 → 按重要度丢行（next → date），永远保住 clock + lyric
        tz_h = max(1.0, tz_bot - tz_top)
        fit_target = min(tz_h * (1.0 - self.TRAVEL_MIN), m * self.TEXT_MAX_H)
        rows, gs, block_h = build(1.0)
        k = 1.0
        if block_h > fit_target:
            # 先用线性估计一步到位：块高 ≈ 各行字高之和(k 近似线性) + 行距(与 k 无关)。
            # 早先用固定 6% 的阶梯逐级下探，落点最多会多缩 5%，白白丢掉一圈字号。
            body1 = block_h - sum(gs)
            if body1 > 0:
                k = max(self.K_MIN, min(1.0, (fit_target - sum(gs)) / body1))
                rows, gs, block_h = build(k)
            while k > self.K_MIN and block_h > fit_target:
                k = max(self.K_MIN, k * 0.98)
                rows, gs, block_h = build(k)
            while k > self.K_FLOOR and block_h > tz_h:
                k = max(self.K_FLOOR, k * 0.94)
                rows, gs, block_h = build(k)
        while block_h > tz_h and len(rows) > 2:
            for drop in ("next", "date"):
                if any(r[0] == drop for r in rows):
                    rows = [r for r in rows if r[0] != drop]
                    break
            gs = gs[:max(0, len(rows) - 1)]
            block_h = sum(fm.height() for _, _, fm, _ in rows) + sum(gs)

        # ---- 3. 定位：块在文字区内按 anchor 驻留（AOD 式换位）----
        anchor = self._anchor_pos(t)
        block_top = tz_top + max(0.0, tz_h - block_h) * anchor

        # 动画内容整体游移的中心（见 _band_drift）：光晕 / 星云 / 星轨共用一个中心，
        # 三种风格才会一起漂，而不是各漂各的。
        bcx, bcy = w / 2.0, (band.center().y() if band is not None else h * 0.5)
        if band is not None:
            _bdx, _bdy = self._band_drift(t, band)
            bcx += _bdx
            bcy += _bdy

        breathe = 0.5 + 0.5 * math.sin(t * 2 * math.pi / 53.0)
        dim = self._dim(t)
        COL = {"clock": tints.SAVER_CLOCK, "date": tints.SAVER_DATE,
               "lyric": QColor(ov.accent1), "next": tints.SAVER_NEXT}
        BASE = {"clock": 104, "date": 74, "lyric": 122, "next": 56}

        lines = []
        y = block_top
        for i, (key, f, fm, text) in enumerate(rows):
            if i:
                y += gs[i - 1]
            lines.append({"key": key, "font": f, "fm": fm, "text": text,
                          "baseline": y + fm.ascent(),
                          "color": COL[key],
                          "alpha": BASE[key] * dim * (0.92 + 0.08 * breathe)})
            y += fm.height()

        # ---- 4. 横向：长歌词省略号截断 + 换位只在预留的空隙里走 ----
        # 以前长歌词不截断，一长就顶出屏幕左右边缘（也是一种"遮挡"）。
        drift = w * self.TEXT_DRIFT
        max_w = max(40.0, w - 2 * sx - 2 * drift)
        for ln in lines:
            ln["text"] = ln["fm"].elidedText(ln["text"], Qt.ElideRight, int(max_w))
            ln["width"] = ln["fm"].horizontalAdvance(ln["text"])
        block_w = max(ln["width"] for ln in lines)
        slack = max(0.0, (w - 2 * sx - block_w) / 2.0)
        # 横向也走"驻留档位"（0 → 中 → 1 的 smoothstep 循环），而不是正弦。
        # 正弦大部分时间停在振幅中段，摊薄占空比的效果很差；驻留式才会让同一簇字
        # 在几个明确位置上各停一段，像素的平均位置真的变了（和纵向换位同一个道理）。
        # 系数 1.37 让横向周期与纵向换位不成整数倍，二维覆盖图案不会很快重复。
        dx = (self._anchor_pos(t * 1.37 + 51.0) * 2.0 - 1.0) * min(drift, slack)

        return {"style": style, "w": w, "h": h, "band": band,
                "lines": lines,
                # k：自动适配后的字号系数（1.0 = 未缩）。留给调参与诊断看，
                # 不是绘制必需 —— 但少了它排查"时钟怎么变小了"要重新推算。
                "k": k,
                # travel：AOD 换位的实际行程。巡检会断言它没被字号挤成 0 ——
                # 这个盲点曾经真的存在（4 行版式在 16:9 上行程只有 0.1px）。
                "travel": tz_h - block_h,
                "bcx": bcx, "bcy": bcy,
                "cx": w / 2.0 + dx, "breathe": breathe, "dim": dim,
                "block": QRectF(w / 2.0 + dx - block_w / 2.0, block_top, block_w, block_h),
                "tz": QRectF(0.0, tz_top, float(w), tz_h)}

    def _draw_text_block(self, p, plan):
        """按 _plan 算好的基线逐行画文字（水平居中于 cx）"""
        cx = plan["cx"]
        for ln in plan["lines"]:
            a = int(ln["alpha"])
            if a <= 2 or not ln["text"]:
                continue
            c = ln["color"]
            col = QColor(c.red(), c.green(), c.blue(), min(255, a))
            path = QPainterPath()
            path.addText(QPointF(cx - ln["width"] / 2.0, ln["baseline"]), ln["font"], ln["text"])
            p.fillPath(path, col)

    def _draw_bars(self, p, w, h, plan):
        """音浪：底部居中的对称音条，低亮度、缓慢多频起伏，不晕。

        峰高上限取自动画带高度 —— 旧版把峰高写死成 h*0.26、基线 h*0.96，
        峰值时中央几根音条正好顶到上一句歌词上。
        """
        band = plan["band"]
        t = time.monotonic() - self._p_t0
        ar, ag, ab = self.ov.accent1.red(), self.ov.accent1.green(), self.ov.accent1.blue()
        breathe, dim = plan["breathe"], plan["dim"]
        n = 28
        gap = w * 0.010
        bw = (w * 0.82 - gap * (n - 1)) / n
        # 水平跟着整体游移走：音条的**公共基线**本来是一条长期不灭的亮线
        # （实测那些像素占空比 100%），让整排音条横向缓慢迁移才能把它摊开。
        # 竖直方向不动 —— 音浪基线上下晃会立刻显得"画面在抖"。
        x0 = w * 0.09 + (plan["bcx"] - w / 2.0)
        base = band.bottom() - band.height() * 0.06
        max_h = band.height() * 0.80        # 留 20% 顶部余量：峰值也够不到文字
        half = (n - 1) / 2.0
        for i in range(n):
            fi = abs(i - half) / (n / 2.0)          # 0 中心 → 1 边缘
            env = 0.30 + 0.70 * (1.0 - fi)          # 中间高、两边低（左右对称）
            v = 0.55 + 0.45 * math.sin(t * 0.7 + i * 0.45)
            v = v * 0.6 + 0.4 * (0.5 + 0.5 * math.sin(t * 0.23 + i * 0.9))
            bh = max(2.0, max_h * env * v)
            x = x0 + i * (bw + gap)
            a = int((38 + 80 * (bh / max_h)) * (0.82 + 0.18 * breathe) * dim)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(ar, ag, ab, a))
            r = min(bw / 2.0, 5.0)
            p.drawRoundedRect(QRectF(x, base - bh, bw, bh), r, r)

    def _draw_orbits(self, p, w, h, plan):
        """星轨：以动画带中心为圆心的多层同心轨道，各环不同角速度缓慢公转（内外反向）。

        半径上限同时受带高约束 —— 旧版按 min(w,h)*0.34 算，
        16:9 上最外圈压扁后的最低几颗星正好蹭到时钟的头顶。
        """
        band = plan["band"]
        t = time.monotonic() - self._p_t0
        cx, cy = plan["bcx"], plan["bcy"]        # 带游移的中心：星轨圆心不再钉死
        ar, ag, ab = self.ov.accent1.red(), self.ov.accent1.green(), self.ov.accent1.blue()
        dim = plan["dim"]
        # 纵向压扁系数：0.62 的椭圆比正圆更像"轨道"
        FLAT = 0.62
        # 纵向是压扁椭圆，所以 r_max 由「带高一半 ÷ FLAT」反推，再留 6% 余量
        r_max = min(w * 0.42, band.height() * 0.5 / FLAT * 0.94)
        self._fill_band_glow(p, band, ar, ag, ab, 14 * dim)
        c2 = self.ov.accent2
        a2r, a2g, a2b = c2.red(), c2.green(), c2.blue()
        rings = 5
        for ri in range(rings):
            R = (ri + 1) / rings * r_max
            z = (ri + 1) / rings
            speed = (0.10 + ri * 0.05) * (1.0 if ri % 2 == 0 else -1.0)   # 内外反向
            # 极淡的椭圆轨线：让"星轨"读得出轨道来。旧版只有散点，远看像一圈钟面刻度。
            p.setPen(QPen(QColor(ar, ag, ab, max(1, int(7 * z * dim))), 1.0))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx, cy), R, R * FLAT)
            # 星数逐环不等，避免各环等分后连成规则"钟面"
            stars = 6 + ri * 3 + (ri * ri) % 4
            for s in range(stars):
                # 黄金角抖动：打散等分感；只跟序号/环号有关，不随时间漂，星点不会乱跳
                jit = 0.34 * math.sin(s * 2.399963 + ri * 1.7)
                ang = 2 * math.pi * s / stars + t * speed + jit
                x = cx + math.cos(ang) * R
                y = cy + math.sin(ang) * R * FLAT
                tw = 0.5 + 0.5 * math.sin(t * 0.30 + s * 1.3 + ri)
                a = int((22 + 74 * z) * (0.74 + 0.26 * tw) * dim)
                # 大小分层：同一环里也有大有小，比"一圈等大点"更像星空
                rr = 0.9 + 2.3 * z * (0.55 + 0.75 * ((s * 5 + ri * 3) % 7) / 6.0)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(a2r, a2g, a2b, a) if (s + ri) % 3 == 0
                           else QColor(ar, ag, ab, a))
                p.drawEllipse(QPointF(x, y), rr, rr)

    # ---------- 绘制 ----------

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.TextAntialiasing)
        w, h = self.width(), self.height()
        t = time.monotonic() - self._t0

        p.fillRect(0, 0, w, h, tints.black())     # 纯黑打底（OLED 上黑像素不发光）
        plan = self._plan(w, h, t)

        # 动画先画，并且**裁剪到动画带**：即使动画在数学上画到了带外，
        # 也压不到文字 —— 遮挡在结构上就不可能发生，不依赖参数调得多巧。
        if plan["band"] is not None:
            p.save()
            p.setClipRect(plan["band"])
            if plan["style"] == "particle":
                self._draw_particle_glow(p, w, h, plan)
                self._draw_particles(p, w, h, plan)
            elif plan["style"] == "bars":
                self._draw_bars(p, w, h, plan)
            elif plan["style"] == "orbits":
                self._draw_orbits(p, w, h, plan)
            p.restore()

        self._draw_text_block(p, plan)
        p.end()


class SaverPreview(_FocusRingByKeyboard, QLabel):
    """Keyboard-operable screen-saver preview that keeps the QLabel look."""

    activated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._accent = QColor(DEFAULT_ACCENT1)
        self.setFocusPolicy(Qt.StrongFocus)

    def set_accent(self, color: QColor):
        self._accent = QColor(color)
        self.update()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            event.accept()
            self.activated.emit()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.hasFocus() and self._key_focus:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(self._accent, 2))
            painter.drawRoundedRect(
                QRectF(1.0, 1.0, self.width() - 2, self.height() - 2),
                UI_R_PREVIEW, UI_R_PREVIEW)
            painter.end()
