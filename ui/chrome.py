# -*- coding: utf-8 -*-
"""窗口级 UI 构件：图标/菜单皮肤/消息框/设置卡片行。"""
import os
import sys

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QBrush, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath,
    QPen, QPixmap, QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFrame, QLabel, QMenu, QMessageBox,
    QPushButton, QSizePolicy, QVBoxLayout, QHBoxLayout, QWidget,
)

import ui_theme
from app.env import APP_DIR, CFG_DIR
from lyrics import DEFAULT_ACCENT1, DEFAULT_ACCENT2
from ui import tints


def make_app_icon() -> QIcon:
    """应用图标：优先用打包自带的 icon.png（品牌图），缺失时回退程序绘制。

    icon.png 与 icon.ico 同源：源码目录放一份（打包时 --add-data 进 exe），
    运行时从程序目录（onedir）或解包目录（onefile 的 sys._MEIPASS）找。
    """
    for base in (getattr(sys, "_MEIPASS", ""), APP_DIR):
        if not base:
            continue
        cand = os.path.join(base, "icon.png")
        if os.path.isfile(cand):
            ic = QIcon(cand)
            if not ic.isNull():
                return ic
    return _make_app_icon_drawn()


def _make_app_icon_drawn() -> QIcon:
    """回退：渐变圆角方块 + 音符"""
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    grad = QLinearGradient(0, 0, 64, 64)
    grad.setColorAt(0, DEFAULT_ACCENT1)
    grad.setColorAt(1, DEFAULT_ACCENT2)
    p.setBrush(QBrush(grad))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(4, 4, 56, 56, 16, 16)
    p.setPen(QPen(tints.CHROME_STROKE))
    f = QFont("Noto Sans SC")
    f.setPixelSize(34)
    f.setBold(True)
    p.setFont(f)
    p.drawText(pix.rect(), Qt.AlignCenter, "♪")
    p.end()
    return QIcon(pix)


def _round_tri(cx, cy, u: float, hw: float, direction: int) -> QPainterPath:
    """三角路径：u = 半高，hw = 半宽，direction=1 向右 / -1 向左

    尖角不手算贝塞尔 —— 调用方用「同色圆角描边 + fillPath」给它做视觉倒角，
    圆头描边天然把三个尖角磨圆，比逐点算圆弧简单且更均匀。
    """
    path = QPainterPath()
    dx = direction * hw
    path.moveTo(cx - dx, cy - u)
    path.lineTo(cx + dx, cy)
    path.lineTo(cx - dx, cy + u)
    path.closeSubpath()
    return path


