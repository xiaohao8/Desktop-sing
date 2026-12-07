"""量 draw_media_glyph 各字形的真实墨迹比例（墨迹高度 / 传入方框边长）。

尺寸推算要按比例反推方框，否则 prev/next 这类窄字形会画小一号。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.chrome import draw_media_glyph  # noqa: E402

BOX = 60


def ink(img):
    x0, y0, x1, y1 = img.width(), img.height(), -1, -1
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            if c.alpha() > 24 and c.lightness() > 150:
                x0, y0 = min(x0, x), min(y0, y)
                x1, y1 = max(x1, x), max(y1, y)
    if x1 < 0:
        return None
    return x0, y0, x1 - x0 + 1, y1 - y0 + 1


def main():
    app = QApplication.instance() or QApplication([])
    for kind in ("play", "pause", "prev", "next", "gear", "search",
                 "saver", "refresh", "report", "settings", "expand"):
        img = QImage(BOX, BOX, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        draw_media_glyph(p, kind, QRectF(0, 0, BOX, BOX), QColor("#ffffff"))
        p.end()
        b = ink(img)
        if b is None:
            print("%-9s (无墨迹)" % kind)
            continue
        x, y, w, h = b
        print("%-9s 高比 %.2f 宽比 %.2f 偏移(%+.1f,%+.1f)"
              % (kind, h / float(BOX), w / float(BOX),
                 x + w / 2.0 - BOX / 2.0, y + h / 2.0 - BOX / 2.0))
    del app


if __name__ == "__main__":
    main()
