# -*- coding: utf-8 -*-
"""「应用主题」分组（v3）：一行一个设置，控件贴住卡片右内边距。

2026-12-02 报障「又空白过宽了」：单行工具条里语言下拉右侧拖出一大块死白。
v3 改成与设置页一致的分组卡片后，不变量变成：
  · 三档窗宽下，分段 / 色卡 / 语言下拉的右缘都落在卡片右内边距（误差 ≤ 2px）；
  · 分段控件不随卡片变宽（钉在 sizeHint）；
  · 三行互不重叠，语言下拉始终在卡片内。
"""
import pytest

from PySide6.QtWidgets import QApplication, QComboBox, QFrame


class _StubOverlay:
    def __init__(self):
        self.cfg = {"ui_lang": "auto", "appearance": "light", "theme_id": "ink"}
        self.theme_manager = None

    def set_ui_lang(self, code):
        self.cfg["ui_lang"] = code


@pytest.fixture(scope="module")
def bar():
    app = QApplication.instance() or QApplication([])
    import lyrics_view
    widget = lyrics_view.AppearanceSection(_StubOverlay(), lambda s: s)
    widget.show()
    app.processEvents()
    yield widget
    widget.hide()
    widget.deleteLater()


def _right_edge(widget, ancestor):
    """widget 右缘在 ancestor 坐标系里的位置。"""
    pos = widget.mapTo(ancestor, widget.rect().topRight())
    return pos.x()


def _card(bar):
    return bar.findChild(QFrame, "appearanceCard")


@pytest.mark.parametrize("width", [640, 880, 1200])
def test_controls_hug_card_right_edge(bar, width):
    bar.resize(width, bar.sizeHint().height())
    QApplication.processEvents()
    card = _card(bar)
    inner = card.width() - card.layout().contentsMargins().right()
    combo = bar.findChild(QComboBox)
    seg = bar.findChild(QFrame, "segTrack")
    swatch = list(bar.swatch_buttons.values())[-1]
    assert abs(_right_edge(combo, card) - inner) <= 2, (width, _right_edge(combo, card), inner)
    assert abs(_right_edge(seg, card) - inner) <= 2, (width, _right_edge(seg, card), inner)
    assert abs(_right_edge(swatch, card) - inner) <= 2, (width, _right_edge(swatch, card), inner)


def test_rows_do_not_overlap(bar):
    bar.resize(880, bar.sizeHint().height())
    QApplication.processEvents()
    combo = bar.findChild(QComboBox)
    seg = bar.findChild(QFrame, "segTrack")
    swatch = list(bar.swatch_buttons.values())[-1]
    # 三个控件分属不同的行容器，统一换算到 bar 坐标系再比较纵向顺序
    ys = [w.mapTo(bar, w.rect().topLeft()).y() for w in (seg, swatch, combo)]
    assert ys[0] < ys[1] < ys[2], (seg.y(), swatch.y(), combo.y(), ys)
    assert _right_edge(combo, bar) < bar.width(), (_right_edge(combo, bar), bar.width())


def test_seg_track_does_not_grow(bar):
    """分段控件是 QFrame（默认 Preferred），会跟着卡片长，把同行控件顶出卡片。

    2026-12-02 实拍：306 → 455。宽度必须钉在 sizeHint 附近。
    """
    seg = bar.findChild(QFrame, "segTrack")
    widths = []
    for width in (640, 880, 1200):
        bar.resize(width, bar.sizeHint().height())
        QApplication.processEvents()
        widths.append(seg.width())
    assert max(widths) - min(widths) <= 2, widths
    assert widths[0] <= seg.sizeHint().width() + 2, (widths[0], seg.sizeHint().width())


def test_row_titles_are_translatable(bar):
    bar.retranslate()
    titles = [bar.mode_row._label.text(), bar.swatch_row._label.text(),
              bar.lang_row._label.text()]
    assert titles == ["深浅模式", "应用配色", "语言"], titles
