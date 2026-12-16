# -*- coding: utf-8 -*-
"""悬浮歌词条的绘制层（``OverlayPaintMixin``）。

从 ``lyrics_overlay.py`` 整体搬出（v2.1.4 结构重构第二刀）：字号与度量、
取词与字形/光晕缓存、``paintEvent`` 分发。

约束：
* 只画，不写配置、不发网络请求——settings / lyrics / session 三块各自负责自己那份；
* 不 import ``lyrics_overlay``，常量与字形缓存统一从 ``ui.lyric_geometry`` 取，
  保证入口、绘制层之间的导入方向永远单向；
* 胶囊布局在 ``overlay_layout``、五种样式在 ``overlay_styles``，这里只管
  「拿什么词、用多大字、异常兜底」。
"""

from __future__ import annotations

import traceback

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QLinearGradient,
                           QPainter, QPainterPath, QPen, QPixmap)

import fonts as _fonts
from app.env import log
from fonts import _font_with_fallback
from i18n import _tr
from ui import tints
from ui.chrome import draw_media_glyph
from ui.lyric_geometry import (  # noqa: F401
    COVER, COVER_N, DIM_BARE, DIM_CARD, FAN_R_FACTOR, FAN_R_MIN, GAP, GAP_N,
    HALO_BARE, HALO_CARD, IOS_COVER, IOS_GAP, IOS_RADIUS, KARAOKE_SOFT_EDGE,
    MARGIN, MARGIN_IOS, MARGIN_N, MARGIN_SP, MARGIN_V, PAD_L, PAD_R,
    PILL_RADIUS, SP_COVER, SP_GAP, SP_PAD_L, SP_PAD_R, SP_RADIUS,
    THEME_DROP_SHADOW, VINYL_DISC, VINYL_GAP, WAVE_AMP, _HALO_LAYER_CACHE,
    _HALO_PENS_CACHE, _smoothstep, char_transform, draw_lock_glyph, glyph_path,
    idle_texts, karaoke_color, text_path,
)


