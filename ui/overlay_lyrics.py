# -*- coding: utf-8 -*-
"""歌词获取、时间轴与逐帧推进（``OverlayLyricsMixin``）。

从 ``lyrics_overlay.py`` 整体搬出（v2.1.4 结构重构第五刀）：抓取/重取/失败重试、
封面字节落地、翻译与罗马音映射、行状态与逐字时间轴、帧率控制、长空档淡出。

边界：不碰配置写入（settings 负责）、不碰 SMTC 会话（session 负责）；这里只把
「已经拿到的数据」变成「这一帧该画什么」。
"""

from __future__ import annotations

import math
import os
import threading
import time
import traceback

from PySide6.QtCore import QPoint, QPointF, QPropertyAnimation, QVariantAnimation
from PySide6.QtGui import QCursor, QPainter, QPixmap
from PySide6.QtWidgets import QSystemTrayIcon

import app.win_process as _win
import lyrics.fetch as _lf
import media.lyrics_choice as _lyrics_choice
from app.env import CACHE_DIR, log
from app import env as _env
from app.win_process import RESTART_SIG  # noqa: F401
from i18n import _tr
from lyrics import (clean_query_text, fetch_cover_with_retry, fetch_lyrics,
                    fetch_netease_lyric_full, norm_text)
from lyrics.fetch import cache_timeline_broken as _cache_timeline_broken
from lyrics.fetch import _cache_path  # noqa: F401
from ui.lyric_geometry import (GAP_DIM_ALPHA, GAP_DIM_FADE, GAP_DIM_MIN_HOLD,
                               GAP_DIM_SPAN_RATIO, _out_back, _out_cubic,
                               _smoothstep)


def _max_line_gap(lines) -> float:
    """相邻两行的最大时间间隔（秒）；行数不足 3 时返回 0.0。

    用于「这份词其实只覆盖了前半段」的判据：正常的行距是 4~8s，一段
    60s 的真空说明词到那里就没了（春风十里实测 98.7→160.1 空 61.4s）。
    """
    if not lines or len(lines) < 3:
        return 0.0
    try:
        pts = sorted(float(r[0]) for r in lines)
    except (TypeError, ValueError, IndexError):
        return 0.0
    gaps = [b - a for a, b in zip(pts, pts[1:])]
    return max(gaps) if gaps else 0.0


