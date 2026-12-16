# -*- coding: utf-8 -*-
"""胶囊尺寸与布局（``OverlayLayoutMixin``）。

从 ``ui/overlay_paint.py`` 拆出（v2.1.4 结构重构第九刀）：按样式的胶囊尺寸
推算（``_pill_size`` / ``_pill_size_core``）、重排入口（``_relayout`` 系列）、
控制条与内容的矩形、命中测试与格子切分。

约束：只算矩形，不画、不读配置、不发请求。度量与取词仍在 ``overlay_paint``，
绘制在 ``overlay_styles``；这里产出的矩形是两者共同消费的那份。
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize  # noqa: F401
from PySide6.QtGui import QFontMetrics  # noqa: F401

from i18n import _tr  # noqa: F401
from ui import lyric_geometry as geo  # noqa: F401
from ui.lyric_geometry import (  # noqa: F401
    COVER, COVER_N, DIM_BARE, DIM_CARD, FAN_R_FACTOR, FAN_R_MIN, GAP, GAP_N,
    HALO_BARE, HALO_CARD, IOS_COVER, IOS_GAP, IOS_RADIUS, KARAOKE_SOFT_EDGE,
    MARGIN, MARGIN_IOS, MARGIN_N, MARGIN_SP, MARGIN_V, PAD_L, PAD_R,
    PILL_RADIUS, SP_COVER, SP_GAP, SP_PAD_L, SP_PAD_R, SP_RADIUS,
    THEME_DROP_SHADOW, VINYL_DISC, VINYL_GAP, WAVE_AMP, _HALO_LAYER_CACHE,
    _HALO_PENS_CACHE, _smoothstep, char_transform, draw_lock_glyph, glyph_path,
    idle_texts, karaoke_color, text_path,
)


class OverlayLayoutMixin:
    """胶囊尺寸与布局。宿主需提供 ``self.style_mode`` / 行状态等实例属性。"""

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
            # glass 待机胶囊：宽度按待机文案实测，且给左侧封面占位方块留出位置。
            # 原来固定 _px(330) 宽、_paint_waiting 又在整条胶囊上 AlignCenter，
            # 7 字标题直接压到封面上、双语副标题两头被裁（2026-12-16 用户截图「显示异常」）。
            fm_c = QFontMetrics(self._font_cur(self._px(22)))
            fm_n = QFontMetrics(self._font_reg(self._px(13)))
            _it, _is = idle_texts()[:2]
            cov_gap = (self._px(COVER) + self._px(GAP)) if self.show_cover else 0
            text_w = max(fm_c.horizontalAdvance(_it), fm_n.horizontalAdvance(_is))
            w = 2 * m + self._px(PAD_L) + cov_gap + text_w + self._px(PAD_R)
            return w, self._px(78)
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