class OverlayPaintMixin:
    """绘制与几何。宿主需提供 ``self._theme`` / ``self.cover_pix`` / 行状态等实例属性。"""

    def _px(self, v: float) -> float:
        """字号缩放：所有尺寸基准值统一走这里"""
        return v * self.font_scale


    def _font_cur(self, px: float) -> QFont:
        f = _font_with_fallback(self.font_family or _fonts.FONT_CUR)
        f.setPixelSize(max(8, int(round(px))))
        f.setBold(_fonts.CUR_BOLD and not self.font_family)
        return f


    def _font_reg(self, px: float) -> QFont:
        f = _font_with_fallback(self.font_family or _fonts.FONT_REG)
        f.setPixelSize(max(8, int(round(px))))
        return f


    def _font_med(self, px: float) -> QFont:
        f = _font_with_fallback(self.font_family or _fonts.FONT_MED)
        f.setPixelSize(max(8, int(round(px))))
        return f


    def _fit_font(self, make, base_px: float, text: str, avail: float,
                  min_ratio: float = 0.55):
        """长句自适应：按 5% 逐级缩小字号直到放得下（最低 55%），仍放不下再截断

        播放态每帧都会进来（逐字高亮要用字体度量），而同一行的输入几乎不变——
        最坏一轮要做 9 次 QFont 构造 + 文本整形，30fps 下是实打实的热点。
        用（字体函数, 基准字号, 文本, 可用宽) 做键缓存结果；字体族 / 字号变化时
        由 set_font_family / set_font_scale 清空。可用宽取整参与键值：亚像素
        差异带来的取舍变化 < 1px，被外层 elide 完全吸收。
        """
        key = (getattr(make, "__func__", make), round(base_px, 1),
               text, int(avail), min_ratio)
        hit = self._fit_cache.get(key)
        if hit is not None:
            return hit
        px = base_px
        found = None
        while px > base_px * min_ratio:
            f = make(px)
            if QFontMetrics(f).horizontalAdvance(text) <= avail:
                found = f
                break
            px -= max(1.0, base_px * 0.05)
        if found is not None:
            out = (found, QFontMetrics(found))
        else:
            f = make(px)
            out = (f, QFontMetrics(f))
        if len(self._fit_cache) > 12:          # 换行后旧键自然失效，兜底防涨
            self._fit_cache.clear()
        self._fit_cache[key] = out
        return out


    def _margin(self) -> float:
        return {"native": MARGIN_N, "vinyl": MARGIN_V, "ios": MARGIN_IOS,
                "spotify": MARGIN_SP}.get(self.style_mode, MARGIN)


    def _apply_shadow(self):
        """主题特效策略：所有主题统一为「原生浮字」那套（不挂投影特效）

        原生浮字是最流畅的那个主题——它从 v2.4 起就关掉了 QGraphicsDropShadowEffect
        （省掉每帧的整窗高斯模糊重绘）。其余主题原本各带 16~26px 模糊，在无边框 +
        WA_TranslucentBackground 的窗口上等于每帧多走一遍模糊与合成，逐字动画会被拖住。
        所以这里统一成同一套逻辑：一律不启用投影，卡片靠自身渐变底 + 1px 描边分层。
        详见 `THEME_DROP_SHADOW`。
        """
        if not THEME_DROP_SHADOW:
            self._shadow.setEnabled(False)
            return
        sm = self.style_mode
        if sm == "native":
            self._shadow.setEnabled(False)
            return
        self._shadow.setEnabled(True)
        if sm == "vinyl":
            self._shadow.setBlurRadius(16)
            self._shadow.setOffset(0, 3)
            self._shadow.setColor(tints.black(130))
        elif sm == "glass":
            self._shadow.setBlurRadius(22)
            self._shadow.setOffset(0, 5)
            self._shadow.setColor(tints.black(150))
        else:  # ios / spotify 卡片
            self._shadow.setBlurRadius(26)
            self._shadow.setOffset(0, 7)
            self._shadow.setColor(tints.black(160))


    @staticmethod
    def _fmt_time(sec: float) -> str:
        sec = max(0, int(sec))
        return "%d:%02d" % (sec // 60, sec % 60)


    def _title_text(self):
        return "%s · %s" % (self.song.get("title") or _tr("未知歌曲"),
                            self.song.get("artist") or _tr("未知歌手"))


    def _idle_current_text(self) -> str:
        """当前行空位时的回退文案，按情况区分：

        · 有歌词但还没唱到（前奏/间奏）→ 「♪ 歌名」。前奏期显示「纯音乐或暂无
          歌词」会让人以为第一句歌词丢了（用户反馈的"不显示第一行歌词"就是这个）。
        · 真没歌词 → 纯音乐占位。
        布局（_pill_size 估宽）与绘制必须同源，都走这里。
        """
        if self.lines:
            return "♪ " + self._title_text()
        # 歌词全部源失败、自动重试进行中：别再显示「纯音乐或暂无歌词」——
        # 那会让用户以为这首歌本来没词，实际是网络没连上（2026-11-11 实测：
        # 本机到 Cloudflare 整段不通时，欧美歌就是这个表现）。
        # 2026-11-14：再区分「网络不可用」（≥2 源网络级失败）与「无匹配」，
        # 断网时用户一眼知道该去检查网络而不是以为歌没词。
        if getattr(self, "_retry_timer", None) is not None and self._retry_timer.isActive():
            if getattr(self, "_net_down", False):
                return _tr("♪ 网络不可用，正在自动重试…")
            return _tr("♪ 歌词获取失败，正在自动重试…")
        return _tr(self.NO_LYRIC_HINT_KEY)


    def _tr_text(self) -> str:
        # 当前行没内容（无歌词 / 歌词未加载）时不垫翻译
        if self.cur_idx < 0 or not self._current_text:
            return ""
        t = self._trans_for(self.cur_idx)
        if t:
            return t
        # 该行没有译文时回落到罗马音（日/韩歌跟唱；二者不会同时占一行）
        if self.show_roma:
            return self._roma_map.get(self.cur_idx, "")
        return ""


    def _prelude_texts(self):
        """前奏/间奏期（还没唱到第一句）的 (当前行, 下一行) 文案。

        第一句直接放进当前行、以「未唱态」显示（逐字进度按 pos 实时计算，此刻
        全暗，唱到自然点亮），下一行挂第二句。旧设计把第一句压在"下一行"小字里、
        当前行显示歌名/纯音乐占位 —— 用户会当成"第一行歌词不显示"（纯音乐占位
        更是误导，明明有歌词）。第一句入场动画改在歌词加载完成时播，唱到时不再
        重播（行已经就在位置上）。
        """
        nxt = self.lines[1][1] if len(self.lines) > 1 else ""
        return self.lines[0][1], nxt


    def _time_text(self) -> str:
        if not self.show_time:
            return ""
        # 曲末播放器上报的 position 会略微超过 end_time，会画成「1:51 / 1:50」
        # （进度条已满还要再涨一秒）。当前值 clamp 到总长。
        pos = self._current_pos()
        if self.duration > 0:
            pos = min(pos, self.duration)
        cur = self._fmt_time(pos)
        if self.duration > 0:
            t = "%s / %s" % (cur, self._fmt_time(self.duration))
        elif self.status in ("PLAYING", "PAUSED") and self._current_pos() > 0.5:
            # 总长不可信（播放器把 end_time 报得比已播放还小，见 _apply_tick 的
            # 脏数据防护）：只显示「已播放多久」，别显示错误的「6:53 / 0:34」。
            t = cur
        else:
            return ""
        # 暂停时给可辨识的标记（2026-11-14）：原来只把整窗淡到 50%，
        # 在壁纸色块上很难看出差别，用户会把「按了暂停」当成「歌词卡住」。
        if self.status != "PLAYING" and self.song:
            return _tr("已暂停") + " · " + t
        return t


    def _song_text_metrics(self, fm_c, fm_n, fallback=""):
        """整首歌的稳定文字宽度（2026-11-15）。

        为什么需要：卡片尺寸原来取「当前句 / 下一句 / 译文」的宽度，于是每换一句
        就重新排版一次 —— 真机实测 3.2 次/分钟、宽度 572↔911（跨度 339px），高度
        在有/无译文的行之间 315↔288 反复跳（同一首歌里 8 次）。这里按整首算一遍
        并缓存，卡片整首歌纹丝不动，只在换歌/改字号/开关译文时重算。

        返回 (最宽行@当前字号, 最宽行@次行字号, 最宽译文@次行字号, 有无译文, 有无下一句)。
        """
        if not self.lines:
            fb = fallback or ""
            return (fm_c.horizontalAdvance(fb), fm_n.horizontalAdvance(fb), 0.0,
                    False, False)
        # 缓存键必须覆盖**所有会影响尺寸的输入**：译文/罗马音的映射条数也在内
        # —— 只按 self.trans 计数时，`set_show_trans(False)` 清空 _trans_map 后键没变，
        # 会命中旧缓存，高度不减一行（2026-11-15 被 205 巡检揪出来）。
        key = (self._req_id, len(self.lines), len(self.trans or []),
               len(getattr(self, "_trans_map", {}) or {}),
               len(getattr(self, "_roma_map", {}) or {}), self.style_mode,
               round(self.font_scale, 3), bool(self.show_trans),
               bool(self.show_roma), self.font_family)
        c = getattr(self, "_size_cache", None)
        if c and c[0] == key:
            return c[1]
        w_c = w_n = w_tr = 0.0
        for item in self.lines:
            try:
                txt = item[1] or ""
            except (IndexError, TypeError):
                txt = ""
            if txt:
                w_c = max(w_c, fm_c.horizontalAdvance(txt))
                w_n = max(w_n, fm_n.horizontalAdvance(txt))
        # 译文宽度必须取**绘制真源** `_trans_map`（`_trans_for` 读的就是它）。
        # 早先直接读原始 self.trans，遇到"只有映射没原始列表"的状态会把行数算少。
        tm = getattr(self, "_trans_map", None) or {}
        if tm:
            tr_texts = [v for v in tm.values() if v]
        else:
            tr_texts = [it[1] for it in (self.trans or [])
                        if len(it) > 1 and it[1]]
        for txt in tr_texts:
            w_tr = max(w_tr, fm_n.horizontalAdvance(txt))
        if self.show_roma:
            for v in (getattr(self, "_roma_map", {}) or {}).values():
                if v:
                    w_tr = max(w_tr, fm_n.horizontalAdvance(v))
        has_tr = w_tr > 0 and (bool(self.show_trans) or bool(self.show_roma))
        out = (w_c, w_n, w_tr, has_tr, len(self.lines) > 1)
        self._size_cache = (key, out)
        return out


    def _stroke(self, p: QPainter, path: QPainterPath, pen: QPen):
        """只描边，不填充。

        QPainter.drawPath() 会顺带用「当前画刷」填充路径 —— 如果前面某个绘制
        （例如进度条白色滑块）留下了未复位的有色画刷，本想画 1px 边框的
        drawPath 会把整块区域涂成实色。控制条变白块就是这么来的。这里统一
        在描边前强制 NoBrush，让所有描边调用都不受上游画笔状态影响。
        """
        p.save()
        p.setBrush(Qt.NoBrush)
        p.setPen(pen)
        p.drawPath(path)
        p.restore()


    def _paint_controls(self, p: QPainter):
        r = self._ctrl_rect()
        p.save()
        p.setOpacity(p.opacity() * self._ctrl_t)
        bg = QPainterPath()
        bg.addRoundedRect(r, r.height() / 2, r.height() / 2)      # 胶囊形，比圆角矩形更现代
        # 胶囊底改成竖向渐变 + 上缘内高光：纯平色读起来像一块塑料，渐变的"上亮下暗"
        # 加上顶部那条细亮线，才像一块有厚度、有受光的玻璃。
        cg = QLinearGradient(0, r.top(), 0, r.bottom())
        cg.setColorAt(0.0, tints.with_alpha(tints.GLASS_PANEL_TOP, 226))
        cg.setColorAt(0.55, tints.with_alpha(tints.GLASS_PANEL_MID, 218))
        cg.setColorAt(1.0, tints.with_alpha(tints.GLASS_PANEL_BOTTOM, 228))
        p.fillPath(bg, QBrush(cg))
        self._stroke(p, bg, QPen(tints.white(38), 1))
        if r.height() > 16:
            # 顶部内高光：把内缩 1px 的同一胶囊描边裁到上半部，只剩一条上缘亮弧
            hi = QPainterPath()
            hi.addRoundedRect(r.adjusted(1, 1, -1, -1),
                              r.height() / 2 - 1, r.height() / 2 - 1)
            p.save()
            p.setClipRect(QRectF(r.left(), r.top(), r.width(), r.height() * 0.5))
            self._stroke(p, hi, QPen(tints.white(34), 1))
            p.restore()
        # 全部矢量绘制，不用符号字体
        white = tints.white(232)
        accent = QColor(self.accent1)
        # 每格都是一枚实体键：静默时只剩图标，指针压上去才浮出键面，按下再压暗
        # 一点 —— 和主播放器的按压键同一套「有厚度」的观感，不再是六个飘着的
        # 大字形（用户反馈「按钮没有新版本播放器做得好」）。
        glyphs = {0: "prev", 2: "next", 3: "saver", 5: "gear"}
        for i in range(self.CTRL_N):
            cr = self._cell_rect(i, r)
            cc = cr.center()
            rad = max(11.0, min(cr.width(), cr.height()) / 2.0 - 4.0)
            pressed = (i == self._flash_cell)
            hovered = (i == self._hover_cell and not pressed)
            if i == 1:
                if self.status == "PLAYING":
                    halo = QColor(accent)
                    halo.setAlpha(70)
                    p.setPen(Qt.NoPen)
                    p.setBrush(halo)
                    p.drawEllipse(cc, rad + 2.6, rad + 2.6)
                # 主键也吃 hover / press：悬停微涨 0.8px，按下把「厚度」压到 0.6px 并压暗
                pr = rad + (0.8 if hovered else 0.0) - (1.0 if pressed else 0.0)
                depth = 0.6 if pressed else 2.0
                face = accent.darker(122) if pressed else accent
                p.setPen(Qt.NoPen)
                p.setBrush(face.darker(116))
                p.drawEllipse(QPointF(cc.x(), cc.y() + depth), pr, pr)
                p.setBrush(face)
                p.drawEllipse(QPointF(cc.x(), cc.y() - depth), pr, pr)
                p.save()
                p.setClipRect(QRectF(cc.x() - pr, cc.y() - pr, pr * 2, pr * 0.9))
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(tints.white(58 if not pressed else 34), 1))
                p.drawEllipse(QRectF(cc.x() - pr + 1.0, cc.y() - pr + 1.0,
                                     pr * 2 - 2.0, pr * 2 - 2.0))
                p.restore()
            elif hovered or pressed:
                p.setPen(Qt.NoPen)
                p.setBrush(tints.white(66 if pressed else 44))
                p.drawEllipse(cc, rad, rad)
            else:
                # 静默时也留一枚极淡的键面：否则「一颗蓝圆 + 五个飘着的字形」
                # 读起来轻重不均，像是只有播放键是按钮。
                p.setPen(Qt.NoPen)
                p.setBrush(tints.white(13))
                p.drawEllipse(cc, rad, rad)
            # 图标框比键面小一档：四周留呼吸位，字形不顶着胶囊边
            side = rad * 1.34
            box = QRectF(cc.x() - side / 2, cc.y() - side / 2, side, side)
            if i == 1:
                draw_media_glyph(p, "pause" if self.status == "PLAYING" else "play",
                                 box, tints.white(246))
            elif i == 4:
                draw_lock_glyph(p, box, self.locked)
            else:
                draw_media_glyph(p, glyphs[i], box,
                                 white if i != 3 else tints.white(200))
        p.restore()


    def _char_spans(self, idx: int, text: str):
        """返回每个字符的 (起, 止) 秒；无逐字数据时按行内均匀分布（结果按行缓存）"""
        cached = self._spans_cache.get(idx)
        if cached is not None and cached[0] == text:
            return cached[1]
        spans = self._build_char_spans(idx, text)
        self._spans_cache[idx] = (text, spans)
        return spans


    def _build_char_spans(self, idx: int, text: str):
        n = len(text)
        spans = [None] * n
        wl = self.words.get(idx) or []
        k = 0
        for (t0, dur, chunk) in wl:
            L = max(1, len(chunk))
            for j in range(L):
                if k >= n:
                    break
                spans[k] = (t0 + dur * (j / L), t0 + dur * ((j + 1) / L))
                k += 1
        missing = [i for i in range(n) if spans[i] is None]
        if missing:
            line_t0 = self.lines[idx][0]
            line_t1 = self.lines[idx + 1][0] if idx + 1 < len(self.lines) else line_t0 + 8.0
            covered = [s for s in spans if s is not None]
            if covered:
                start = max(s[1] for s in covered)
                # 逐字数据本身若已接近/超出行尾，先夹回来，否则后面全排到行外
                start = min(start, max(line_t0, line_t1 - 0.5))
            else:
                start = line_t0
            # 关键：未覆盖到的字必须在「本行结束前」唱完。
            # 旧逻辑是从 start 再往后摊固定 spread 秒，会溢出到下一行的时间轴上，
            # 导致后半句永远点不亮 —— 表现为「只亮前几个字就跳下一行」。
            end_by = max(start + 0.30, line_t1 - 0.15)
            remain = end_by - start
            for j, i in enumerate(missing):
                spans[i] = (start + remain * j / len(missing),
                            start + remain * (j + 1) / len(missing))
        self._fit_spans_to_line(spans, idx)
        return spans


    def _fit_spans_to_line(self, spans, idx):
        """把逐字时间轴等比缩放，铺满「行的实际时长」。

        逐字数据（网易云 YRC / 增强 LRC）通常只标到人声唱完为止，而行的时间戳
        一直排到下一句开始（中间常夹着尾奏、间奏，一句话唱完挂着几十秒很常见）。
        两者对不齐时，高亮会在行首一两秒就全部点亮，然后整行静止到换行 ——
        看上去就是「进度三四秒才更新一次」「看不到播放到哪了」。

        这里保持每个字之间的相对节奏不变，把整段跨度等比拉伸到行时长
        （尾部留 8% 余韵），让高亮像进度条一样从头到尾持续推进。
        本来就贴合的时间轴（ratio 0.90~1.05）不动；拉伸不设上限——
        「高亮贴着播放进度走」比「贴着人声走」更重要，人声只占行首
        一小截时长，按人声走就等于行尾长时间静止。
        """
        cov = [s for s in spans if s is not None]
        if len(cov) < 2 or idx < 0 or idx >= len(self.lines):
            return
        t0 = self.lines[idx][0]
        t1 = self.lines[idx + 1][0] if idx + 1 < len(self.lines) else t0 + 8.0
        span = t1 - t0
        if span <= 0.4:
            return
        ws = min(s[0] for s in cov)
        we = max(s[1] for s in cov)
        if we <= ws:
            return
        ratio = (we - ws) / span
        if 0.90 <= ratio <= 1.05:          # 本来就跟行时长贴合，别去动它
            return
        scale = (span * 0.92) / (we - ws)
        scale = max(0.5, min(30.0, scale))  # 下限防数据毛刺；上限只挡荒谬值
        for i, s in enumerate(spans):
            if s is None:
                continue
            spans[i] = (t0 + (s[0] - ws) * scale, t0 + (s[1] - ws) * scale)
        # 逐字数据可能整体早于/晚于行时间戳，缩放后仍可能探到下一行，收一下尾
        tail = max(s[1] for s in spans if s is not None)
        if tail > t1 - 0.05:
            k = max(0.05, (t1 - 0.05 - t0) / max(0.05, tail - t0))
            for i, s in enumerate(spans):
                if s is None:
                    continue
                spans[i] = (t0 + (s[0] - t0) * k, t0 + (s[1] - t0) * k)


    def _accent_at(self, t: float) -> QColor:
        t = min(1.0, max(0.0, t))
        a, b = self.accent1, self.accent2
        return QColor(int(a.red() + (b.red() - a.red()) * t),
                      int(a.green() + (b.green() - a.green()) * t),
                      int(a.blue() + (b.blue() - a.blue()) * t))


    def _halo_pens(self, w: float) -> tuple:
        """柔和描边笔。halo_layers=2：宽而淡外圈 + 细而深内圈（原方案，最耐看）；
        =1：单支折中笔（够宽托起 + 够深定边缘），strokePath 少一趟（paint 的 67% 在这）。
        默认 1（性能优先，观感轻微取舍）；config 里 "halo_layers": 2 可回双层。
        """
        if w <= 0:
            return ()
        try:
            layers = int(self.cfg.get("halo_layers", 1))
        except (TypeError, ValueError):
            layers = 1
        layers = 2 if layers >= 2 else 1
        key = (round(w, 2), layers)
        cached = _HALO_PENS_CACHE.get(key)
        if cached is not None:
            return cached
        if layers == 1:
            # 折中：宽度取内外之间、alpha 也居中，一层同时负责「托起」和「定边缘」。
            pens = (QPen(tints.black(120), w * 1.15),)
        else:
            pens = (QPen(tints.black(88), w * 1.45),
                    QPen(tints.black(150), w * 0.88))
        for pen in pens:
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
        _HALO_PENS_CACHE[key] = pens
        return pens


    def _halo_cache_enabled(self) -> bool:
        # 默认关：实测（确定性单帧 + live 60s）轮廓缓存省下的 strokePath 被每帧
        # 重算包围盒/查表开销抵消，无可测 CPU 收益，而它要拿逐字上浮动画去换——
        # 纯亏，故默认关，保留代码与 [16x] 像素等值测试供日后启用。
        try:
            return bool(int(self.cfg.get("halo_cache", 0)))
        except (TypeError, ValueError):
            return False


    def _halo_layer_cached(self, p, paths, halo, halo_w, text, font, dim_alpha):
        """把整行的外描边光栅化成一张位图缓存，返回 (pixmap, blit_x, blit_y) 或 None。

        仅当几何**静态**时可用：rise/slide 样式、入场动画已结束、rise 已归零。
        命中就省掉每帧 strokePath（paint 的大头）。缓存渲染与现算渲染必须逐像素
        一致（smoke [16x] 硬验），否则不合入。不可用时返回 None，调用方走原 strokePath。
        """
        if not self._halo_cache_enabled():
            return None
        if self.anim_style not in ("rise", "slide") or self._line_t < 0.999:
            return None
        if not paths:
            return None
        minx = miny = 1e18
        maxx = maxy = -1e18
        for tp in paths:
            r = tp.boundingRect()
            if r.left() < minx:
                minx = r.left()
            if r.top() < miny:
                miny = r.top()
            if r.right() > maxx:
                maxx = r.right()
            if r.bottom() > maxy:
                maxy = r.bottom()
        if minx > maxx:
            return None
        pad = int(self._px(halo_w) * 1.15 / 2.0) + 3
        bx = int(minx) - pad
        by = int(miny) - pad
        w = int(maxx) - bx + pad + 1
        h = int(maxy) - by + pad + 1
        if w <= 0 or h <= 0 or w > 4000 or h > 4000:
            return None
        key = (text, font.family(), font.pixelSize(), round(halo_w, 2),
               dim_alpha, bx, by)
        hit = _HALO_LAYER_CACHE.get(key)
        if hit is not None:
            return hit
        pm = QPixmap(w, h)
        pm.fill(Qt.transparent)
        gp = QPainter(pm)
        gp.setRenderHints(p.renderHints())      # 与主 painter 同 AA，保证像素一致
        gp.translate(-bx, -by)
        line = QPainterPath()
        for tp in paths:
            line.addPath(tp)
        for pen in halo:
            gp.strokePath(line, pen)
        gp.end()
        layer = (pm, bx, by)
        if len(_HALO_LAYER_CACHE) > 64:
            _HALO_LAYER_CACHE.clear()
        _HALO_LAYER_CACHE[key] = layer
        return layer


    def glow_usable(self) -> bool:
        """当前样式画不画得出氛围光晕（2026-12-02）

        只有黑胶那圈小圆盘四周有地方铺光；玻璃 / iOS / Spotify 的卡片几乎占满窗口，
        铺上去只会沿卡片边留一圈封面主色的色边 —— 用户报障的「周围有红晕」就是它。
        """
        return self.style_mode == "vinyl"


    def paintEvent(self, event):
        from app.env import set_phase
        set_phase("paint:%s" % self.style_mode)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.TextAntialiasing)

        if self.status != "PLAYING" and not self.pause_fade:
            p.setOpacity(0.88)  # 未开自动淡出时，暂停仍在画面层压暗

        try:
            if self.style_mode == "native":
                self._paint_native(p)
            elif self.style_mode == "vinyl":
                self._paint_vinyl(p)
            elif self.style_mode == "ios":
                self._paint_ios(p)
            elif self.style_mode == "spotify":
                self._paint_spotify(p)
            else:
                self._paint_glass(p)
        except Exception:
            # 绘制异常只降级当帧，不拖崩整个程序
            log("paint error:\n" + traceback.format_exc())

        if self._ctrl_t > 0.01:
            self._paint_controls(p)
        set_phase("idle")