class OverlayLyricsMixin:
    """歌词抓取与时间轴。宿主需提供 ``self.lines`` / ``self.words`` / ``self.cur_idx`` 等。"""

    def cycle_lyric_source(self):
        """换一个歌词源并记住：自动 → QQ → 网易云 → 酷狗 → LRCLIB → 自动。

        自动匹配判不出「你听的是哪个版本」——时长相同、歌名相同的两个录音
        只有耳朵分得清。这条路径把选择权交回来：按一次换一个，选中的记住，
        下次播这首直接用它。
        """
        song = self.song or {}
        if not song.get("title"):
            return
        dur = self.duration or song.get("duration")
        nxt = _lyrics_choice.next_after(song, dur)
        if not _lyrics_choice.put(song, dur, nxt):
            self._notify(_tr("歌词源"), _tr("保存失败，检查磁盘权限"))
            return
        self._notify(_tr("歌词源"),
                     _tr("已切到「%s」，正在重新获取…") % _lyrics_choice.label(nxt))
        self._refresh_lyrics()


    def _refresh_lyrics(self, strict_artist=False):
        """清掉当前歌曲缓存后重新抓取（歌词匹配错误时手动纠正）

        strict_artist=True 时只接受该歌手自己的版本：宁可显示「暂无歌词」，
        也不给用户看同名歌的词。用于「疑似歌手不符」提示里的强制重取。
        """
        if not self.song:
            return
        # 手动重取不受「每首只自动重取一次」的限制，复审状态一并清零，
        # 这样手动换来的新歌词还会再被复审一次（真对不上还能自动兜一层）。
        self._fit_key = None
        self._fit_dur = 0.0
        self._refit_req = None
        self._refit_old = None
        try:
            key = ("%s|%s" % (clean_query_text(self.song.get("title") or ""),
                              clean_query_text(self.song.get("artist") or ""))).lower().strip()
            cp = _cache_path(key)
            if os.path.exists(cp):
                os.remove(cp)
        except OSError:
            pass
        self.lines, self.words, self.trans = [], {}, []
        self.singer_mismatch = False
        self._trans_map = {}
        self._reset_line_state()
        self._spans_cache.clear()
        self._notify(
            _tr("桌面歌词"),
            _tr("正在重新获取歌词（只取 %s 的版本）…") % _tr("该歌手")
            if strict_artist else _tr("正在重新获取歌词…"),
            QSystemTrayIcon.Information, 1600)
        self._start_fetch(self.song, strict_artist=strict_artist)


    def _reverse_yrc(self, song_id):
        """非商店版：用 eapi 取网易云 YRC 逐字。

        只有真拿到逐字(cw)才返回，否则 None → 走已验证的 songId 直取原路。
        商店版 `is_enabled()` 恒 False，本函数直接返回 None，不触网。
        """
        try:
            from lyrics.reverse import netease_yrc as _N
            if not _N.is_enabled(self.cfg):
                return None
            data = _N.fetch(song_id)
            yrc = data.get("yrc") or ""
            if not yrc:
                return None
            lines, words = _N.parse_yrc(yrc)
            if not lines or not words:
                return None
            return lines, words, [], []
        except Exception:
            log("eapi YRC 取词失败:\n" + traceback.format_exc())
            return None


    def _start_fetch(self, info, strict_artist=False, is_retry=False):
        # 新请求（切歌 / 手动重取）取消待定的自动重试并清零计数；
        # 自动重试自身走 is_retry=True，保留计数避免无限循环打接口。
        if not is_retry:
            self._retry_count = 0
        self._retry_timer.stop()
        self._refit_req = None       # 普通请求：清掉「复审重取」的身份标记
        self._req_id += 1
        req_id = self._req_id
        title, artist = info.get("title") or "", info.get("artist") or ""
        if not title and not artist:
            # 换歌瞬间 SMTC 会短暂给出空标题（实测 13:53 风暴里连续 '' - ''）。
            # 拿空串去四个源搜是纯浪费，还会白开线程。
            if time.time() - self._empty_fetch_log_t > 60.0:
                self._empty_fetch_log_t = time.time()
                log("媒体标题为空，跳过本次抓词（等下一拍带标题的事件）")
            return
        prefer_netease = "cloudmusic" in (info.get("source") or "").lower()
        duration = max(0.0, float(info.get("duration") or 0.0))
        # 这首歌用户手动指定过歌词源/候选吗？指定了就不再猜（songId 直取也跳过）。
        _pin = _lyrics_choice.get_cand(info, duration)
        if _pin:
            prefer_cand = (_pin["src"], _pin["fp"])
            prefer_src = ""
        else:
            prefer_cand = None
            prefer_src = _lyrics_choice.get(info, duration)

        # 同一首歌的抓取合并：界面重复触发（换歌抖动、时长复审、自动重试）时，
        # 只保留一条线程，后来者把 req_id 交给跑着的那条，结果按最新代次发回。
        # 不做合并的话，一条抓取最长 18s，触发间隔却可能只有 2~4s，线程会堆积。
        netease_id = info.get("netease_id") or info.get("song_id")
        fkey = (clean_query_text(title).lower(),
                clean_query_text(artist).lower(),
                str(netease_id or ""), prefer_src, prefer_cand,
                bool(strict_artist))
        slot = self._fetch_slots.get(fkey)
        # 槽超过 90s 仍未清 = 那条线程已经死了（最坏情况：四个源各自超时 + LRCLIB
        # 逐 IP 排队，实测一首歌能拖到 46s；原来按 30s 判死，结果一首歌同时起了
        # 12 条抓取线程，全卡在同一把 LRCLIB 锁上，越等越多）。
        if slot is not None and (time.time() - slot.get("t", 0.0)) < 90.0:
            slot["req"] = req_id
            log("歌词抓取复用进行中的请求（%r - %r），不再新起线程"
                % (title, artist))
            return
        slot = self._fetch_slots[fkey] = {"req": req_id, "t": time.time()}

        def worker():
            # fetch_lyrics 内部对「各源失败」已有兜底，但预处理（缓存读写/清洗）
            # 仍可能抛出预期外的异常。这里必须自己兜住：
            # 线程一旦静默死亡，fetched 信号就永远不会发，UI 会一直停在
            # 「等待播放…」上——用户看到的就是「歌词坏了但没人告诉我」。
            # 兜住之后无论成败都 emit，让界面走到「纯音乐或暂无歌词」的降级显示。
            lines, words, cover_url, trans, roma = [], {}, None, [], []
            singer_ok, net_down = True, False
            # 取词来源：songId 直取是「已锁版本」，同源重取只会拿到一模一样的词，
            # 所以时长复审对它是纯浪费（每次听都是一次多余请求 + 一条失败日志）。
            prov = "guess"
            # 有网易云 songId 就直取：按歌名+歌手模糊匹配本质是「猜版本」，
            # 同名不同录音（Live / 重制 / 翻唱）会拿到时间轴对不上的词。
            # 这个 id 来自 elog 的原生播放事件，指向的就是正在放的那一版。
            try:
                if netease_id and not prefer_src and not prefer_cand:
                    rev = self._reverse_yrc(netease_id)
                    if rev:
                        lines, words, trans, roma = rev
                        prov = "songid"
                        log("歌词按 songId %s 走 eapi YRC：%d 行（逐字 %d 行）"
                            % (netease_id, len(lines), len(words)))
                    else:
                        try:
                            pl, pw, pt, pr = fetch_netease_lyric_full(
                                str(netease_id), timeout=6.0)
                        except Exception:
                            pl = None
                            log("songId 直取歌词失败，回退模糊匹配:\n"
                                + traceback.format_exc())
                        if pl:
                            lines, words, trans, roma = pl, pw or {}, pt or [], pr or []
                            prov = "songid"
                            log("歌词按 songId %s 直取成功：%d 行（跳过版本猜测）"
                                % (netease_id, len(pl)))
                if not lines:
                    (lines, words, cover_url, trans, singer_ok,
                     net_down, roma, cands) = fetch_lyrics(
                        title, artist, prefer_netease=prefer_netease,
                        duration=duration, strict_artist=strict_artist,
                        prefer_src=prefer_src, prefer_cand=prefer_cand)
                else:
                    cands = []          # songId 直取没有候选表
            except Exception:
                log("fetch_lyrics crashed: " + traceback.format_exc())
                lines, words, cover_url, trans, roma = [], {}, None, [], []
                cands = []
            # 候选表随结果一起回主线程，由 _on_fetched 在**核对代次之后**再落
            # 到 self._lyric_candidates。以前这里是 worker 直接写实例属性：
            # 即使这一份结果已经过期（用户已停播/切歌），候选表仍会被旧请求
            # 覆盖，界面上的「歌词版本…」菜单就会列出上一首的候选。
            # 先把歌词发出去，**不要等封面**：封面是装饰，歌词才是主路径。
            # 以前在这里同步 http_get(cover, timeout=5) 再 emit，实测「晴天」
            # 歌词 6ms 就到手，却因为封面多等 362ms 才上屏；网络差时最多压 5 秒。
            # 取词来源按 req_id 记，主线程在**核对代次之后**才采纳（同规则）。
            # 合并过请求时，用槽里最新的 req_id：这条结果对同一首歌仍然有效，
            # 界面等的是「最新那次请求的结果」，不是线程启动时的那次。
            if self._fetch_slots.get(fkey) is slot:
                self._fetch_slots.pop(fkey, None)
            emit_req = slot.get("req", req_id)
            pm = self._prov_map
            pm[emit_req] = prov
            if len(pm) > 32:
                for _old in list(pm)[:-16]:
                    pm.pop(_old, None)
            self.fetched.emit((emit_req, lines or [], words or {},
                               None, trans or [], bool(singer_ok),
                               bool(net_down), roma or [], cands or []))
            # 封面改走独立补发通道：下完再单独 emit，UI 那时已经显示歌词了。
            # ⚠️ 守卫不能丢：SMTC 本身常带 cover 数据，_apply_media 已把
            # cover_pix 填好；无条件下载就是白下一张几百 KB 的图，下完
            # _on_cover_ready 又会因 cover_pix is not None 丢弃 —— 纯浪费。
            # req_id 也一并校验：切歌后旧封面没必要再下。
            if self._cover_needed(emit_req, cover_url, singer_ok):
                pix = fetch_cover_with_retry(
                    cover_url,
                    lambda: self._cover_needed(emit_req, cover_url, singer_ok))
                if pix is not None:
                    self.cover_ready.emit((emit_req, pix))

        if threading.active_count() > 80:
            # 安全阀：线程已经多到不正常（正常 20~30）时不再新开抓取线程，
            # 先让现有请求跑完；否则会像 12:31 那样一路涨到 142 条把界面拖死。
            self._fetch_slots.pop(fkey, None)
            log("线程数异常（%d），本次歌词抓取跳过，等下一次媒体事件"
                % threading.active_count())
            return
        threading.Thread(target=worker, daemon=True).start()


    def _cover_needed(self, req_id, cover_url, singer_ok):
        """worker 侧「这张封面还值不值得下载」的唯一判据。

        抽成方法是为了能单测：worker 在子线程里跑，整段无法直接断言，
        但「旧代次 / 播放器已给过 / 无 URL / 歌手校验失败」这四种跳过条件
        可以在这里逐条钉住。
        """
        return (bool(cover_url) and req_id == self._req_id
                and self.cover_pix is None and bool(singer_ok))


    def _on_fetched(self, payload):
        req_id, lines, words, fallback_cover, trans = payload[:5]
        singer_ok = payload[5] if len(payload) > 5 else True
        net_down = payload[6] if len(payload) > 6 else False
        roma = payload[7] if len(payload) > 7 else []
        cands = payload[8] if len(payload) > 8 else []
        # 代次不对：这份结果属于已经作废的媒体上下文（停播 / 切歌 / 复审换代），
        # 一律丢弃 —— 既不覆盖新曲歌词，也不复活已清空的媒体状态。
        if req_id != self._req_id:
            return
        # 代次对得上但媒体已被清空（理论上不该发生）：同样不许把歌词画上去，
        # 否则「已就绪」的占位界面会冒出一首已经不存在的歌的歌词。
        if self.song is None:
            return
        is_refit = (req_id == self._refit_req)
        if is_refit:
            self._refit_req = None
        # 这份词是谁给的（songId 直取 / 模糊匹配），供时长复审决定要不要重取
        self._lyric_prov = getattr(self, "_prov_map", {}).pop(req_id, "") or "guess"
        # 复审重取的结果若**仍然**对不上，就不能越修越差：这里在任何状态被改动
        # 之前直接返回，旧歌词（self.lines 等）原样留在界面上。
        if is_refit and lines:
            _dur = float(self.duration or (self.song or {}).get("duration") or 0.0)
            _bad, _why = self._audit_lyric_fit(_dur, lines=lines)
            if _bad and self._refit_old is not None:
                old_lines = (self._refit_old[0] or [])
                new_bad = self._fit_badness(lines, _dur)
                old_bad = self._fit_badness(old_lines, _dur)
                # 新词也不完美时，只要**明显更贴合**就该换。若按「不完美就回滚」，
                # 更好的那份会被扔掉：2026-12-02 春风十里实测——旧词末行 213.7s
                # （尾部缺 161s），重取到的这份末行 301.9s（缺 74s），只因为还留着
                # 一个 63.8s 的中段空档就被退回，界面继续停在前段不动的旧词上。
                if new_bad > old_bad * 0.9:
                    log("重取结果仍对不上（%s，贴合度 %.0f 不优于原 %.0f），保留原歌词"
                        % (_why, new_bad, old_bad))
                    self._refit_old = None
                    return
                log("重取结果仍不完美但更贴合（贴合度 %.0f → %.0f），采用新的"
                    % (old_bad, new_bad))
            self._refit_old = None
        # 候选表只在结果被采纳时落到实例上（复审被回滚时保留旧候选，
        # 「歌词版本…」菜单不会因为一次失败的重取而清空）。
        self._lyric_candidates = cands or []
        if not lines:
            # 全部歌词源都失败（常见于 lrclib 被墙 / 网络抖动）：不能整首歌
            # 都停在「纯音乐或暂无歌词」——安排延迟自动重试。
            # 2026-11-11 实测：《Welcome to Wonderland》因 LRCLIB 读超时失败后，
            # 界面一整首歌都停在占位文案，看起来像「卡住」。
            # 2026-11-14 起**不再设 3 次上限**：只要这首歌还在放，就按
            # 30/60/90/120/120… 的退避节奏一直补试（网络不可用时首轮 15s
            # 快速补试）。「绝不出现整首歌无歌词」是硬要求，重试没有上限。
            self._retry_count += 1
            self._net_down = net_down
            delay = 15 if net_down else min(30 * self._retry_count, 120)
            self._retry_timer.start(delay * 1000)
            log("歌词未找到（%s），%d 秒后自动重试（第 %d 次）: %s - %s"
                % ("网络不可用" if net_down else "无匹配",
                   delay, self._retry_count,
                   (self.song or {}).get("title") or "",
                   (self.song or {}).get("artist") or ""))
        else:
            self._retry_count = 0
            self._retry_timer.stop()
        self.lines = lines
        self.words = words
        self.trans = trans or []
        self.roma = roma or []
        # 繁简显示转换（用户选项，仅显示层；_lyric_raw 永远存原始文本，
        # 关闭/切换转换时从 raw 还原，保证幂等可逆）
        self._lyric_raw = (self.lines, self.words, self.trans, self.roma)
        self._apply_lyric_conv()
        # 错配标记：采用了同名歌的歌词，界面据此给用户一个可点的提示
        self.singer_mismatch = not singer_ok and bool(lines)
        if self.singer_mismatch:
            # 主动告知一次（托盘气泡）。不静默——用户听 A 歌手却看到 B 歌手的词，
            # 自己未必发现得了；给一条可点的提示，菜单里也能随时强制重取。
            art = (self.song or {}).get("artist") or "当前歌手"
            self._notify(
                _tr("桌面歌词"), _tr("没找到 %s 的《%s》版本，先显示同名歌歌词。\n如需只认这一版，可点「重新获取歌词」再试。")
                % (art, (self.song or {}).get("title") or ""),
                QSystemTrayIcon.Warning, 6000)
        self._trans_map = self._build_trans_map()
        self._roma_map = self._build_roma_map()
        self._reset_line_state()
        self._spans_cache.clear()
        if self.cover_pix is None and fallback_cover and singer_ok:
            self._apply_cover_bytes(fallback_cover)
        self._relayout()


    def _retry_fetch(self):
        """歌词全部源失败后的延迟自动重试：无上限，30/60/90/120s 退避循环，
        只要这首歌还在播放就一直补试（2026-11-14 起取消 3 次上限）。"""
        if self.song and not self.lines and not self.words:
            log("自动重试获取歌词: %s - %s"
                % (self.song.get("title") or "", self.song.get("artist") or ""))
            self._start_fetch(self.song, is_retry=True)


    def _clear_cache(self):
        for name in os.listdir(CACHE_DIR):
            if name.endswith(".json"):
                try:
                    os.remove(os.path.join(CACHE_DIR, name))
                except OSError:
                    pass


    def _audit_lyric_fit(self, duration, lines=None):
        """已加载的歌词和这首歌的时长配不配。返回 (bad, 原因串)。纯本地计算。

        为什么需要第三道判据：``cache_timeline_broken`` 只在「读缓存」和「选源」
        两个时刻跑，而那两个时刻拿到的时长可能是**上一首**的（QQ 换曲瞬间实测
        报的是前一曲的 226s）。时长一旦是错的，选源会主动挑那份错的（按 227s
        看，302.3s 的酷狗版「越过结尾」被降权，213.7s 那份反而「刚好贴合」）。
        真时长（375s）到位后，这里把结果捞回来。

        两条判据命中任一即 bad：
          · 末行与时长对不上（越界 / 尾部缺太多）——复用选源那条判据；
          · 最长行间空档过大——整份词其实只覆盖到前段（春风十里 61.4s 实测）。
        """
        lines = self.lines if lines is None else lines
        try:
            dur = float(duration or 0.0)
        except (TypeError, ValueError):
            dur = 0.0
        if not lines or dur <= 0:
            return False, ""
        try:
            last = max(float(r[0]) for r in lines)
        except (TypeError, ValueError, IndexError):
            return False, ""
        gap = _max_line_gap(lines)
        why = "末行 %.1fs / 时长 %.1fs，最长空档 %.1fs" % (last, dur, gap)
        broken = False
        try:
            broken = bool(_cache_timeline_broken(lines, dur))
        except Exception:
            broken = False
        # 空档门槛 max(28s, 10%)：375s → 37.5s（春风十里那份 61.4s 必中）；
        # 门槛不能更低：2026-12-02 实测《说爱你》226.7s 那份在 100.0→125.8
        # 有 25.8s 空档（第一段副歌后的间奏，歌词本来就是空的），按 20s/8%
        # 会误判成坏词，白打一次接口、换回来还是同一份，只能回滚。正常行距
        # 4~8s，真「只覆盖前半段」的坏词空档都在 40s 以上，28s 足够区分。
        # 2026-12-14 放宽到 max(38s, 12%)：实测《七里香》298.7s 那份歌词在尾段
         # 有 33s 纯伴奏空档（末行 264s），按 28s/10% 会被判坏、白打一轮接口，
         # 结果还是同一份。38s 仍抓得住 61.4s 那种「只覆盖前段」的坏词。
        gap_bad = gap > max(38.0, dur * 0.12)
        if broken or gap_bad:
            return True, why
        return False, ""


    @staticmethod
    def _fit_badness(lines, duration):
        """「这份歌词的末尾离曲尾有多远」——单一时长量，越小越好。

        只用来比较「重取来的那份」和「原来那份」谁更像这首歌，不参与好坏判定
        （判定仍走 `_audit_lyric_fit`）。

        ⚠️ 这里**刻意不含**行间空档。原先是「尾部缺秒 + 最大空档」，结果把一份
        更完整的词算得比短词还差：2026-12-02 春风十里实测——旧词 32 行末行
        213.7s（缺 161s）算 137.9，重取的 28 行末行 301.9s（缺 73s、只是中段
        留着 63.8s 真空）算 238.2，于是每次都「重取→回滚」空转一遍，界面继续
        停在前段不动的旧词上。空档该由 `_audit_lyric_fit` 判好坏，不该拿来
        参与「谁更完整」的排序。
        """
        try:
            dur = float(duration or 0.0)
            pts = sorted(float(r[0]) for r in (lines or []))
        except (TypeError, ValueError, IndexError):
            return float("inf")
        if not pts or dur <= 0:
            return float("inf")
        # 行数太少（只有前奏几句的残缺词）不该仅凭「末行刚好落在曲尾」就赢过
        # 一整首的词：12 行以内按缺行折算惩罚，每少一行记 dur/12 秒。
        short = 0.0
        if len(pts) < 12:
            short = (12 - len(pts)) * (dur / 12.0)
        return abs(dur - pts[-1]) + short


    def _maybe_audit_lyric_fit(self, duration, source=""):
        """复审一次（顺带在必要时后台重取）；同一份歌词 + 同一整数时长只算一次。

        tick 一秒八拍，这里的开销必须可忽略：先比 (歌词 id, 整数时长) 这个键，
        再看时长有没有实质变化（±2s 是播放器抖动，不算「时长变了」）。
        """
        try:
            dur = float(duration or 0.0)
        except (TypeError, ValueError):
            return False
        if not self.lines or dur <= 0:
            return False
        try:
            last = float(max(float(r[0]) for r in self.lines))
        except (TypeError, ValueError, IndexError):
            last = 0.0
        # 键里带上行数 + 末行时间：id() 在旧列表被回收后可能被新列表复用，
        # 单靠 id 有机会把「另一份歌词」当成已复审过而漏判。
        key = (id(self.lines), len(self.lines), round(last, 1), int(round(dur)))
        if key == self._fit_key:
            return False
        if self._fit_dur > 0 and abs(dur - self._fit_dur) <= 2.0:
            return False                    # 抖动，不是「时长变了」
        self._fit_key, self._fit_dur = key, dur
        bad, why = self._audit_lyric_fit(dur)
        if not bad:
            return False
        self._refit_lyrics(dur, why, source=source)
        return True


    def _refit_lyrics(self, duration, why, source=""):
        """时间轴对不上 → 带上真时长后台重取一次（每首每档时长只一次）。"""
        song = dict(self.song or {})
        if not song.get("title"):
            return False
        tag = "%s|%s|%d" % (song.get("title") or "", song.get("artist") or "",
                            int(round(float(duration))))
        if tag in self._refit_done:
            return False                    # 已经重取过，别循环打接口
        if len(self._refit_done) > 400:      # 长会话兜底，别无限涨
            self._refit_done.clear()
        self._refit_done.add(tag)
        # songId 直取意味着「这一版就是正在放的这一版」（id 来自 elog 的原生事件），
        # 重取还是同一个 id、拿到一模一样的词，改时长也影响不了它。实测日志：
        # 每次听《我知道》都「不符 → 重取 → 仍对不上（贴合度 29→29）→ 保留」，
        # 24 行两次完全相同。既然收益恒为零，就别再打这一枪（省一次请求 + 一条噪声）。
        if self._lyric_prov == "songid":
            log("时长复审跳过：歌词来自 songId 直取，同源重取不会给出别的版本（%s）"
                % why)
            return False
        # 留一份旧歌词的引用：重取回来的若仍然对不上，就直接丢弃新结果
        # （_on_fetched 里在改动任何状态**之前**返回，所以旧歌词原样留着）。
        self._refit_old = (self.lines, self.words, self.trans, self.roma,
                           self.song)
        log("歌词时间轴与曲目时长不符（%s）→ 后台重取%s"
            % (why, "（巡回复审发现）" if source == "巡回复审" else ""))
        # 让 _start_fetch 拿到真时长：它读的正是 song["duration"]。
        song["duration"] = float(duration)
        self.song = song
        self._start_fetch(song)
        self._refit_req = self._req_id       # 标记这次请求的身份
        return True


    def _apply_cover_bytes(self, data: bytes) -> bool:
        """封面字节 -> cover_pix，联动失效缩放缓存并重算主色。"""
        pix = QPixmap()
        if not data or not pix.loadFromData(data):
            return False
        self.cover_pix = pix
        self._cover_scaled = None
        self._vinyl_pix = None
        self._resolve_accent()
        return True


    def _on_cover_ready(self, payload):
        """封面补发通道：晚于歌词到达，只在仍是当前请求且确实没封面时才用。

        期间用户可能已经切歌/停止（req_id 变了）或播放器已送来封面
        （cover_pix 已有值），这两种情况都必须丢弃，否则会把上一首的
        封面糊到当前歌上。
        """
        req_id, data = payload[:2]
        if req_id != self._req_id or self.song is None or self.cover_pix is not None:
            return
        if self._apply_cover_bytes(data):
            self._relayout()


    def _build_trans_map(self) -> dict:
        """行号 -> 翻译文本：按时间最近（±1.2s）匹配，原文与译文相同的丢弃"""
        if not self.show_trans or not self.trans or not self.lines:
            return {}
        out = {}
        for i, (t, txt) in enumerate(self.lines):
            best, bd = "", 1.2
            for tt, tx in self.trans:
                d = abs(tt - t)
                if d < bd:
                    bd, best = d, tx
            if best and norm_text(best) != norm_text(txt):
                out[i] = best
        return out


    def _build_roma_map(self) -> dict:
        """行号 -> 罗马音文本（与翻译同一匹配规则；仅在开启显示时构建）"""
        if not self.show_roma or not self.roma or not self.lines:
            return {}
        out = {}
        for i, (t, txt) in enumerate(self.lines):
            best, bd = "", 1.2
            for tt, tx in self.roma:
                d = abs(tt - t)
                if d < bd:
                    bd, best = d, tx
            if best and norm_text(best) != norm_text(txt):
                out[i] = best
        return out


    def _trans_for(self, idx: int) -> str:
        return self._trans_map.get(idx, "")


    def _reset_line_state(self):
        """切歌 / 清空媒体时把行状态一起清掉。

        旧版只把 cur_idx 归 -1、不清 _current_text/_next_text，于是新歌歌词还没
        抓回来时（self.lines == []，主循环整段跳过），上一首的最后一句会以
        当前行的形态画在新歌的歌名/占位位置上 —— 正是"歌词叠到歌名上"的来源之一。
        """
        self.cur_idx = -1
        self._current_text = ""
        self._next_text = ""


    def _apply_pause_opacity(self, anim: bool = True):
        """暂停时把窗口整体淡下来，播放时恢复（音频软件的通用做法）；空闲等待态保持正常亮度"""
        keep = (self.status == "PLAYING") or (self.song is None) or (not self.pause_fade)
        target = self.opacity if keep else max(0.28, self.opacity * 0.5)
        if not anim:
            self._pause_anim.stop()
            self.setWindowOpacity(target)
            return
        if abs(self.windowOpacity() - target) < 0.02:
            return
        self._pause_anim.stop()
        self._pause_anim.setStartValue(self.windowOpacity())
        self._pause_anim.setEndValue(target)
        self._pause_anim.start()


    def _current_pos(self) -> float:
        if self.status == "PLAYING":
            return self.anchor_pos + (time.monotonic() - self.anchor_ts)
        return self.anchor_pos


    def _lyric_pos(self) -> float:
        """歌词时间轴位置 = 真实进度 + 全局偏移 + 本曲偏移（正值让歌词提前出现）"""
        return self._current_pos() + self.offset + self.song_offset


    def _on_line_anim(self, v):
        self._line_t = v
        self.update()


    def _apply_line_anim(self, p: QPainter):
        """切行动画：按所选样式对整行做变换（逐字上浮始终保留）"""
        t = self._line_t
        if self.anim_style == "none" or t >= 0.999:
            return
        if self.anim_style == "zoom":
            e = 0.86 + 0.14 * _out_back(t)
            c = QPointF(self.width() / 2, self.height() / 2)
            p.translate(c)
            p.scale(e, e)
            p.translate(-c)
            p.setOpacity(p.opacity() * _smoothstep(t))
        elif self.anim_style in ("fade", "pop", "wave", "fan", "typer"):
            # 这几种效果由 _draw_karaoke 逐字完成，整行只做柔和淡入
            p.setOpacity(p.opacity() * _smoothstep(t))
        else:  # slide / rise：流光滑入
            p.translate(0, (1.0 - _out_cubic(t)) * 12.0)
            p.setOpacity(p.opacity() * _smoothstep(t))


    def _set_rate(self, ms: int):
        """动态帧率：播放/动画时 30fps，暂停或等待时降到低频，省 CPU"""
        if self._timer.interval() != ms:
            self._timer.setInterval(ms)


    def _needs_repaint(self) -> bool:
        """本帧是否真的需要重绘

        旧实现每帧无脑 update()：暂停时画面一秒都没变，却照样按 10fps 让 Qt 走完
        整套「半透明窗 + 投影 + 圆角裁剪」的合成；窗口隐藏了也照跑（实测仍有 1.6% CPU）。
        这里逐项问一句「到底有没有东西在动」，没有就一个像素都不画。
        """
        if not self.isVisible():
            return False
        if self.song and self.status == "PLAYING":
            return True                      # 进度 / 逐字 / 黑胶 / 光晕都在动
        # 暂停 / 无歌（静态待机卡，10.1.2.10 静态语义）只在有动画跑时才画：
        # 旧版曾让「等待态呼吸动画」无条件重绘（6.7fps 常驻），而待机卡在商店
        # 审核改静态后已无任何动画元素，这条是无谓的常驻功耗，已删。
        return (self._line_anim.state() == QVariantAnimation.Running
                or self._size_anim.state() == QPropertyAnimation.Running
                or self._pause_anim.state() == QPropertyAnimation.Running
                or self._ctrl_anim.state() == QVariantAnimation.Running)


    def _cursor_global(self) -> QPoint:
        """全局光标位置。单独包一层：测试要打桩（PySide6 原生类型的
        静态方法没法 monkeypatch），轮询逻辑也因此可测。"""
        return QCursor.pos()


    def _reduce_motion(self) -> bool:
        """动效永远开启：保留方法仅为兼容旧调用点，恒返回 False。"""
        return False


    def _stall_watchdog(self):
        """主线程 20s 没出帧 → 把线程栈写进日志（只诊断，不做恢复）。

        142 条线程 / Not Responding 这种事，事后只能看到「日志停在半句」；
        有了这份转储，下一次卡死能直接指出是哪个线程、卡在哪个调用上。
        """
        import sys
        while True:
            time.sleep(5.0)
            try:
                gap = time.monotonic() - (self._last_frame_t or 0.0)
            except Exception:
                continue
            if gap < 20.0:
                continue
            now_m = time.monotonic()
            if now_m - self._stall_dump_t < 60.0:
                continue
            self._stall_dump_t = now_m
            self._stall_dump(gap)
            # 硬恢复：主线程 90s 没出帧才算真死。90 而不是 45：2026-12-14 23:18 那次
