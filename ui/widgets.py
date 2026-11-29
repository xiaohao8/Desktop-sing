# -*- coding: utf-8 -*-
"""通用自绘控件：焦点环 / 开关 / 分段控件 / 主题色板 / 滚轮守卫。

从 lyrics_overlay 抽出，供设置面板与屏保预览复用。
"""
from PySide6.QtCore import (
    QEvent, QEasingCurve, QObject, QPointF, QRectF, QSize, Qt,
    QVariantAnimation, Signal,
)
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetrics, QLinearGradient, QPainter,
    QPainterPath, QPen,
)
from PySide6.QtWidgets import (
    QAbstractScrollArea, QApplication, QComboBox, QScrollArea, QScrollBar,
    QSizePolicy, QSlider, QWidget,
)

import ui_theme
from i18n import _tr
from lyrics import DEFAULT_ACCENT1
from ui_theme import (
    OVERLAY_COLOR_THEMES as COLOR_THEMES,
    OVERLAY_COLOR_THEME_MAP as COLOR_THEME_MAP,
    SWATCH_CHECK_RING as UI_SWATCH_CHECK_RING,
)


class _FocusRingByKeyboard:
    """只给「键盘进入」的焦点画主色描边。

    鼠标点过控件后控件仍持有焦点，若此时也画描边，用户会看到一圈主色留在
    控件外框上。开关尤其明显：关掉后轨道已经变灰，外圈却还挂着橙色描边，
    看起来就像上一次开启时的残影。ui_glass.GlassButton 早就按同一口径处理
    （只有 Tab / Backtab 进入才画），这里保持一致。
    """

    # 类属性兜底：即使子类忘了调 _init_key_focus 也不会 AttributeError。
    _key_focus = False

    def focusInEvent(self, event):
        self._key_focus = event.reason() in (
            Qt.TabFocusReason, Qt.BacktabFocusReason)
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._key_focus = False
        self.update()
        super().focusOutEvent(event)


class Switch(_FocusRingByKeyboard, QWidget):
    """iOS 风格开关：圆角轨道 + 滑动圆钮，比 QCheckBox 现代得多

    交互即调色：轨道在「关=灰 / 开=主色」之间随圆钮位置插值，切换有 150ms 缓动。
    """

    toggled = Signal(bool)

    def __init__(self, checked: bool = False, parent=None, w: int = 51, h: int = 31):
        super().__init__(parent)
        self._on = bool(checked)
        self._w, self._h = int(w), int(h)
        self._accent = QColor(DEFAULT_ACCENT1)
        self._theme = None
        self._knob = 1.0 if self._on else 0.0
        self._hover = False
        self.setFixedSize(self._w, self._h)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(ui_theme.THEMES["ink"]["dark"].m_fast)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._set_knob)

    def _set_knob(self, v):
        self._knob = float(v)
        self.update()

    def set_accent(self, c: QColor):
        self._accent = QColor(c)
        self.update()

    def set_theme(self, theme):
        self._theme = theme
        self.update()

    def isChecked(self) -> bool:
        return self._on

    def setChecked(self, v: bool, emit: bool = False, animate: bool = False):
        v = bool(v)
        same = (v == self._on)
        self._on = v
        if same and not animate:
            self._knob = 1.0 if v else 0.0
            self.update()
            return
        end = 1.0 if v else 0.0
        if animate:
            self._anim.stop()
            self._anim.setStartValue(self._knob)
            self._anim.setEndValue(end)
            self._anim.start()
        else:
            self._knob = end
            self.update()
        if emit:
            self.toggled.emit(v)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.setChecked(not self._on, emit=True, animate=True)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            event.accept()
            self.setChecked(not self._on, emit=True, animate=True)
            return
        super().keyPressEvent(event)

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0.5, 0.5, self._w - 1, self._h - 1)
        rad = r.height() / 2.0
        k = self._knob
        # 轨道：关=深灰，开=主色，按圆钮位置插值
        if self._theme is None:
            off = QColor(56, 61, 74)
        else:
            off = _qss_color(self._theme.surface_sunken, QColor(56, 61, 74))
            if self._theme.appearance == "light":
                off = _qss_color(self._theme.surface_sunken,
                                 QColor(229, 229, 234))
        ac = QColor(self._accent)
        track = QColor(int(off.red() + (ac.red() - off.red()) * k),
                       int(off.green() + (ac.green() - off.green()) * k),
                       int(off.blue() + (ac.blue() - off.blue()) * k))
        if self._hover:
            track = track.lighter(114)                 # 悬停时整条轨道提亮一档
        # 轨道竖向渐变（顶暗底亮）：读成"有深度的槽"，纯平色会像贴纸。
        # 描边改用暗色而非白色——开关是"嵌进面板"的控件，白边会让它浮起来。
        tg = QLinearGradient(0, r.top(), 0, r.bottom())
        tg.setColorAt(0.0, track.darker(116))
        tg.setColorAt(1.0, track.lighter(108))
        p.setPen(QPen(QColor(0, 0, 0, 96), 1))
        p.setBrush(QBrush(tg))
        p.drawRoundedRect(r, rad, rad)
        # 圆钮：先落影再画钮体——没有落影的钮压在轨道上会"贴"成一片
        pad = 3.0
        kr = rad - pad
        kx = r.left() + pad + kr + k * (r.width() - 2 * (pad + kr))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 70))
        p.drawEllipse(QPointF(kx, r.center().y() + 1.0), kr, kr)
        knob = (QColor(250, 252, 255) if self._theme is None else
                _qss_color(self._theme.surface_raised, QColor(250, 252, 255)))
        p.setBrush(knob)
        p.drawEllipse(QPointF(kx, r.center().y()), kr, kr)
        if self.hasFocus() and self._key_focus:
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(self._accent, 2))
            p.drawRoundedRect(QRectF(0.0, 0.0, self._w - 1, self._h - 1), rad, rad)
        p.end()


