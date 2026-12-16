# -*- coding: utf-8 -*-
"""五种悬浮样式的 QPainter 绘制（``OverlayStylesMixin``）。

从 ``ui/overlay_paint.py`` 拆出（v2.1.4 结构重构第八刀）：玻璃 / 黑胶 /
iOS / Spotify / 原生五种样式的整体绘制，以及它们共用的光晕、进度条、
逐字卡拉OK、封面、等待态与控制条胶囊。

约束与 paint 层一致：只画，不写配置、不发网络请求；布局度量仍在
``overlay_paint``，这里只消费它算好的矩形与缓存。
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QLinearGradient,
                           QPainter, QPainterPath, QPen, QPixmap, QRadialGradient)

from ui import lyric_geometry as geo
from ui import tints
from ui.lyric_geometry import (  # noqa: F401
    COVER, COVER_N, DIM_BARE, DIM_CARD, FAN_R_FACTOR, FAN_R_MIN, GAP, GAP_N,
    HALO_BARE, HALO_CARD, IOS_COVER, IOS_GAP, IOS_RADIUS, KARAOKE_SOFT_EDGE,
    MARGIN, MARGIN_IOS, MARGIN_N, MARGIN_SP, MARGIN_V, PAD_L, PAD_R,
    PILL_RADIUS, SP_COVER, SP_GAP, SP_PAD_L, SP_PAD_R, SP_RADIUS,
    THEME_DROP_SHADOW, VINYL_DISC, VINYL_GAP, WAVE_AMP, _HALO_LAYER_CACHE,
    _HALO_PENS_CACHE, _smoothstep, char_transform, draw_lock_glyph, glyph_path,
    idle_texts, karaoke_color, text_path,
)


class OverlayStylesMixin:
    """五种样式的绘制。宿主需提供 ``self._theme`` / ``self.cover_pix`` / 行状态等实例属性。"""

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


    def _paint_glass_background(self, p: QPainter, pill, cov: float):
        """玻璃卡片的静态底：渐变卡面 + 描边 + 封面。

        这三样在播放中逐帧完全不变（封面有缩放缓存），却每帧都要重新
        铺一次渐变、描一次圆角、贴一次封面 —— 实测 overlay 绘制 5.6ms/帧，
        其中这一块占了相当一部分。抽出来单独画，便于整体缓存成 pixmap。
        """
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
        if self.show_cover:
            m = self._margin()
            self._paint_cover(p, m + self._px(PAD_L),
                              pill.y() + (pill.height() - cov) / 2 - 4, cov, 13)


    def _glass_bg_cached(self):
        """返回 (背景 pixmap, 当前卡片矩形)。尺寸/配色/封面/缩放变了才重画。"""
        pill = self._content_rect()
        cov = self._px(COVER)
        cover_key = 0
        if self.show_cover and self.cover_pix and not self.cover_pix.isNull():
            try:
                cover_key = int(self.cover_pix.cacheKey())
            except Exception:
                cover_key = id(self.cover_pix)
        try:
            dpr = max(1.0, float(self.devicePixelRatioF()))
        except Exception:
            dpr = 1.0
        key = (round(pill.x(), 1), round(pill.y(), 1),
               round(pill.width(), 1), round(pill.height(), 1),
               self.bg_color.rgba(), self.accent1.rgba(), self.accent2.rgba(),
               cover_key, int(bool(self.show_cover)),
               self.width(), self.height(), round(dpr, 2))
        cache = getattr(self, "_glass_bg_cache", None)
        if cache is not None and cache[0] == key:
            return cache[1], pill
        pm = QPixmap(int(round(self.width() * dpr)), int(round(self.height() * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        q = QPainter(pm)
        q.setRenderHint(QPainter.Antialiasing)
        q.setRenderHint(QPainter.SmoothPixmapTransform)
        try:
            self._paint_glass_background(q, pill, cov)
        finally:
            q.end()
        self._glass_bg_cache = (key, pm)
        return pm, pill


    def _paint_glass(self, p: QPainter):
        m = self._margin()
        # 卡面 / 描边 / 封面走整层缓存，逐帧只贴一张图（见 _glass_bg_cached）
        bg, pill = self._glass_bg_cached()
        p.drawPixmap(0, 0, bg)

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


    def _vinyl_base_cached(self, r: float):
        """黑胶盘体的静态部分（盘身 + 唱纹 + 反光 + 标签环 + 外缘高光）缓存成 pixmap。

        盘体每帧只有中心标签在转，其余 10 来个抗锯齿大圆（含一条渐变裁剪）
        逐帧重画纯属浪费 —— 黑胶样式实测 3.8ms/帧，是五种样式里最重的。
        """
        try:
            dpr = max(1.0, float(self.devicePixelRatioF()))
        except Exception:
            dpr = 1.0
        key = (round(r, 1), round(dpr, 2))
        cache = getattr(self, "_vinyl_base", None)
        if cache is not None and cache[0] == key:
            return cache[1]
        side = int(math.ceil(r * 2.0 * dpr)) + 4
        pm = QPixmap(side, side)
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        q = QPainter(pm)
        q.setRenderHint(QPainter.Antialiasing)
        q.translate(side / (2.0 * dpr), side / (2.0 * dpr))
        # 盘体
        q.setPen(Qt.NoPen)
        q.setBrush(tints.GLASS_PANEL_DEEP)
        q.drawEllipse(QPointF(0, 0), r, r)
        # 唱纹（同心细环）
        q.setPen(QPen(tints.white(13), 1))
        q.setBrush(Qt.NoBrush)
        for i in range(1, 7):
            rr = r * (0.50 + 0.08 * i)
            q.drawEllipse(QPointF(0, 0), rr, rr)
        # 固定光泽带（不随盘转，模拟环境反光）
        q.save()
        clip = QPainterPath()
        clip.addEllipse(QPointF(0, 0), r - 1, r - 1)
        q.setClipPath(clip)
        sheen = QLinearGradient(-r, -r, r, r)
        sheen.setColorAt(0.0, tints.white(0))
        sheen.setColorAt(0.42, tints.white(0))
        sheen.setColorAt(0.5, tints.white(34))
        sheen.setColorAt(0.58, tints.white(0))
        sheen.setColorAt(1.0, tints.white(0))
        q.setPen(Qt.NoPen)
        q.setBrush(QBrush(sheen))
        q.drawEllipse(QPointF(0, 0), r, r)
        q.restore()
        # 标签环 + 外缘高光（标签环要在封面标签之上，否则被盖住；外缘高光在盘边，
# 放静态层里没问题）
        q.setPen(QPen(tints.white(30), 1.2))
        q.setBrush(Qt.NoBrush)
        q.drawEllipse(QPointF(0, 0), r - 0.8, r - 0.8)
        q.end()
        self._vinyl_base = (key, pm)
        return pm


    def _draw_vinyl(self, p: QPainter, cx: float, cy: float, r: float):
        p.save()
        p.translate(cx, cy)
        # 盘体（含唱纹/反光/边环）走整层缓存，逐帧只贴一张图
        base = self._vinyl_base_cached(r)
        p.drawPixmap(QPointF(-base.width() / (2.0 * base.devicePixelRatio()),
                             -base.height() / (2.0 * base.devicePixelRatio())), base)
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
        # 标签外圈一道极细的亮环：压在封面上才看得出「唱片标签」的边界
        p.setPen(QPen(tints.white(26), 1))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0, 0), r * 0.36, r * 0.36)
        p.restore()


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


    def _adv_prefix(self, text: str, font: QFont):
        """整行逐字起点（相对行首的像素偏移），按 (文本, 字体) 缓存。

        旧代码在逐字循环里用 `fm.horizontalAdvance(text[:k])` 求每个字的起点：
        20 个字就是 20 次前缀测量、每次都要重新整形一遍前缀串（O(n²)），
        py-spy 里这一段常驻 paint 热榜。逐字宽度本来就不变，算一次累加即可。
        """
        key = (text, font.family(), font.pixelSize(), font.bold())
        cache = getattr(self, "_adv_prefix_cache", None)
        if cache is None:
            cache = self._adv_prefix_cache = {}
        hit = cache.get(key)
        if hit is not None:
            return hit
        fm = QFontMetrics(font)
        out = [0.0]
        for ch in text:
            out.append(out[-1] + fm.horizontalAdvance(ch))
        if len(cache) > 16:
            cache.clear()
        cache[key] = out
        return out


    def _mapped_glyph(self, font: QFont, ch: str, cx: float, y: float, ch_w: float,
                      dxc: float, dyc: float, deg: float, scal: float):
        """把字形轮廓映射到绝对坐标，结果按（字 + 量化变换）缓存。

        缓存键量化到 0.1px / 0.1° / 0.01 倍：亚像素差异肉眼看不出，却能让
        「唱完的字」在每帧之间稳定命中（默认样式里 dyc 只对当前字连续变化）。
        """
        key = (font.family(), font.pixelSize(), font.bold(), ch,
               round(cx, 1), round(y + dyc, 1), round(deg, 1), round(scal, 2))
        cache = getattr(self, "_glyph_map_cache", None)
        if cache is None:
            cache = self._glyph_map_cache = {}
        hit = cache.get(key)
        if hit is not None:
            return hit
        tr = char_transform(cx, y, ch_w, dxc, dyc, deg, scal)
        out = tr.map(glyph_path(font, ch))
        if len(cache) > 900:          # 换行/换样式后旧键自然失效，兜底防涨
            cache.clear()
        cache[key] = out
        return out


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
        prefix = self._adv_prefix(text, font)        # 逐字起点，缓存后不再 O(n²) 量文本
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
            cx = x + prefix[k]
            ch_w = prefix[k + 1] - prefix[k]
            g = self._accent_at((cx + ch_w / 2 - x) / line_w)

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
                d = (cx + ch_w / 2.0) - cxp
                phi = d / fan_r                        # 目标弧角（整扇展开时）
                tx = cxp + fan_r * math.sin(phi)
                ty = y + fan_r * (1.0 - math.cos(phi))
                dxc = f * (tx - cx - ch_w / 2.0)
                dyc = f * (ty - y)
                deg = math.degrees(f * phi)
            elif style == "typer":
                filled_e = 1.0 if prog > 0 else 0.0     # 硬切入字，不渐变

            # 正在唱的这一个字：沿字宽铺一条横向渐变，把"唱过/未唱"的边界铺软。
            # 原来整字一个平色，视线扫过去是"一格一格跳"；改成渐变后相邻字的渐变
            # 互相搭接，整行读起来是一道连续推进的波前（typer 走硬切，保持打字机感）。
            # 方向不能搞反：波前从字左往字右推进，所以**左端是已唱（t 大）、右端是未唱（t 小）**。
            if geo.KARAOKE_SOFT_EDGE and 0.0 < filled_e < 1.0:
                gr = QLinearGradient(cx, 0.0, cx + ch_w, 0.0)
                gr.setColorAt(0.0, karaoke_color(g, filled_e + 0.5, dim_alpha))
                gr.setColorAt(1.0, karaoke_color(g, filled_e - 0.5, dim_alpha))
                fill = QBrush(gr)
            else:
                fill = QBrush(karaoke_color(g, filled_e, dim_alpha))

            # 字形 path 从缓存取（归一化基线原点），按本字的动画变换映射到绝对
            # 坐标——不再每帧每字 addText 重建轮廓（py-spy 实测 paint 大头）。
            # 映射结果也缓存：默认样式下 19/20 个字的变换逐帧不变，旧代码每帧
            # 给每个字 map 一次 QPainterPath，纯属白分配。
            ch_abs = self._mapped_glyph(font, ch, cx, y, ch_w, dxc, dyc, deg, scal)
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


    def _waiting_text_rect(self, pill: QRectF) -> QRectF:
        """待机态文字区：与播放态共用同一套内边距，并避开左侧封面占位方块。

        2026-12-16 用户截图「显示异常」：待机文案原来 AlignCenter 直接居中在整条
        胶囊上，标题压到封面上、双语副标题两头被裁。胶囊宽度已由
        `_pill_size_core` 按文案实测（含封面位），这里只负责把文字摆到封面右侧；
        被窄屏夹宽时，副标题由绘制端省略号兜底。
        """
        m = self._margin()
        x0 = m + self._px(PAD_L)
        if self.show_cover:
            x0 += self._px(COVER) + self._px(GAP)
        x1 = pill.right() - self._px(PAD_R)
        return QRectF(x0, pill.y(), max(1.0, x1 - x0), pill.height())


    def _paint_waiting(self, p: QPainter, pill: QRectF):
        box = self._waiting_text_rect(pill)
        x0, bw = box.x(), box.width()
        # 纵向按两行字体度量居中（原先写死 10/-26、34/-6 只在 78 高下成立，
        # 字号放大 1.3× 后两行矩形互相压住）——封面中心在胶囊中心 -4，文字块跟着略上提。
        f_t = self._font_cur(self._px(22))
        f_s = self._font_reg(self._px(13))
        fm_t, fm_s = QFontMetrics(f_t), QFontMetrics(f_s)
        gap = self._px(2)
        y = pill.y() + (pill.height() - (fm_t.height() + gap + fm_s.height())) / 2 - self._px(2)
        p.setFont(f_t)
        p.setPen(tints.white(170))
        _wt, _ws = idle_texts()[:2]
        p.drawText(QRectF(x0, y, bw, fm_t.height()), Qt.AlignCenter, _wt)
        y += fm_t.height() + gap
        p.setFont(f_s)
        p.setPen(tints.white(95))
        # 宽度已按文案实测（见 _pill_size_core）；只有被窄屏夹宽时才需要省略号兜底
        _ws_draw = fm_s.elidedText(_ws, Qt.ElideRight, max(1, int(bw)))
        p.drawText(QRectF(x0, y, bw, fm_s.height()), Qt.AlignCenter, _ws_draw)