# 是各源集体超时、UI 在 46s 时自己恢复了，45s 就把好好的实例杀了。
            if gap >= 90.0 and os.environ.get(
                    "DS_NO_HARD_EXIT", "") not in ("1", "true", "yes"):
                ok = self._spawn_rescuer()
                self._raw_note("主线程已 %.0fs 无帧，判定假死 → 退出并由%s重启"
                               % (gap, "守护进程" if ok else "用户手动"))
                os._exit(3)

    def _spawn_rescuer(self):
        """先把保活守护进程叫起来盯住自己，再退出——否则用户只会看到窗口消失。

        冻结的进程没法自救；`watchdog.exe --watch-pid <pid>` 会在本进程以非 0
        退出后按 3s 起步退避重拉，正好接住这条路。
        """
        try:
            import subprocess
            import sys
            base = os.path.dirname(
                sys.executable if getattr(sys, "frozen", False)
                else os.path.abspath(sys.argv[0]))
            cand = [os.path.join(base, "watchdog.exe"),
                    os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "..", "tools", "watchdog.exe")]
            wd = next((p for p in cand if os.path.exists(p)), None)
            if not wd:
                return False
            env = dict(os.environ)
            env["DESKTOP_LYRICS_SUPERVISED"] = "1"
            subprocess.Popen([os.path.abspath(wd), "--watch-pid", str(os.getpid())],
                             env=env, close_fds=True,
                             creationflags=0x00000008)      # DETACHED_PROCESS
            return True
        except Exception:
            return False

    def _raw_note(self, text):
        """不经过 log() 队列的紧急记录（卡死时 log 通道也可能是堵点）。"""
        try:
            import time as _t
            path = os.path.join(
                os.environ.get("APPDATA", os.path.expanduser("~")),
                "Desktop-sing", "stall.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write("[%s] %s\n" % (_t.strftime("%Y-%m-%d %H:%M:%S"), text))
        except Exception:
            pass

    def _stall_dump(self, gap):
        """把各线程栈直接写到 stall.log：不走 log()、不拿日志锁、限时 3s。"""
        import sys
        deadline = time.monotonic() + 3.0
        names = {t.ident: t.name for t in threading.enumerate()}
        try:
            frames = list(sys._current_frames().items())
        except Exception:
            return
        # 主线程必须排第一个：之前按默认顺序写、最后截断 16 条，主线程恰好被
        # 截掉，只剩一堆 worker 栈（2026-12-14 23:19 的 stall.log 就是这样）。
        main_tid = threading.main_thread().ident
        frames.sort(key=lambda kv: 0 if kv[0] == main_tid else 1)
        out = ["[%s] 主线程已 %.0fs 没有出帧（阶段=%s） → 线程栈"
               % (time.strftime("%Y-%m-%d %H:%M:%S"), gap,
                  (getattr(_env, "UI_PHASE", ["?"])[0]))]
        try:
            for tid, frame in frames:
                if time.monotonic() > deadline:
                    out.append("… 其余线程栈超时省略")
                    break
                name = names.get(tid, "?")
                if name == "stall-watchdog":
                    continue
                try:
                    stack = "".join(traceback.format_stack(frame, limit=14))
                except Exception:
                    continue
                if not any(k in stack for k in ("ui\\", "media\\", "lyrics",
                                                "app\\", "lyrics_overlay",
                                                "ui/", "media/")):
                    continue
                if tid == main_tid:
                    out.append("★主线程(%s):\n%s" % (tid, stack[-1600:]))
                    continue
                out.append("线程 %s(%s):\n%s" % (name, tid, stack[-900:]))
        finally:
            try:
                self._raw_note("\n".join(out[:24]))
            except Exception:
                pass

    def _on_frame(self):
        # 主线程心跳：两次动画帧间隔超过 6s 说明 GUI 线程被什么东西阻塞了
        # （实测 2026-12-14 12:05 二次启动：旧实例 90s 没响应唤醒/接管哨兵，
        # 表现就是「点了没反应」）。只记一次异常间隔，便于事后定位。
        _now_m = time.monotonic()
        if self._last_frame_t and _now_m - self._last_frame_t > 6.0:
            log("主线程停顿 %.1fs（status=%s，曲目=%r）"
                % (_now_m - self._last_frame_t, self.status,
                   (self.song or {}).get("title") or ""))
        self._last_frame_t = _now_m
        # 诊断（DS_STALL_DUMP=1 时开启）：主线程活着就每 2s 重设 faulthandler
        # 的 C 层看门狗。它走独立 C 线程、**不需要 GIL** —— 整进程假死时
        # （连 stall-watchdog 线程都拿不到 GIL、写不出 stall.log）它会每 6s
        # 把所有线程的 Python 栈追加进 faulthandler-stall.log，直接指认谁
        # 占着 GIL / 卡在哪个调用上。不设该环境变量时零开销。
        if os.environ.get("DS_STALL_DUMP", "") in ("1", "true", "yes") \
                and _now_m - getattr(self, "_fh_arm_t", 0.0) >= 2.0:
            self._fh_arm_t = _now_m
            try:
                import faulthandler
                if getattr(self, "_fh_file", None) is None:
                    self._fh_file = open(os.path.join(
                        os.environ.get("APPDATA", os.path.expanduser("~")),
                        "Desktop-sing", "faulthandler-stall.log"),
                        "a", encoding="utf-8")
                faulthandler.dump_traceback_later(6.0, repeat=True,
                                                  file=self._fh_file)
            except Exception:
                pass
        if self._stall_wd is None:
            self._stall_wd = threading.Thread(
                target=self._stall_watchdog, name="stall-watchdog", daemon=True)
            self._stall_wd.start()
        # 悬停淡出靠轮询而不是 leaveEvent（原因见 leaveEvent 注释）：
        # 光标真的出了窗口矩形才开始收胶囊，落在透明间隙上时保持悬停。
        if self._hovered and not self.frameGeometry().contains(self._cursor_global()):
            self._animate_ctrl(0.0)
        self._sig_tick += 1
        if self._sig_tick >= 15:
            self._sig_tick = 0
            if os.path.exists(RESTART_SIG):
                ver = "?"
                try:
                    with open(RESTART_SIG, encoding="utf-8") as f:
                        first = (f.readline() or "").strip()
                    if "ver=" in first:
                        ver = first.split("ver=", 1)[1].split()[0]
                except OSError:
                    pass
                log("收到 v%s 接管请求，当前 v%s 退出让位" % (ver, _win.APP_VERSION))
                try:
                    os.remove(RESTART_SIG)
                except OSError:
                    pass
                self._quit()
                return
        if not self.song:
            # 静态待机卡：无任何动画元素，不重绘；定时器只做低频巡检
            # （restart.sig 接管哨兵 / 悬停收胶囊），重绘全部由事件驱动
            self._set_rate(500)
            if self._needs_repaint():
                self.update()
            return
        pos = self._lyric_pos()
        changed = abs(pos - self._last_frame_pos) > 0.02   # 时间轴动了 → 逐字高亮要跟着动
        self._last_frame_pos = pos
        if self.lines:
            idx = -1
            for i, (t, _) in enumerate(self.lines):
                if t <= pos:
                    idx = i
                else:
                    break
            if idx == -1:
                idx = 0
                current, nxt = self._prelude_texts()
            else:
                current = self.lines[idx][1]
                nxt = self.lines[idx + 1][1] if idx + 1 < len(self.lines) else ""
            # 触发条件必须带上「文本变了」：换歌/重抓词后行号可能相同而文本不同
            if idx != self.cur_idx or current != self._current_text:
                self.cur_idx = idx
                self._current_text = current
                self._next_text = nxt
                self._fill = 0.0
                self._relayout()
                changed = True
                if self.anim_style == "none" or self._reduce_motion():
                    self._line_t = 1.0
                else:
                    self._line_anim.stop()
                    self._line_anim.start()
            # 歌词对齐抽样：每分钟把「播放位置 / 当前行号 / 行首时间 / 文本」
            # 记一条。用户报「歌词和播放对不上」时，这行是唯一能直接对照的证据
            # （行首时间应 ≤ pos，且差值小于一行时长）。
            if self.status == "PLAYING" and _now_m - self._sync_log_t > 60.0:
                self._sync_log_t = _now_m
                try:
                    line_t = float(self.lines[idx][0])
                except (IndexError, TypeError, ValueError):
                    line_t = -1.0
                log("歌词对齐: pos=%.1f 行=%d/%d 行首=%.1f %r"
                    % (pos, idx, len(self.lines), line_t, current[:24]))
        animating = (self._line_anim.state() == QVariantAnimation.Running
                     or self._size_anim.state() == QPropertyAnimation.Running)
        now = time.monotonic()
        dt = min(0.2, now - self._vinyl_ts)
        self._vinyl_ts = now
        if self.style_mode == "vinyl" and self.status == "PLAYING":
            # 33⅓ 转/分 ≈ 200°/s，取 1/8 速更耐看；按真实时间积分，帧率变化也不抖
            self._vinyl_ang = (self._vinyl_ang + dt * 25.0) % 360.0
        if self.glow and self.status == "PLAYING" and not self._reduce_motion():
            self._glow_ph = (self._glow_ph + dt * 0.9) % (math.pi * 2)
        # 逐字高亮是否真的在推进：pos 还没越过当前行最后一个字的结束点。
        # 拿不准（无逐字数据 / 异常）就按「在动」处理，宁可多画也不冻结。
        karaoke_moving = True
        if 0 <= self.cur_idx < len(self.lines):
            w = (self.words or {}).get(self.cur_idx)
            if w:
                try:
                    last_end = max(float(a[0]) + float(a[1]) for a in w)
                    karaoke_moving = pos < last_end
                except (TypeError, ValueError, IndexError):
                    karaoke_moving = True
        if self.status == "PLAYING" or animating:
            if animating or karaoke_moving or self.style_mode == "vinyl":
                self._set_rate(self._frame_ms)
            else:
                # 句间空隙：逐字已唱完，只剩光晕在慢呼吸（0.9rad/s，肉眼无感）。
                # 降到 ~12fps 省 CPU，但取「到下一句的剩余时间」与 80ms 的较小值，
                # 保证在下一句开始前醒来，不会让新句首字延迟点亮。
                ms = 80
                if 0 <= self.cur_idx + 1 < len(self.lines):
                    ms = max(16, min(80,
                                     int((self.lines[self.cur_idx + 1][0] - pos) * 1000)))
                self._set_rate(ms)
        elif self._needs_repaint():
            self._set_rate(100)
        else:
            # 完全静止（暂停且无动画）：定时器只做低频巡检，画面由「变化」驱动重绘
            self._set_rate(250)
        if changed or self._needs_repaint():
            self.update()


    def _line_fraction(self) -> float:
        if self.cur_idx < 0 or self.cur_idx >= len(self.lines):
            return 0.0
        t0 = self.lines[self.cur_idx][0]
        if self.cur_idx + 1 < len(self.lines):
            t1 = self.lines[self.cur_idx + 1][0]
        else:
            end = float(self.song.get("duration") or 0.0)
            t1 = min(t0 + 8.0, end) if end > t0 else t0 + 8.0
        if t1 <= t0:
            return 1.0
        return (self._lyric_pos() - t0) / (t1 - t0)


    def _gap_dim_plan(self, idx: int):
        """本行是不是「后面空了一大段」；是则返回该开始淡化的位置（秒）。

        参照物用**这首歌自己的中位行间隔**，而不是写死的秒数：慢歌一句唱 8 秒很
        正常，快歌 8 秒已经空了三句。只有「本行时长 > max(12s, 中位×2.5)」才认作
        空档——不然正常行也会被淡，那就成了随机闪烁。
        """
        n = len(self.lines)
        if idx < 0 or idx + 1 >= n:
            return None                 # 最后一句：后面没有「该换行」可比，不淡
        try:
            t0 = float(self.lines[idx][0])
            t1 = float(self.lines[idx + 1][0])
        except (TypeError, ValueError, IndexError):
            return None
        span = t1 - t0
        if span <= 0:
            return None
        gaps = sorted(float(self.lines[i + 1][0]) - float(self.lines[i][0])
                      for i in range(n - 1))
        med = gaps[len(gaps) // 2] if gaps else 0.0
        hold = max(GAP_DIM_MIN_HOLD, med * GAP_DIM_SPAN_RATIO)
        if span <= hold:
            return None
        return t0 + hold


    def _gap_dim(self) -> float:
        """当前这句的不透明度系数（1.0 = 不淡）。

        缓存按 (行号, 行数, 本行起始时间) 失效：换行、换歌、重抓词都会变其中一项，
        不必去挂每次 lines 赋值的地方。否则每帧都要排序一次中位间隔（30fps 纯浪费）。
        """
        if self.status != "PLAYING" or not self.lines:
            return 1.0
        try:
            t0 = float(self.lines[self.cur_idx][0])
        except (TypeError, ValueError, IndexError):
            return 1.0
        key = (self.cur_idx, len(self.lines), t0)
        if key != self._gap_key:
            self._gap_key = key
            self._gap_from = self._gap_dim_plan(self.cur_idx)
        if self._gap_from is None:
            return 1.0
        held = self._lyric_pos() - self._gap_from
        if held <= 0:
            return 1.0
        k = _smoothstep(held / GAP_DIM_FADE)
        return 1.0 - (1.0 - GAP_DIM_ALPHA) * k


    def _on_ctrl_anim(self, v):
        if self._ctrl_setting_up:
            # QVariantAnimation 在 setEndValue（甚至 state 还是 Stopped 时）会
            # 同步发一次 valueChanged(起始值)——从 ctrl_t=0 淡入时这个值就是
            # 0.0，旧判定把它当成「淡出结束」，立刻复位 _hovered 并收回 48px
            # 预留行，结果窗口塌回矮高度、胶囊却淡到全不透明，36px 只露出几
            # 像素（用户看到的「控制条只展开一半」）。装弹期间的脉冲一律忽略。
            return
        self._ctrl_t = v
        if v <= 0.0:
            # 胶囊收了，残留的悬停/按压格也要清掉：否则下次展开时那格
            # 一出现就是「被按住」的样子。
            self._hover_cell = -1
            self._flash_cell = -1
        if v <= 0.0 and self._hovered:
            # 悬停结束：等胶囊完全淡出之后才收回底部预留行，
            # 否则胶囊会在收缩过程中叠回歌词上淡出（旧版就是这么闪的）
            self._hovered = False
            self._relayout()
        self.update()


    def _animate_ctrl(self, target: float):
        self._ctrl_setting_up = True
        try:
            self._ctrl_anim.stop()
            self._ctrl_anim.setStartValue(self._ctrl_t)
            self._ctrl_anim.setEndValue(target)
            self._ctrl_anim.start()
        finally:
            self._ctrl_setting_up = False


    def _show_ctrl_if_hover(self):
        if self._hovered:
            self._animate_ctrl(1.0)