def _qss_color(value, fallback: QColor) -> QColor:
    """把主题 token（'#RRGGBB' 或 'rgba(r,g,b,a)'）解析成 QColor。

    Theme.border_strong 之类是 rgba() 字符串，QColor 不认这种写法；
    直接 QColor("rgba(...)") 会得到无效色（画出来是黑的）。
    """
    text = str(value or "").strip()
    if not text:
        return QColor(fallback)
    if text.lower().startswith("rgb"):
        body = text[text.find("(") + 1:text.rfind(")")]
        parts = [p.strip() for p in body.split(",") if p.strip()]
        try:
            r, g, b = (max(0, min(255, int(round(float(parts[i]))))) for i in range(3))
            a = 255
            if len(parts) > 3:
                a = max(0, min(255, int(round(float(parts[3]) * 255))))
            return QColor(r, g, b, a)
        except Exception:
            return QColor(fallback)
    color = QColor(text)
    return color if color.isValid() else QColor(fallback)


class Segmented(_FocusRingByKeyboard, QWidget):
    """分段选择器：2~4 个互斥选项，选中段用主色填充，比下拉框更直观"""

    changed = Signal(str)

    def __init__(self, items, current=None, parent=None, h: int = 32):
        super().__init__(parent)
        self._items = [(i, i) if isinstance(i, str) else (i[0], i[1]) for i in items]
        self._cur = current if current is not None else self._items[0][0]
        self._h = int(h)
        self._accent = QColor(DEFAULT_ACCENT1)
        self._theme = None
        self.setFixedHeight(self._h)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._idx_anim = QVariantAnimation(self)
        self._idx_anim.setDuration(ui_theme.THEMES["ink"]["dark"].m_base)
        self._idx_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._idx = float(self._index_of(self._cur))
        self._hover_i = -1
        self.setMouseTracking(True)                 # 未选中段要能响应悬停
        self.setToolTip(" / ".join(t for _k, t in self._items))
        self._idx_anim.valueChanged.connect(self._set_idx)

    def _label_font(self) -> QFont:
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(max(12, int(self._h * 0.42)))
        f.setBold(True)
        return f

    def sizeHint(self):
        fm = QFontMetrics(self._label_font())
        return QSize(sum(max(64, fm.horizontalAdvance(t) + 18)
                         for _k, t in self._items), self._h)

    def minimumSizeHint(self):
        return self.sizeHint()

    def _set_idx(self, v):
        self._idx = float(v)
        self.update()

    def _index_of(self, key) -> int:
        for i, (k, _l) in enumerate(self._items):
            if k == key:
                return i
        return 0

    def value(self) -> str:
        return self._cur


    def set_accent(self, c: QColor):
        self._accent = QColor(c)
        self.update()

    def set_theme(self, theme):
        """深浅主题下轨道/文字改用 token，避免浅色里出现一条黑槽。"""
        self._theme = theme
        self.update()

    def _resolve_theme(self):
        parent = self.parent()
        while parent is not None:
            theme = getattr(parent, "_theme", None)
            if theme is not None:
                return theme
            parent = parent.parent()
        return None

    def setValue(self, key, emit: bool = False, animate: bool = True):
        if key is None:
            return
        i = self._index_of(key)
        self._cur = self._items[i][0]
        if animate and abs(self._idx - i) > 0.01:
            self._idx_anim.stop()
            self._idx_anim.setStartValue(self._idx)
            self._idx_anim.setEndValue(float(i))
            self._idx_anim.start()
        else:
            self._idx = float(i)
            self.update()
        if emit:
            self.changed.emit(self._cur)

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        n = len(self._items)
        if n == 0:
            return
        seg = self.width() / n
        i = min(n - 1, max(0, int(e.position().x() // seg)))
        if self._items[i][0] != self._cur:
            self.setValue(self._items[i][0], emit=True)

    def keyPressEvent(self, event):
        n = len(self._items)
        if n:
            key = event.key()
            index = self._index_of(self._cur)
            if key in (Qt.Key_Left, Qt.Key_Up):
                event.accept()
                self.setValue(self._items[(index - 1) % n][0], emit=True)
                return
            if key in (Qt.Key_Right, Qt.Key_Down):
                event.accept()
                self.setValue(self._items[(index + 1) % n][0], emit=True)
                return
            if key == Qt.Key_Home:
                event.accept()
                self.setValue(self._items[0][0], emit=True)
                return
            if key == Qt.Key_End:
                event.accept()
                self.setValue(self._items[n - 1][0], emit=True)
                return
        super().keyPressEvent(event)

    def mouseMoveEvent(self, e):
        n = max(1, len(self._items))
        i = min(n - 1, max(0, int(e.position().x() // (self.width() / n))))
        if i != self._hover_i:
            self._hover_i = i
            self.update()

    def leaveEvent(self, e):
        if self._hover_i != -1:
            self._hover_i = -1
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        rad = h / 2.0
        theme = self._theme or self._resolve_theme()
        dark = bool(theme is not None and theme.appearance == "dark")
        if theme is None:
            track = QColor(38, 42, 50)
            knob = QColor(99, 99, 102)
            ink_sel = QColor(255, 255, 255)
            ink_hover = QColor(210, 210, 215)
            ink_idle = QColor(150, 150, 155)
        else:
            track = _qss_color(theme.surface_sunken, QColor(38, 42, 50))
            knob = QColor(99, 99, 102) if dark else                 _qss_color(theme.surface_raised, QColor(255, 255, 255))
            ink_sel = _qss_color(theme.text, QColor(255, 255, 255))
            ink_hover = _qss_color(theme.text_secondary, QColor(210, 210, 215))
            ink_idle = _qss_color(theme.text_muted, QColor(150, 150, 155))
        # iOS segmented control: soft grey track, white pill riding on top.
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(0, 0, w, h), rad, rad)
        n = max(1, len(self._items))
        seg = w / n
        pad = 2.0
        pw, ph = seg - 2 * pad, h - 2 * pad
        pr = ph / 2.0
        sx = pad + self._idx * seg
        p.setBrush(QColor(0, 0, 0, 26))
        p.drawRoundedRect(QRectF(sx, pad + 1.0, pw, ph), pr, pr)
        p.setBrush(knob)
        p.drawRoundedRect(QRectF(sx, pad, pw, ph), pr, pr)
        f = self._label_font()
        fm = QFontMetrics(f)
        p.setFont(f)
        for i, (_k, label) in enumerate(self._items):
            sel = abs(self._idx - i) < 0.5
            if sel:
                p.setPen(ink_sel)
            elif i == self._hover_i:
                p.setPen(ink_hover)
            else:
                p.setPen(ink_idle)
            p.drawText(QRectF(i * seg, 0, seg, h), Qt.AlignCenter,
                       fm.elidedText(label, Qt.ElideRight, max(8, int(seg) - 8)))
        if self.hasFocus() and self._key_focus:
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(self._accent, 2))
            p.drawRoundedRect(QRectF(1.0, 1.0, w - 2, h - 2), rad, rad)
        p.end()


class ThemeSwatches(QWidget):
    """配色主题色板（v2.0）：N 行圆角色块网格，点选即换肤。

    每块画的是该主题的双色渐变（主色 → 副色），和悬浮条上实际出现的渐变
    同源，所以「看到的=选到的」。选中态用 2px 白环 + 悬停浮起一像素；
    auto（封面取色）模式下整板降不透明度示意「未生效」，但仍可点击——
    点任意一块就是想用那块的颜色，点击方会接管切到固定主题。
    """

    changed = Signal(str)

    COLS, CHIP_W, CHIP_H, GAP = 7, 58, 34, 10
    RADIUS = 10

    def __init__(self, current=None, parent=None):
        super().__init__(parent)
        self._cur = current if current in COLOR_THEME_MAP else None
        self._hover = -1
        self._press = -1
        self._mode = "fixed"          # auto 模式下整板降不透明度（示意未生效）
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        rows = (len(COLOR_THEMES) + self.COLS - 1) // self.COLS
        self.setFixedSize(self.COLS * self.CHIP_W + (self.COLS - 1) * self.GAP,
                          rows * self.CHIP_H + (rows - 1) * self.GAP)

    # ---- 状态 ----

    def set_mode(self, mode: str):
        if mode != self._mode:
            self._mode = mode
            self.update()

    def set_selection(self, tid: str):
        if tid != self._cur:
            self._cur = tid if tid in COLOR_THEME_MAP else None
            self.update()

    def _chip_at(self, pos) -> int:
        step_x = self.CHIP_W + self.GAP
        step_y = self.CHIP_H + self.GAP
        cx = int(pos.x()) // step_x
        ox = int(pos.x()) % step_x
        cy = int(pos.y()) // step_y
        oy = int(pos.y()) % step_y
        if ox > self.CHIP_W or oy > self.CHIP_H:
            return -1
        i = cy * self.COLS + cx
        return i if 0 <= i < len(COLOR_THEMES) else -1

    # ---- 事件 ----

    def mouseMoveEvent(self, e):
        i = self._chip_at(e.position())
        if i != self._hover:
            self._hover = i
            if 0 <= i < len(COLOR_THEMES):
                self.setToolTip(_tr("%s —— 点击应用") % _tr(COLOR_THEMES[i][1]))
            self.update()

    def leaveEvent(self, e):
        if self._hover != -1:
            self._hover = -1
            self.setToolTip("")
            self.update()

    def mousePressEvent(self, e):
        self._press = self._chip_at(e.position())

    def mouseReleaseEvent(self, e):
        i = self._chip_at(e.position())
        pressed = self._press
        self._press = -1
        # 按下与松开必须落在同一块上：按住拖出色块再松手 = 取消，不误选
        if i < 0 or i != pressed or e.button() != Qt.LeftButton:
            return
        tid = COLOR_THEMES[i][0]
        if tid != self._cur or self._mode != "fixed":
            self._cur = tid
            self.update()
            self.changed.emit(tid)

    # ---- 绘制 ----

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self._mode == "auto":
            p.setOpacity(0.55)         # 未生效：整板降透明度，但保持可点
        step_y = self.CHIP_H + self.GAP
        for i, (_tid, _name, c1, c2) in enumerate(COLOR_THEMES):
            row, col = divmod(i, self.COLS)
            x = col * (self.CHIP_W + self.GAP)
            y = row * step_y - (1 if i == self._hover else 0)   # 悬停浮起 1px
            grad = QLinearGradient(x, 0, x + self.CHIP_W, 0)
            grad.setColorAt(0.0, QColor(c1))
            grad.setColorAt(1.0, QColor(c2))
            path = QPainterPath()
            path.addRoundedRect(QRectF(x, y, self.CHIP_W, self.CHIP_H),
                                self.RADIUS, self.RADIUS)
            # 底：双色渐变 + 顶部受光带（同 UI 质感令牌「光从上方来」的假设）
            p.fillPath(path, grad)
            top = QLinearGradient(0, y, 0, y + self.CHIP_H * 0.5)
            top.setColorAt(0.0, QColor(255, 255, 255, 46))
            top.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillPath(path, top)
            # 1px 暗描边：色块在深色面板上才读得出边界
            p.setPen(QPen(QColor(0, 0, 0, 70), 1))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            # 按压反馈：整块压暗一档，读成「被按进去」（同质感令牌的交互态假设）
            if i == self._press:
                p.fillPath(path, QColor(0, 0, 0, 70))
            # 选中环：2px 白环（悬停时半透明预览）。auto（封面取色）模式下不画——
            # 此时没有任何主题在生效，画环反而让人误会「颜色来自这块色板」。
            if i == self._hover and self._cur != COLOR_THEMES[i][0]:
                ring = QPen(QColor(255, 255, 255, 110), 1.5)
                r = QRectF(x - 2.5, y - 2.5, self.CHIP_W + 5, self.CHIP_H + 5)
                p.setPen(ring)
                p.drawRoundedRect(r, self.RADIUS + 2.5, self.RADIUS + 2.5)
            elif self._mode == "fixed" and self._cur == COLOR_THEMES[i][0]:
                ring = QPen(QColor(UI_SWATCH_CHECK_RING), 2)
                r = QRectF(x - 2.5, y - 2.5, self.CHIP_W + 5, self.CHIP_H + 5)
                p.setPen(ring)
                p.drawRoundedRect(r, self.RADIUS + 2.5, self.RADIUS + 2.5)
        p.end()


class _WheelToScroll(QObject):
    """设置面板滚轮守卫：滚动页面时，数值控件不许抢走滚轮改值。

    Qt 的 QSlider / QComboBox 默认在滚轮落到自己身上时**直接改值并 accept
    事件**——用户想滚动设置页，指针滑过「字体」「透明度」等控件，字体和
    透明度就被悄悄改掉，页面还滚不动（2026-11-11 用户实测）。这里把这类
    控件的 Wheel 事件统一转交给滚动区域的垂直滚动条：QAbstractScrollArea
    内部本来就是把滚轮事件转给滚动条处理的，所以滚动手感与原生一致，
    且滑条/下拉框的值纹丝不动。想改值请拖动滑条或点开下拉框。

    ⚠️ 守卫对象只能是「会吞滚轮的输入控件」，别把 QScrollBar 也装进来：
       转发目标就是它，装上会自己转给自己死循环。
    ⚠️ 下拉框展开后的弹层是独立顶层窗口，滚轮事件不经过 combo，
       所以弹层里照常滚动选项列表，不受影响。
    """

    _GUARDED = (QSlider, QComboBox)

    def __init__(self, scroll: QScrollArea):
        super().__init__(scroll)
        self._scroll = scroll

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Wheel and isinstance(obj, self._GUARDED):
            sb = self._scroll.verticalScrollBar()
            # 事件对象里的 pos 是相对原控件的，QScrollBar::wheelEvent 只用
            # angleDelta/pixelDelta 计算步进，不看坐标，直接转发是安全的。
            before = sb.value()
            QApplication.sendEvent(sb, ev)
            # ⚠️ Qt 的 QScrollBar::wheelEvent **只认 angleDelta**：精确式触控板
            # 在部分驱动下只给 pixelDelta（angleDelta=0），转发过去会被整个吞掉，
            # 页面一动不动（2026-11-11 端到端实测：0/max=1518 仍停在 0）。
            # 兜底按像素补滚；若 Qt 已处理过（值变了）就不重复滚。
            if sb.value() == before and ev.pixelDelta().y():
                sb.setValue(before - ev.pixelDelta().y())
            return True
        return super().eventFilter(obj, ev)