def draw_media_glyph(p: QPainter, kind: str, r: QRectF, color: QColor):
    """矢量绘制媒体控制图标（圆角现代风）

    不依赖任何 emoji / 符号字体，避免在缺字型的机器上变成方框。
    prev/next 用「圆角三角 + 圆头竖条」的现代播放器语汇，play 用单圆角三角，
    pause 用两根圆头竖条，gear 用细描边齿轮（有内孔，不做「黑饼」）。
    """
    p.save()
    if kind == "settings":       # 导航项传 "settings"，齿轮就是它的字形
        kind = "gear"
    cx, cy = r.center().x(), r.center().y()
    u = r.height() * 0.28
    col = QColor(color)
    p.setPen(Qt.NoPen)
    p.setBrush(col)

    def filled(path):
        # 同色圆角描边 = 给三角形倒角，视觉更现代、不扎眼
        p.strokePath(path, QPen(col, u * 0.34, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.fillPath(path, col)

    if kind == "play":
        # 向右三角的视觉重心偏左，向右让 0.10u 读起来才是居中（实测偏移 -2px → +1px）。
        filled(_round_tri(cx + u * 0.10, cy, u * 0.94, u * 0.66, 1))
    elif kind == "pause":
        bw, gap = u * 0.46, u * 0.30
        for x in (cx - gap - bw, cx + gap):          # 两竖条左右对称
            p.drawRoundedRect(QRectF(x, cy - u, bw, 2 * u), bw / 2, bw / 2)
    elif kind == "prev":
        # 左端圆头竖条 + 向左三角（现代播放器语汇：跳到开头）
        p.drawRoundedRect(QRectF(cx - u * 0.82, cy - u * 0.82, u * 0.32, u * 1.64),
                          u * 0.16, u * 0.16)
        filled(_round_tri(cx + u * 0.07, cy, u * 0.74, u * 0.49, -1))
    elif kind == "next":
        p.drawRoundedRect(QRectF(cx + u * 0.50, cy - u * 0.82, u * 0.32, u * 1.64),
                          u * 0.16, u * 0.16)
        filled(_round_tri(cx - u * 0.07, cy, u * 0.74, u * 0.49, 1))
    elif kind == "gear":
        # 圆头齿 + 描边外环 + 挖孔：整体是「线面结合」的现代设置图标
        p.save()
        p.translate(cx, cy)
        for i in range(6):
            p.save()
            p.rotate(i * 60.0)
            p.drawRoundedRect(QRectF(-u * 0.17, -u * 1.30, u * 0.34, u * 0.50),
                              u * 0.17, u * 0.17)
            p.restore()
        p.setPen(QPen(col, max(1.0, u * 0.22)))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0, 0), u * 0.92, u * 0.92)
        p.setPen(QPen(col, max(1.0, u * 0.20)))
        p.drawEllipse(QPointF(0, 0), u * 0.34, u * 0.34)
        p.restore()
    elif kind == "search":        # 放大镜：圆环 + 右下斜柄
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(col, u * 0.34, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawEllipse(QPointF(cx - u * 0.14, cy - u * 0.14), u * 0.58, u * 0.58)
        p.drawLine(QPointF(cx + u * 0.30, cy + u * 0.30),
                   QPointF(cx + u * 0.90, cy + u * 0.90))
        p.setPen(Qt.NoPen)
    elif kind == "report":     # 柱状图：三根圆头柱，底部对齐（听歌报告）
        bw = u * 0.44
        gap = u * 0.18
        x = cx - u * 0.84
        base_y = cy + u * 1.10
        for hgt in (1.0, 1.6, 2.2):
            p.drawRoundedRect(QRectF(x, base_y - u * hgt, bw, u * hgt),
                              bw / 2.0, bw / 2.0)
            x += bw + gap
    elif kind == "profile":    # 我的：圆头 + 肩部圆弧
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(col, max(1.2, u * 0.24), Qt.SolidLine, Qt.RoundCap))
        p.drawEllipse(QPointF(cx, cy - u * 0.45), u * 0.52, u * 0.52)
        p.drawArc(QRectF(cx - u * 0.95, cy + u * 0.05, u * 1.90, u * 1.55),
                  0, 180 * 16)
        p.setPen(Qt.NoPen)
    elif kind == "library":    # 音乐库：三张叠放的唱片卡
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(col, max(1.1, u * 0.20), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        for offset in (0.0, 0.22, 0.44):
            p.drawRoundedRect(
                QRectF(cx - u * 0.82 + offset * u, cy - u * 0.92 + offset * u * 0.36,
                       u * 1.30, u * 1.02),
                u * 0.18, u * 0.18)
    elif kind == "queue":      # 播放队列：三横线 + 小播放三角
        p.setPen(QPen(col, max(1.2, u * 0.22), Qt.SolidLine, Qt.RoundCap))
        for i in range(3):
            y = cy - u * 0.75 + i * u * 0.62
            p.drawLine(QPointF(cx - u * 0.95, y), QPointF(cx + u * 0.30, y))
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        filled(_round_tri(cx + u * 0.72, cy + u * 0.10, u * 0.36, u * 0.26, 1))
    elif kind == "expand":     # 沉浸：四个角的框角。画成叉会被读成「关闭」(实测)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(col, max(1.2, u * 0.24), Qt.SolidLine, Qt.RoundCap))
        arm = u * 0.62
        for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            x, y = cx + sx * u * 0.95, cy + sy * u * 0.95
            p.drawLine(QPointF(x, y), QPointF(x - sx * arm, y))
            p.drawLine(QPointF(x, y), QPointF(x, y - sy * arm))
        p.setPen(Qt.NoPen)
    elif kind == "saver":      # 氛围屏保：月亮 + 一点点星
        p.translate(cx, cy)
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        moon = QPainterPath()
        moon.addEllipse(QPointF(-u * 0.10, 0), u * 0.92, u * 0.92)
        cut = QPainterPath()
        cut.addEllipse(QPointF(u * 0.30, -u * 0.16), u * 0.82, u * 0.82)
        p.fillPath(moon.subtracted(cut), col)
        for (sx, sy, sr) in ((u * 1.05, -u * 0.75, u * 0.13),
                             (u * 1.25, u * 0.22, u * 0.09)):
            p.drawEllipse(QPointF(sx, sy), sr, sr)
    elif kind == "refresh":    # 环形箭头：缺口圆环 + 端点小三角（重新获取 / 刷新）
        p.setPen(QPen(col, max(1.4, u * 0.26), Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(cx - u * 0.80, cy - u * 0.80, u * 1.60, u * 1.60),
                  70 * 16, 268 * 16)
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        tri = QPainterPath()
        tri.moveTo(-u * 0.34, -u * 0.30)
        tri.lineTo(u * 0.34, 0.0)
        tri.lineTo(-u * 0.34, u * 0.30)
        tri.closeSubpath()
        p.save()
        p.translate(cx + u * 0.70, cy - u * 0.36)
        p.rotate(38)
        filled(tri)
        p.restore()
    elif kind == "locate":     # 定位准星：圆环 + 四向短刻度 + 圆心点
        p.setPen(QPen(col, max(1.3, u * 0.22), Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(cx, cy), u * 0.62, u * 0.62)
        for dx, dy in ((0.0, -1.0), (0.0, 1.0), (-1.0, 0.0), (1.0, 0.0)):
            p.drawLine(QPointF(cx + dx * u * 0.86, cy + dy * u * 0.86),
                       QPointF(cx + dx * u * 1.16, cy + dy * u * 1.16))
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawEllipse(QPointF(cx, cy), u * 0.20, u * 0.20)
    elif kind == "quit":       # 电源符号：顶部留缺口的圆环 + 中间竖条
        p.setPen(QPen(col, max(1.4, u * 0.26), Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(cx - u * 0.84, cy - u * 0.84, u * 1.68, u * 1.68),
                  125 * 16, 290 * 16)
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawRoundedRect(QRectF(cx - u * 0.15, cy - u * 1.14, u * 0.30, u * 1.20),
                          u * 0.15, u * 0.15)
    p.restore()


def menu_qss(accent: QColor, theme=None) -> str:
    """托盘 / 右键菜单的现代深色皮肤（跟随封面主色）

    有几样必须显式写出来，缺一个就会退化：
      · **font-family** —— 菜单是顶层弹出窗口，**不会**继承设置面板的 QSS 字体。
        不写就落到 Qt 默认字体上，既不跟面板一致，也不跟用户选的字号走。
      · **子菜单箭头** —— 只给 `width` 不给 `image` 时 Qt 会退回系统原生小三角，
        跟下拉框那边的自制 chevron 对不上风格，所以统一换图。
      · **勾选标记** —— 「主色圆角块 + 白色对勾」两层叠，比纯色块更容易读出"已选中"。
      · **border-radius** —— 圆角需要弹出窗口是半透明的，QMenu 挂上样式表后 Qt 会处理。
    """
    if theme is not None:
        try:
            from ui_theme import build_qss
            a = theme.accent_fill
            arrow = ui_icon_url("menu_arrow")
            check = ui_icon_url("menu_check")
            arrow_rule = ("QMenu::right-arrow { image: url(%s); width: 12px; height: 12px; }" % arrow) \
                if arrow else "QMenu::right-arrow { width: 12px; }"
            check_rule = ("QMenu::indicator:checked { background: %s; border-radius: 4px;\n"
                          "                                  image: url(%s); }" % (a, check)) \
                if check else "QMenu::indicator:checked { background: %s; border-radius: 4px; }" % a
            base = build_qss(theme, "overlay")
            return base + "\n" + arrow_rule + "\n" + check_rule
        except Exception:
            pass
    a = accent.name()
    arrow = ui_icon_url("menu_arrow")
    check = ui_icon_url("menu_check")

    arrow_rule = ("QMenu::right-arrow { image: url(%s); width: 12px; height: 12px; }" % arrow) \
        if arrow else "QMenu::right-arrow { width: 12px; }"
    check_rule = ("QMenu::indicator:checked { background: __A__; border-radius: 4px;\n"
                  "                                  image: url(%s); }" % check) \
        if check else "QMenu::indicator:checked { background: __A__; border-radius: 4px; }"

    qss = """
    QMenu { background: __MENU_BG__; color: __MENU_TEXT__;
            font-family: "Noto Sans SC"; font-size: 13px;
            border: 1px solid rgba(255,255,255,26); border-radius: 10px;
            padding: 6px; }
    QMenu::item { padding: 7px 30px 7px 26px; border-radius: 7px; }
    QMenu::item:selected { background: __A__; color: __MENU_ON_ACCENT__; }
    QMenu::item:disabled { color: __MENU_DISABLED__; }
    QMenu::separator { height: 1px; background: rgba(255,255,255,22); margin: 6px 10px; }
    QMenu::indicator { width: 14px; height: 14px; margin-left: 7px; }
    __CHECK__
    __ARROW__
    """
    return (qss.replace("__CHECK__", check_rule)
               .replace("__ARROW__", arrow_rule)
               .replace("__A__", a)
               .replace("__MENU_BG__", ui_theme.MENU_BG)
               .replace("__MENU_TEXT__", ui_theme.MENU_TEXT)
               .replace("__MENU_ON_ACCENT__", ui_theme.MENU_ON_ACCENT)
               .replace("__MENU_DISABLED__", ui_theme.MENU_DISABLED))


def make_media_icon(kind: str, color: QColor = None, size: int = 18) -> QIcon:
    """把矢量图标包装成 QIcon（面板按钮用），同样不依赖字体"""
    ss = size * 2
    pm = QPixmap(ss, ss)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    draw_media_glyph(p, kind, QRectF(0, 0, ss, ss),
                     color or tints.CHROME_INK)
    p.end()
    return QIcon(pm)


def theme_menu_icon(c1: str, c2: str, size: int = 16) -> QIcon:
    """配色主题的托盘菜单图标：该主题的双色渐变小圆角块（所见即所选）"""
    ss = size * 2
    pm = QPixmap(ss, ss)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    grad = QLinearGradient(0, 0, ss, ss)
    grad.setColorAt(0.0, QColor(c1))
    grad.setColorAt(1.0, QColor(c2))
    p.setPen(QPen(tints.black(80), 1))
    p.setBrush(grad)
    p.drawRoundedRect(QRectF(1, 1, ss - 2, ss - 2), 5, 5)
    p.end()
    return QIcon(pm)


def make_menu_icon(kind: str, size: int = 16,
                   color: QColor = None, sel_color: QColor = None) -> QIcon:
    """菜单项图标：普通态浅灰、选中态深色（选中行是主色填充，浅灰图标会糊在一起）。

    Qt 的 QMenu 在行动态高亮时会切到 `QIcon::Selected` 模式取图，所以这里把两张
    不同颜色的位图分别挂到 Normal / Selected / Active 三种模式下——
    一个 QIcon 就能同时满足"未选中浅灰、选中深色"两种底。
    """
    col = color or tints.CHROME_INK_SEL
    sel = sel_color or tints.CHROME_INK_SEL_DARK
    ic = QIcon()
    for mode, c in ((QIcon.Normal, col), (QIcon.Active, col), (QIcon.Selected, sel)):
        ss = size * 2
        pm = QPixmap(ss, ss)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        draw_media_glyph(p, kind, QRectF(0, 0, ss, ss), c)
        p.end()
        ic.addPixmap(pm, mode, QIcon.Off)
    return ic


def make_play_icon(bg: QColor = None, glyph: str = "play",
                   color: QColor = None, size: int = 26) -> QIcon:
    """实心主色圆底 + 白色三角/双竖条的播放按钮图标（面板主按钮用）

    注意：颜色分工是「圆底 = bg 主色，图形 = color 白色」，
    不要图省事把主色传成图形色，否则会变成同色叠同色、什么都看不见。
    """
    ss = size * 2
    pm = QPixmap(ss, ss)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(bg or QColor(DEFAULT_ACCENT1))
    p.drawEllipse(QPointF(ss / 2, ss / 2), ss * 0.46, ss * 0.46)
    draw_media_glyph(p, glyph, QRectF(ss * 0.15, ss * 0.15, ss * 0.70, ss * 0.70),
                     color or tints.white(250))
    p.end()
    return QIcon(pm)


def _ui_glyph_url(name: str, draw) -> str:
    """把一张矢量小图画成 PNG 落到配置目录，返回可直接写进 QSS 的路径（正斜杠）。

    Qt 的 QSS **不支持**任何 CSS 图形写法（border 三角形那套写了不报错，但渲染成一个小
    方块），只认 `image: url(...)` 这种真实图片。所以所有 QSS 小图标都得先画成文件。
    文件已存在就直接复用，不重复写盘；写不出来返回 ""，调用方回退成不画图标。
    """
    path = os.path.join(CFG_DIR, name + ".png")
    if not os.path.exists(path):
        try:
            os.makedirs(CFG_DIR, exist_ok=True)
            ss = 24
            pm = QPixmap(ss, ss)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            draw(p, ss)
            p.end()
            pm.save(path, "PNG")
        except OSError:
            return ""
    return path.replace("\\", "/")


def _draw_chevron(p: QPainter, ss: int, down: bool = True, color: str = "ui_theme.DRAW_ICON_MUTED"):
    """两笔连成一个 chevron（不引 QPolygonF，少一个依赖）"""
    pen = QPen(QColor(color), 2.4)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    if down:
        p.drawLine(QPointF(6.5, 9.5), QPointF(12.0, 15.0))
        p.drawLine(QPointF(12.0, 15.0), QPointF(17.5, 9.5))
    else:                                   # 指向右侧（子菜单箭头）
        p.drawLine(QPointF(9.5, 6.5), QPointF(15.0, 12.0))
        p.drawLine(QPointF(15.0, 12.0), QPointF(9.5, 17.5))


def _draw_check(p: QPainter, ss: int, color: str = "__DRAW_ICON_WHITE__"):
    """白色对勾——QSS 里叠在主色圆角块上，两层一起读出「已选中」"""
    pen = QPen(QColor(color), 3.0)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.drawLine(QPointF(5.5, 12.6), QPointF(9.8, 17.0))
    p.drawLine(QPointF(9.8, 17.0), QPointF(18.5, 7.4))


def ui_icon_url(kind: str) -> str:
    """按用途取一张已落盘的 QSS 小图标

    kind: combo_arrow（下拉框箭头）/ menu_arrow（子菜单箭头）/ menu_check（勾选标记）
    """
    if kind == "combo_arrow":
        return _ui_glyph_url("chevron_down", lambda p, s: _draw_chevron(p, s, down=True))
    if kind == "menu_arrow":
        return _ui_glyph_url("chevron_right", lambda p, s: _draw_chevron(p, s, down=False))
    if kind == "menu_check":
        return _ui_glyph_url("check_white", _draw_check)
    return ""


def combo_arrow_url() -> str:
    """下拉箭头小图路径（薄封装，保留旧调用点）"""
    return ui_icon_url("combo_arrow")


def round_pixmap(pm: QPixmap, radius: float) -> QPixmap:
    """按圆角裁一张 pixmap。

    需要这个是因为：QLabel 上的 `border-radius` 只圆它自己的背景，**不会裁**作为
    内容画进去的 pixmap。屏保缩略图就是这样——底下是圆角、上面的 pixmap 四角仍是方的，
    看起来像"圆角框里塞了张方图"。圆角必须画在 pixmap 本身上。
    """
    out = QPixmap(pm.size())
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, pm.width(), pm.height()), radius, radius)
    p.setClipPath(path)
    p.drawPixmap(0, 0, pm)
    p.end()
    return out


def fix_combo_popup(combo: QComboBox):
    """修掉下拉弹层外面那圈白色边框。

    `QComboBox QAbstractItemView` 只能美化**内层列表视图**。弹层真正的窗口是 Qt 私有的
    `QComboBoxPrivateContainer`（QFrame 子类），它不在样式表的常规可选中范围内，会照默认
    调色板画出浅色底 + 灰边框——于是深色列表被套了一圈 1~4px 白边，圆角也白做了。

    实测三种写法：
      · 裸声明（`background: transparent; border: none;`）→ 白边没了，但会连带作用到
        内层视图，把背景色也改掉；
      · `.QFrame { ... }` → **匹配不到**（Qt 的 `.XXX` 只匹配精确类，不含子类）；
      · `QComboBoxPrivateContainer { ... }` → 只打容器，白边消失且内层保持原样。用这个。
    """
    try:
        view = combo.view()
        pop = view.window() if view is not None else None
        if pop is not None and pop is not combo:
            pop.setStyleSheet(
                "QComboBoxPrivateContainer { background: transparent; border: none; }")
    except Exception:
        pass


_MSGBOX_LABELS = {
    "zh-CN": {QMessageBox.Ok: "知道了", QMessageBox.Yes: "确定",
              QMessageBox.Cancel: "取消", QMessageBox.No: "不了"},
    "zh-TW": {QMessageBox.Ok: "知道了", QMessageBox.Yes: "確定",
              QMessageBox.Cancel: "取消", QMessageBox.No: "不了"},
}


def _localize_buttons(box: QMessageBox):
    """把 Qt 自带的 OK/Yes/Cancel 换成中文口语。

    Qt 默认按钮文字走 qtbase 翻译包，打包版没有它，于是中文界面里会冒出
    「OK」「Yes」；深浅两套皮肤都统一在这里收口。
    """
    try:
        from i18n import ui_lang
        labels = _MSGBOX_LABELS.get(ui_lang())
    except Exception:
        labels = _MSGBOX_LABELS["zh-CN"]
    if not labels:
        return
    for std, label in labels.items():
        btn = box.button(std)
        if btn is not None:
            btn.setText(label)


class _LocalizedBox(QMessageBox):
    """弹出时再给标准按钮换中文：默认的 Ok 按钮是 show 时才建的，
    构造期 ``button(Ok)`` 还是 None。"""

    def showEvent(self, event):
        _localize_buttons(self)
        super().showEvent(event)


def build_message_box(parent, title: str, text: str, informative: str = "",
                      accent: QColor = None, warning: bool = False,
                      theme=None) -> QMessageBox:
    """构造（但不弹出）一个深色皮肤的 QMessageBox。

    与 `styled_message` 拆开是为了**可测/可截图**：`exec()` 会阻塞，测试没法驱动。

    用不着 `QMessageBox.about()` / `.warning()` —— 那些**静态方法**新起的是系统原生
    对话框，既不继承设置面板的样式表、也不继承菜单皮肤，整个应用就剩它们是白底。
    """
    if theme is None and parent is not None:
        # 主题可能挂在父级窗口（ov）或它自己的 theme_manager 上，逐级找一遍；
        # 找不到就退回旧皮肤会立刻掉回系统原生框（白底蓝键），所以多探两层。
        for node in (parent, getattr(parent, "ov", None),
                     getattr(parent, "_theme_manager", None),
                     getattr(getattr(parent, "ov", None), "theme_manager", None)):
            if node is None:
                continue
            for attr in ("_current_theme", "current"):
                getter = getattr(node, attr, None)
                if callable(getter):
                    try:
                        theme = getter()
                    except Exception:
                        theme = None
                    if theme is not None:
                        break
            if theme is not None:
                break
    if theme is not None:
        try:
            from ui_theme import build_qss
            box = _LocalizedBox(parent)
            box.setWindowTitle(title)
            box.setText(text)
            if informative:
                box.setInformativeText(informative)
            # 系统图标（蓝色圆 i / 黄色三角）是 OS 调色板画的，深色下很跳；
            # 标题与正文已经说清楚了，这里不再戴一枚外来图标。
            box.setIcon(QMessageBox.NoIcon)
            box.setStyleSheet(build_qss(theme, "overlay"))
            return box
        except Exception:
            pass
    a = (accent or QColor(DEFAULT_ACCENT1)).name()
    box = _LocalizedBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    if informative:
        box.setInformativeText(informative)
    box.setIcon(QMessageBox.Warning if warning else QMessageBox.Information)
    box.setStyleSheet("""
    QMessageBox { background: __MENU_BG__; }
    QMessageBox QLabel { color: __MENU_TEXT__; font-family: "Noto Sans SC"; font-size: 13px; }
    QMessageBox QLabel#qt_msgbox_informativelabel { color: __MSGBOX_HINT__; font-size: 12px; }
    QMessageBox QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                         stop:0 rgba(255,255,255,16), stop:1 rgba(255,255,255,6));
                              color: __MENU_TEXT__;
                              border: 1px solid rgba(255,255,255,20);
                              border-top-color: rgba(255,255,255,40);
                              border-radius: 12px; padding: 6px 18px; min-width: 60px; }
    QMessageBox QPushButton:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                               stop:0 rgba(255,255,255,28), stop:1 rgba(255,255,255,10));
                                   border-color: rgba(255,255,255,34);
                                   border-top-color: rgba(255,255,255,60); color: __DRAW_ICON_WHITE__; }
    QMessageBox QPushButton:default { background: __A__; color: __MENU_ON_ACCENT__;
                                      border: 1px solid rgba(255,255,255,46); font-weight: 700; }
    QMessageBox QPushButton:default:hover { background: __DRAW_ICON_WHITE__; }
    """.replace("__A__", a)
       .replace("__MENU_BG__", ui_theme.MENU_BG)
       .replace("__MENU_TEXT__", ui_theme.MENU_TEXT)
       .replace("__MENU_ON_ACCENT__", ui_theme.MENU_ON_ACCENT)
       .replace("__MSGBOX_HINT__", ui_theme.MSGBOX_HINT)
       .replace("__DRAW_ICON_WHITE__", ui_theme.DRAW_ICON_WHITE))
    return box


def styled_message(parent, title: str, text: str, informative: str = "",
                   accent: QColor = None, warning: bool = False):
    """深色皮肤的模态对话框（见 build_message_box）"""
    build_message_box(parent, title, text, informative, accent, warning).exec()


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


def make_card(title: str, parent=None, hint: str = ""):
    """设置分组（v4 编辑排版）：小标题 + 发丝线分组，不再画卡片底。

    与 LyricDeck 设置页对齐：分组标题自带留白，行与行之间只隔一条 1px
    发丝线，整页没有「一张纸片套一张纸片」。返回 (section, body_layout)。
    """
    section = QWidget(parent)
    section.setObjectName("section")
    sv = QVBoxLayout(section)
    sv.setContentsMargins(0, 10, 0, 6)
    sv.setSpacing(8)
    lb = QLabel(title)
    lb.setObjectName("cardtitle")
    sv.addWidget(lb)
    if hint:
        sh = QLabel(hint)
        sh.setObjectName("cardhint")
        sh.setWordWrap(True)
        sv.addWidget(sh)
        sv.setSpacing(4)
    from ui.leibox_widgets import GlassCard
    card = GlassCard(section, flat=True)
    card.setObjectName("card")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)
    sv.addWidget(card)
    return section, lay


def make_row(label: str, *widgets: QWidget, hint: str = "", expand: bool = False):
    """一行设置：左列「标题 + 说明小字」，右列控件；整行最小高 44px。

    v3 起提示文字放在标题**下方**而不是控件左边：放在左边时，一行里出现
    两个字号、两个灰度，读起来像把说明塞进了标签。expand=True 时控件
    占满标题右侧的剩余宽度（分段选择器 / 输入框），四语言长标签都放得下。
    """
    row = QFrame()
    row.setObjectName("setrow")
    row.setMinimumHeight(58)
    row.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
    h = QHBoxLayout(row)
    h.setContentsMargins(0, 11, 0, 11)
    h.setSpacing(24)
    text_col = QWidget()
    tv = QVBoxLayout(text_col)
    tv.setContentsMargins(0, 0, 0, 0)
    tv.setSpacing(3)
    lb = QLabel(label)
    lb.setObjectName("rowlabel")
    lb.setMinimumWidth(150)
    tv.addWidget(lb)
    hint_label = None
    if hint:
        tip = QLabel(hint)
        tip.setObjectName("rowhint")
        tip.setWordWrap(True)
        tip.setMinimumWidth(0)
        tip.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        tv.addWidget(tip)
        hint_label = tip
    row._label = lb
    row._hint_label = hint_label
    h.addWidget(text_col, 0 if expand else 1)
    if not expand:
        h.addStretch(1)
    for w in widgets:
        if not w.accessibleName():
            w.setAccessibleName(label)
        if hint and not w.accessibleDescription():
            w.setAccessibleDescription(hint)
        if w.focusPolicy() & Qt.TabFocus:
            lb.setBuddy(w)
        h.addWidget(w, 1 if expand else 0, Qt.AlignVCenter)
    return row

