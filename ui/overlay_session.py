# -*- coding: utf-8 -*-
"""播放会话、快捷键与进度校准（``OverlaySessionMixin``）。

从 ``lyrics_overlay.py`` 整体搬出（v2.1.4 结构重构第六刀）：SMTC 会话应用、
媒体键转发与跳转回读、收听统计落盘、全局热键、空闲屏保调度，以及 QQ 音乐
「按界面读数校准进度」的整条链路。

边界：不画、不写配置；对外只通过 self 上的信号（seek_done 等）与托盘通知。
"""

from __future__ import annotations

import asyncio
import threading
import time
import traceback

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QMessageBox, QSystemTrayIcon

import media.song_offset as _song_offset
import media.watcher as _media_w
from app.env import log, to_thread
from app.win_process import idle_seconds, session_locked
from i18n import _tr
from integrations import send_media_command
from media import (_DRIFT_GAIN, _DRIFT_MIN, _DRIFT_STEP, _QQMusicProbe,
                   _calib_is_stale_snapshot, _load_smtc)
from ui.chrome import build_message_box
from ui.saver import AmbientSaver


def seek_took_effect(landed: float, target: float, tol: float = 3.0) -> bool:
    """SMTC 说跳转成功后，用**回读的位置**判断它到底动没动。

    播放器的 SMTC 实现普遍对 ``TryChangePlaybackPosition`` 返回 True 但根本不动
    （QQ 音乐 / 网易云都有），所以「成功」只能以回读位置落进容差为准。
    """
    try:
        return abs(float(landed) - float(target)) <= tol
    except (TypeError, ValueError):
        return False


class OverlaySessionMixin:
    """播放会话与校准。宿主需提供 ``self.watcher`` / ``self.listen_store`` 等实例属性。"""

    def _check_idle(self):
        """空闲到达阈值时自动进入氛围屏保；锁屏时不重复起（Windows 自己会息屏）"""
        if not self.idle_saver or self.saver is not None:
            return
        if session_locked():
            return
        if idle_seconds() >= self.idle_min * 60:
            self.open_saver(auto=True)


    def open_saver(self, auto: bool = False):
        if self.saver is not None:
            self.saver.raise_()
            return
        self.saver = AmbientSaver(self)
        self.saver.finished.connect(self._on_saver_closed)
        self.saver.start()
        if not auto:
            self._notify(_tr("桌面歌词"), _tr("氛围屏保已开启 · 按任意键或点击退出"),
                                  QSystemTrayIcon.Information, 1800)


    def _on_saver_closed(self):
        self.saver = None


    def close_saver(self):
        if self.saver is not None:
            self.saver.finish()


    def media_command(self, cmd: str):
        # 播放 / 暂停走系统媒体键，第三方播放器（QQ 音乐等）从收到键到真正暂停
        # 有几十~几百 ms 延迟；这期间 SMTC 仍报 PLAYING，_apply_tick 会继续外推，
        # 用户看到「按了暂停，进度 / 歌词还往前跑一段」。这里在按下的瞬间乐观冻结
        # 进度显示，让「按下即停」，等播放器确认暂停后再交回原链路。
        if cmd == "toggle" and self.song is not None and self.status == "PLAYING":
            self._pause_hold_until = time.monotonic() + 1.5
            self.update()
        else:
            self._pause_hold_until = 0.0   # 非「暂停」方向的按键：清掉残留窗口
        send_media_command(cmd)


    def seek(self, seconds: float):
        """Seek the current SMTC session，并**回读确认**它真的动了。

        为什么必须确认：SMTC 的 try_change_playback_position_async 会撒谎 ——
        实测 QQ 音乐返回 True 却完全不动（位置继续按原速推进）。旧实现无条件
        接着调 note_seek(target)，锚点跳到目标而音乐还在原处，歌词就此错位，
        直到下一次自动校准才回来。宁可不跳，也不能把锚点挪到假位置上。
        """
        target = max(0.0, float(seconds or 0.0))

        def work():
            if not _load_smtc():
                return

            async def run():
                mgr = await asyncio.wait_for(_media_w.MediaManager.request_async(), 20.0)
                session = mgr.get_current_session()
                if session is None:
                    self.seek_done.emit({"ok": False, "reason": "no-session",
                                         "target": target})
                    return

                def pos_now():
                    v = session.get_timeline_properties().position
                    return (v.total_seconds() if hasattr(v, "total_seconds")
                            else float(v) / 10_000_000.0)

                before = pos_now()
                ticks = int(round(target * 10_000_000.0))
                ok = await asyncio.wait_for(
                    session.try_change_playback_position_async(ticks), 8.0)
                if not ok:
                    self.seek_done.emit({"ok": False, "reason": "rejected",
                                         "target": target})
                    return
                # 回读：给播放器最多 ~1.5s 落地，看位置有没有真的落到目标附近
                landed = before
                for _ in range(6):
                    await asyncio.sleep(0.25)
                    landed = pos_now()
                    if seek_took_effect(landed, target):
                        break
                moved = seek_took_effect(landed, target)
                if not moved and self._qq_click_seek_on():
                    # SMTC 对 QQ 音乐是假成功：位置根本没动。退而求其次，
                    # 直接按比例点它自己界面上的进度条，再用它界面的时间回验。
                    try:
                        res = await to_thread(self._qq_click_seek, target)
                        if res.get("ok"):
                            moved = True
                            landed = float(res.get("after") or target)
                        else:
                            log("QQ 点击跳转未生效：%s（点击 %s）"
                                % (res.get("reason"), res.get("bar")))
                    except Exception:
                        log("QQ 点击跳转异常:\n" + traceback.format_exc())
                if not moved and self._hotkey_seek_cfg():
                    # 第三级兜底：给支持快进/快退快捷键的播放器发按键逼近。
                    # 默认关闭（config 里没有 hotkey_seek 就完全不触发）。
                    try:
                        cfg = self._hotkey_seek_cfg()
                        res = await to_thread(
                            self._hotkey_seek, landed, target, cfg)
                        if res.get("ok"):
                            for _ in range(6):
                                await asyncio.sleep(0.25)
                                landed = pos_now()
                                if seek_took_effect(landed, target):
                                    break
                            moved = seek_took_effect(landed, target)
                        else:
                            log("快捷键 seek 未生效：%s" % res.get("reason"))
                    except Exception:
                        log("快捷键 seek 异常:\n" + traceback.format_exc())
                if moved:
                    try:
                        self.watcher.note_seek(landed)
                    except Exception:
                        log("note_seek failed:\n" + traceback.format_exc())
                self.seek_done.emit({"ok": moved, "reason": "" if moved else "ignored",
                                     "target": target, "landed": landed})

            try:
                asyncio.run(run())
            except Exception:
                log("seek failed:\n" + traceback.format_exc())
                self.seek_done.emit({"ok": False, "reason": "exception",
                                     "target": target})

        threading.Thread(target=work, daemon=True).start()


    def _on_seek_done(self, res):
        """主线程：跳转结果。播放器不认系统级跳转时说清楚，别静默失败。"""
        if not isinstance(res, dict) or res.get("ok"):
            return
        reason = res.get("reason") or ""
        if reason == "no-session":
            msg = _tr("当前没有可跳转的播放器")
        elif reason == "ignored":
            msg = _tr("这个播放器不接受系统进度跳转（请直接在播放器里拖）")
        else:
            msg = _tr("进度跳转失败，请稍后再试")
        log("seek 未生效：reason=%s target=%.1fs landed=%s"
            % (reason, float(res.get("target") or 0.0),
               res.get("landed")))
        self._notify(_tr("桌面歌词"), msg, QSystemTrayIcon.Information, 2600)


    def _apply_media(self, info):
        if (info and self.song and info.get("cover")
                and not self.song.get("cover")
                and (self.song.get("title") or "") == (info.get("title") or "")
                and (self.song.get("artist") or "") == (info.get("artist") or "")):
            self.song["cover"] = info["cover"]
            pix = QPixmap()
            if pix.loadFromData(info["cover"]):
                self.cover_pix = pix
                self._cover_scaled = None
                self._vinyl_pix = None
                self._resolve_accent()
                self._relayout()
                if self.main_player is not None:
                    try:
                        self.main_player.on_track_changed()
                    except Exception:
                        log("player cover refresh failed:\n" + traceback.format_exc())
            return
        if info is None:
            # **先推进代次，再动任何状态**：媒体被清空（播放器退出/停播/切走）
            # 的那一刻，所有旧媒体上下文启动的异步工作（取词 worker、封面补发、
            # 复审重取、自动重试）都必须立即失效。_req_id 原先只在 _start_fetch
            # 里自增，而这条路径不走 _start_fetch —— 上一首的 worker 回来时
            # req_id 仍然匹配，会把旧歌词回填到「已就绪」的界面上，甚至弹出
            # 错配气泡（此时 self.song 是 None，文案还会退化成「没找到 当前歌手
            # 的《空标题》版本」）。这里显式作废，且清空旧曲的候选表。
            self._req_id += 1
        try:
            self.listen_tracker.on_media(info)
        except Exception:
            log("listening tracker media failed:\n" + traceback.format_exc())
        if info is None:
            self._retry_timer.stop()      # 停止播放：待定的自动重试作废
            self._storm_timer.stop()      # 换歌风暴的待抓词也作废（没有歌了）
            self._media_storm["pending"] = None
            self._media_storm["ts"] = 0.0
            self._retry_count = 0
            self.song = None
            self.cover_pix = None
            self.lines = []
            self.words = {}
            self.trans = []
            self.roma = []
            self._lyric_raw = ([], {}, [], [])
            self._lyric_candidates = []
            self._net_down = False
            self.singer_mismatch = False
            self._trans_map = {}
            self._roma_map = {}
            self._reset_line_state()
            self.duration = 0.0
            self.status = "CLOSED"
            self._spans_cache.clear()
            self.tray.setToolTip(_tr("桌面歌词：已就绪（等待播放）"))
            self._apply_pause_opacity()
            self._relayout()
            return
        # 换歌风暴判定：距上一次换歌 <2s 视为「还不稳定」——只更新界面，
        # 把抓词推迟到最后一次换歌之后 4s。正常单次换歌（>2s 间隔）不受影响。
        now_m = time.monotonic()
        _st = self._media_storm
        storm = bool(_st["ts"]) and (now_m - _st["ts"]) < 2.0
        if storm:
            _st["until"] = now_m + 4.0
            _st["pending"] = dict(info)
            self._storm_timer.start(4000)
            if now_m - self._storm_log_t > 10.0:
                self._storm_log_t = now_m
                log("换歌风暴：%.1fs 内再次换歌，暂缓抓词（%r - %r）"
                    % (now_m - _st["ts"], info.get("title"), info.get("artist")))
        else:
            _st["pending"] = None
        _st["ts"] = now_m
        self.song = info
        self.lines = []
        self.words = {}
        self.trans = []
        self.roma = []
        self._lyric_raw = ([], {}, [], [])
        self.singer_mismatch = False
        self._trans_map = {}
        self._roma_map = {}
        self._reset_line_state()
        self._fill = 0.0
        # 换曲瞬间 info 里的时长经常还是上一首的（QQ 实测：新歌 375s 却报 226s）。
        # 这里先原样接住（总比留着上一首的旧值强），真值到了由
        # _apply_tick 的复审兜底；复审状态也按新歌清零。
        try:
            self.duration = max(0.0, float(info.get("duration") or 0.0))
        except (TypeError, ValueError):
            self.duration = 0.0
        self._fit_key = None
        self._fit_dur = 0.0
        self._refit_req = None
        self._refit_old = None
        # 换歌：清掉上一首的连续性基准，下一拍必然硬对齐（否则新歌会继承
        # 上一首残留的超前量）。观测计数一并复位，日志节流才会重新生效。
        self._last_tick_pos = None
        self._frozen_report = False
        self._multi_rewind_logged = False
        # 「播放器自己循环重报」识别用（见 _rewind_is_loop）
        self._rewind_key = None
        self._rewind_ts = 0.0
        self._rewind_count = 0
        self._loop_rewind_logged = False
        self._calib_smtc_pos = None
        self._pause_hold_until = 0.0
        self._calib_blocked_logged = False
        self._drift_n = 0
        self._bad_dur = False
        self._spans_cache.clear()
        # 这首歌上次调过的偏移，换歌时自动套回来。
        self.song_offset = _song_offset.get(info, info.get("duration"))
        if info.get("cover"):
            pix = QPixmap()
            if pix.loadFromData(info["cover"]):
                self.cover_pix = pix
            else:
                self.cover_pix = None
        else:
            self.cover_pix = None
        self._cover_scaled = None
        self._vinyl_pix = None
        self._resolve_accent()
        self.tray.setToolTip(_tr("桌面歌词：%s - %s") % (info.get("title"), info.get("artist")))
        self._relayout()
        if not storm:
            self._start_fetch(info)
        if self.main_player is not None:
            try:
                self.main_player.on_track_changed()
            except Exception:
                log("player window media refresh failed:\n" + traceback.format_exc())


    def _flush_storm(self):
        """换歌风暴停稳后，只按当前这一首抓一次词。"""
        pending = self._media_storm.get("pending")
        self._media_storm["pending"] = None
        if not pending or not self.song:
            return
        if ((pending.get("title") or "") != (self.song.get("title") or "")
                or (pending.get("artist") or "") != (self.song.get("artist") or "")):
            return          # 期间又换歌了（或已停播），这份结果作废
        log("换歌风暴结束，开始抓词：%r - %r"
            % (pending.get("title"), pending.get("artist")))
        self._start_fetch(pending)

    def _rewind_is_loop(self, pos, now) -> bool:
        """同一首歌在两分钟内又报回到开头 —— 判定为播放器自己循环重报。

        依据：2026-12-15 00:27~00:29 无人操作期间，同一条 electron 会话把位置
        92.4→0.2、15.2→0.0 各报了一次，每次后面都接着 1.7、1.9 正常前进。
        真用户 seek 一般不会在 0~3 秒处反复出现两次以上；而认了这种回退，
        歌词就被拽回开头，与仍在播放的音频彻底错开（正是用户报的「对不上」）。
        """
        if getattr(self, "_rewind_key", None) is None or getattr(self, "_rewind_count", 0) < 1:
            return False
        try:
            key = (self.song.get("title") or "", self.song.get("artist") or "")
        except Exception:
            return False
        return (key == self._rewind_key
                and (now - getattr(self, "_rewind_ts", 0.0)) < 120.0
                and pos <= 3.0 and (self._last_tick_pos or 0.0) >= 20.0)


    def _note_rewind(self, pos, now):
        """记一次真正的回退（硬对齐），供 _rewind_is_loop 判断是否在循环重报。"""
        try:
            key = (self.song.get("title") or "", self.song.get("artist") or "")
        except Exception:
            key = None
        if key != getattr(self, "_rewind_key", None) or \
                (now - getattr(self, "_rewind_ts", 0.0)) >= 120.0:
            self._rewind_count = 1
        else:
            self._rewind_count = getattr(self, "_rewind_count", 0) + 1
        self._rewind_key = key
        self._rewind_ts = now


    def _apply_tick(self, pos, duration, status):
        """播放器进度回调（播放中约 0.12s 一次，暂停约 0.5s 一次）。

        歌词/进度条都从 anchor 外推出实时值（_current_pos），而不是直接用播放器
        每条原始 pos —— 这样歌词在两次 tick 之间也平滑走字、进度条平滑前进。
        watcher 发出的 pos 经 `_live_pos` 直传（已是播放器给的当前进度本身——
        v2.4.9 曾在这里按 (now - last_updated_time) 外推，反而因双重计数把歌词
        整体带快、连默认主题都不同步；v2.4.12 回退为直传）。SMTC「position 是快照」
        的语义由本方法的锚点外推换算成平滑实时进度，冻结/抖跳统一在此处理，源头无需补偿。
        但部分播放器（尤其网易云 SMTC）的 position 仍会在 0~0.5s 抖动甚至来回跳，
        导致歌词"一格一格跳"。这里做连续性校正，规则按「证据强度」从硬到软：
          · 换歌（_last_tick_pos 被置 None）/ 向前跳变 >2.5s / 上报自身回退 >2s
            → 硬对齐到上报值。这三类都是播放器真的改写了位置；
          · **上报冻结**（值纹丝不动且已落后外推）→ 忽略本次上报继续外推。
            否则本地外推每超前 2.5s 就被拽回冻结值一次，进度变成原地锯齿——
            时间不走、高亮反复点亮行首几个字又弹回，正是「卡住」的来源；
          · 偏差在抖动带内（≤1s）→ 不动，避免每拍都微调反而抖；
          · 其余（上报在变、但和我们的外推差 1~8s）→ 按拍**软对齐**：上报既然在变，
            它就是真实进度的权威观测，本拍最多回挪 0.5s，几拍内收敛。
            ⚠️ 早期这里是「什么都不做」，于是一次短暂落后就变成**永久**超前
            （2026-11-15 与 QQ 桌面歌词同框实测：《这就是爱情》稳定超前 4.3s）。
        """
        try:
            self.listen_tracker.on_tick(pos, duration, status)
        except Exception:
            pass
        prev = self.status
        # 总时长脏数据防护：实测 QQ音乐 播《The Campfire》时 end_time 只报 34.5s，
        # 而 position 已到 127.7s —— 采信它会把时间显示成「2:07 / 0:34」、进度条
        # 永远满格。位置本身就是「已播放了多少」，比 end_time 更硬：pos 明显超过
        # dur 就说明这个 dur 不可用（置 0 = 不显示总时长）。
        if duration > 0 and pos > duration + 2.0:
            if not self._bad_dur:
                self._bad_dur = True
                log("播放器上报的总时长不可信（duration=%.1fs < 已播放 %.1fs），"
                    "本次不显示总时长" % (duration, pos))
            duration = 0.0
            self.duration = 0.0
        else:
            self.duration = duration if duration > 0 else self.duration
            if duration > 0:
                self._bad_dur = False
        # 真时长到位（或被改写）后复审一次已加载的歌词：换曲瞬间拿到上一首的
        # 时长时，选出来的词整首对不上，只有这里是「真值」到达的时刻。
        self._maybe_audit_lyric_fit(self.duration, source="时长到位")
        self.status = status
        now = time.monotonic()

        # 乐观暂停：刚按下暂停、第三方播放器还没真正停下（SMTC 仍报 PLAYING），
        # 期间继续外推就是「按了暂停进度还往前走」。把锚点推进到按下那一刻的
        # 显示值后冻结，并本地视为已暂停（触发暂停淡出），等真实暂停到来再收口。
        if (self._pause_hold_until and now < self._pause_hold_until
                and status == "PLAYING" and prev == "PLAYING"):
            self.anchor_pos = self._current_pos()
            self.anchor_ts = now
            self._last_tick_pos = pos
            self.status = "PAUSED"
            self._apply_pause_opacity()
            return

        da = self._last_tick_pos is None
        if not da and self.status == "PLAYING":
            dt = now - self.anchor_ts
            expect = self.anchor_pos + dt if self.anchor_ts else pos
            err = pos - expect
            # 上报冻结：上报值纹丝不动、且已落后本地外推 → 忽略，继续外推
            if abs(pos - self._last_tick_pos) < 0.1 and err < -1.0:
                if not self._frozen_report:
                    self._frozen_report = True
                    log("播放器位置上报冻结（status=%s 值停在 %.1f，落后外推 %.1fs），忽略上报继续外推"
                        % (status, pos, -err))
                self._last_tick_pos = pos
                if status != prev:
                    self._apply_pause_opacity()
                return
            if self._frozen_report:
                self._frozen_report = False
                log("播放器位置上报恢复: pos=%.1f" % pos)
            # 上报自己往回退（相邻两拍差 >2s）：这是 seek 回退 / 换曲重来，与我们的
            # 外推无关，直接硬对齐。原来只有 err<-8 才硬对齐，实测换曲瞬间上报先从
            # 旧值 4.2 掉到 1.3（err 仅 -4.4），于是被软对齐磨了 2 秒才回到位。
            if pos < self._last_tick_pos - 2.0:
                # 同一播放器开了多个窗口时，SMTC 里会同时挂着几条会话，其中一条
                # 可能每秒换歌、位置永远 0~3s。那种「回退」不是用户 seek，跟着
                # 硬对齐就是每秒把歌词拽回开头（用户眼里＝播放和歌词对不上）。
                # 多实例期间只认前进，回退一律忽略并继续外推。
                multi = int(getattr(getattr(self, "watcher", None),
                                    "multi_instance_count", 0) or 0)
                if multi >= 2:
                    if not self._multi_rewind_logged:
                        self._multi_rewind_logged = True
                        log("多实例在播：忽略上报回退 %.1fs（%.1f→%.1f），"
                            "继续按本机时钟走"
                            % (self._last_tick_pos - pos,
                               self._last_tick_pos, pos))
                elif self._rewind_is_loop(pos, now):
                    # 同一条会话自己反复把位置报回 0（醉里音乐 2026-12-15 00:28
                    # 实测：92.4→0.2、15.2→0.0，两分钟内两次，期间无人操作）。
                    # 那不是用户 seek，认了就把歌词拽回开头，跟正在放的音频彻底错开。
                    if not self._loop_rewind_logged:
                        self._loop_rewind_logged = True
                        log("上报位置反复归零（疑似播放器自己循环重报），"
                            "本次忽略回退，继续按本机时钟走")
                else:
                    da = True
                    self._note_rewind(pos, now)
                    log("播放器上报回退 %.1fs（%.1f→%.1f），按新位置硬对齐"
                        % (self._last_tick_pos - pos, self._last_tick_pos, pos))
            # 只要 SMTC 还停在校准时的那个旧快照上就一律忽略它（不设时限：
            # 僵死可能持续几分钟）；值一变就自动交回原链路。
            guard = _calib_is_stale_snapshot(pos, self._calib_smtc_pos)
            if self._calib_smtc_pos is not None and not guard:
                # SMTC 已恢复上报（或用户 seek）：旧快照判定永久作废，
                # 防止以后恰好回到同一个数值时又被误当僵死。
                self._calib_smtc_pos = None
            if guard and not self._calib_blocked_logged:
                self._calib_blocked_logged = True
                log("校准后忽略 SMTC 旧快照（上报 %.1f 外推 %.1f，差 %+.1fs）"
                    % (pos, expect, err))
            if err > 2.5:
                if not guard:
                    da = True          # 向前跳变：硬对齐
            elif err < -8.0:
                if not guard:
                    da = True          # 大幅回退：硬对齐
            elif abs(err) > _DRIFT_MIN:
                # 软对齐：冻结分支已在上面 return，走到这里说明上报**在变**，
                # 它就是真实进度的权威观测，本地外推只是两拍之间的插值。
                # 不在这里收敛，任何一次短暂落后都会变成永久超前（见常量注释）。
                if not guard:
                    step = min(abs(err) * _DRIFT_GAIN, _DRIFT_STEP)
                    cur = self.anchor_pos + (now - self.anchor_ts)
                    self.anchor_pos = cur - step if err < 0 else cur + step
                    self.anchor_ts = now
                    self._drift_n += 1
                    if self._drift_n in (1, 6, 20):      # 只记头几拍，不刷屏
                        log("歌词位置软对齐（第%d拍）：上报 %.1f 外推 %.1f 差 %+.1fs，回挪 %.2fs"
                            % (self._drift_n, pos, cur, err, step))
        elif self.status != "PLAYING":
            # 暂停/停止：直接锁死，不随时间走。
            # 乐观暂停窗口内收到的「真实暂停」：保持按下时冻结的位置，不要跳到
            # 播放器响应延迟之后的 pos（否则会出现「停住后又往前跳一下」）。
            if self._pause_hold_until and now < self._pause_hold_until:
                self._pause_hold_until = 0.0
                self._last_tick_pos = pos
                if status != prev:
                    self._apply_pause_opacity()
                return
            # 例外：刚手动校准过、SMTC 还停在旧值 → 保留校准后的锚点。
            stale = _calib_is_stale_snapshot(pos, self._calib_smtc_pos)
            if not stale:
                if self._calib_smtc_pos is not None:
                    self._calib_smtc_pos = None   # 值变了：旧快照判定作废
                self.anchor_pos = pos
                self.anchor_ts = now
        if da:
            self.anchor_pos = pos
            self.anchor_ts = now
        self._last_tick_pos = pos
        if status != prev:
            self._apply_pause_opacity()


    def _flush_listening(self):
        """把当前会话的增量写进本机统计，并让打开着的播放器刷新小结。"""
        try:
            self.listen_tracker.flush()
        except Exception:
            log("listening periodic flush failed:\n" + traceback.format_exc())
            return
        player = getattr(self, "main_player", None)
        if player is None:
            return
        try:
            player.refresh_listening()
        except Exception:
            log("listening refresh failed:\n" + traceback.format_exc())


    def _setup_hotkeys(self, notify: bool = False):
        if not self.hotkeys_on:
            self.hotkeys.unregister()
            return
        if self.hotkeys.register() and notify:
            # 注册在后台线程完成，稍等再汇报结果
            QTimer.singleShot(900, self._report_hotkeys)


    def _report_hotkeys(self):
        n = len(self.hotkeys._ids)
        busy = self.hotkeys._failed
        if n == 0:
            msg = "全局快捷键未能启用（组合键被其它程序占用）"
        elif busy:
            msg = "已启用 %d 项；%s 被占用" % (n, " ".join(busy))
        else:
            msg = "全局快捷键已启用（共 %d 项：Ctrl+Alt+P 播放 / 暂停）" % n
        self._notify(_tr("桌面歌词"), msg, QSystemTrayIcon.Information, 2600)


    def _on_hotkey(self, act: str):
        if act == "toggle":
            self.media_command("toggle")
        elif act == "prev":
            self.media_command("prev")
        elif act == "next":
            self.media_command("next")
        elif act == "early":
            self.set_offset(self.offset + 0.5)
        elif act == "late":
            self.set_offset(self.offset - 0.5)
        elif act == "show":
            self._toggle_visible()
        elif act == "panel":
            self._open_settings(standalone=True)
        elif act == "player":
            self._open_player()
        elif act == "style":
            self._toggle_style()
        elif act == "mode":
            self._toggle_display_mode()
        elif act == "lock":
            self._toggle_lock()
        elif act == "saver":
            self.open_saver()


    def _hotkey_seek_cfg(self):
        """快捷键 seek 配置；没配 / 未启用 / 非 QQ → 返回 None（不触发）。"""
        cfg = self.cfg.get("hotkey_seek")
        if (isinstance(cfg, dict) and cfg.get("enabled", True)
                and "qqmusic" in ((self.song or {}).get("source") or "").lower()):
            return cfg
        return None


    def _hotkey_seek(self, current, target, cfg):
        """发快进/快退按键逼近 target。只在 QQ 在前台时才发，避免打错窗口。"""
        import ctypes
        import ctypes.wintypes as wt
        import media.hotkey_seek as _hk
        import media.qq_seek as _qs
        pid = _qs._qq_pid()

        def is_fg():
            u = ctypes.windll.user32
            h = u.GetForegroundWindow()
            p = wt.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(p))
            return bool(pid) and p.value == pid

        return _hk.hotkey_seek(cfg, current, target, is_fg)


    def _qq_click_seek_on(self):
        """要不要在 SMTC seek 假成功之后尝试点 QQ 的进度条。

        config.json 里 ``"qq_click_seek": false`` 可关掉。只在当前音源确实是
        QQ 音乐时启用，别的播放器不受影响。
        """
        if not bool(self.cfg.get("qq_click_seek", False)):
            return False
        return "qqmusic" in ((self.song or {}).get("source") or "").lower()


    def _qq_click_seek(self, target):
        """按比例点击 QQ 进度条；在采集线程之外跑（会阻塞几百毫秒）。"""
        import media.qq_seek as _qq_seek
        dur = float(self.duration or 0.0)
        if dur <= 0:
            return {"ok": False, "reason": "no-duration"}
        return _qq_seek.click_seek(target / dur, duration=dur)


    def read_qq_queue(self) -> dict:
        """读取 QQ 音乐「播放队列」的可见行（调用方应在后台线程里用）。"""
        return _QQMusicProbe().read_queue(8.0)


    def play_qq_queue(self, track) -> dict:
        """点击队列行的播放按钮，让 QQ 音乐切到该曲（调用方放在后台线程）。"""
        track = track or {}
        return _QQMusicProbe().play_queue_item(track.get("title") or "",
                                               track.get("artist") or "")


    def _calibrate_from_qq(self):
        """菜单入口：后台只读一次 QQ 音乐进度，回到主线程再确认。

        为什么不在主线程直接读：UIA 跨进程调用最坏会阻塞数百毫秒，商店版还可能
        被沙箱拒绝。这里一律丢给独立线程，UI 立刻返回；失败什么都不改。
        """
        log("QQ 进度校准：菜单触发（status=%s, song=%r, busy=%s）"
            % (self.status, (self.song or {}).get("title"), self._probe_busy))
        # busy 兜底：探针线程若在极端情况下没回来，15 秒后允许重新发起，
        # 否则一次异常就会让菜单永久失效。
        if self._probe_busy and time.monotonic() - self._probe_started < 15.0:
            return
        self._probe_busy = False
        if not self.song or self.status not in ("PLAYING", "PAUSED"):
            self._notify(_tr("桌面歌词"),
                                  _tr("当前没有正在播放的歌曲，无法校准"),
                                  QSystemTrayIcon.Information, 2000)
            return
        # 当前显示的不是 QQ 音乐就不该拿 QQ 的进度来校准（2026-12-02 实测：
        # 网易云在放，QQ 音乐停在 0:48，点这一项会把歌词整体拽错 11 秒，
        # 还弹出一个和曲目完全无关的确认框）。
        src = ((self.song or {}).get("source") or "").lower()
        if "qqmusic" not in src:
            who = (self.song or {}).get("source") or _tr("其它播放器")
            log("QQ 进度校准跳过：当前源是 %r，不是 QQ 音乐" % src)
            self._notify(_tr("桌面歌词"),
                         _tr("当前播的是 %s，不需要按播放器校准") % who,
                         QSystemTrayIcon.Information, 2600)
            return
        self._probe_busy = True
        self._probe_started = time.monotonic()
        self._notify(_tr("桌面歌词"),
                              _tr("正在读取播放器进度…"),
                              QSystemTrayIcon.Information, 1500)
        expected = ((self.song or {}).get("title") or "",
                    (self.song or {}).get("artist") or "")

        def worker():
            try:
                res = _QQMusicProbe().read(
                    timeout=5.0,
                    duration_hint=float(self.duration or 0.0),
                    playing=(self.status == "PLAYING"))
            except Exception:
                log("QQ 进度校准失败:\n" + traceback.format_exc())
                res = {"ok": False, "reason": "exception"}
            res["expected"] = expected
            self.probe_done.emit(res)

        threading.Thread(target=worker, daemon=True, name="qq-calib").start()


    @staticmethod
    def qq_autocal_decision(res, song, duration, cur_pos, now_mono,
                            drift_limit=2.0):
        """自动校准该不该套用这次探针结果，返回 ``(apply, target, reason)``。

        判定完全沿用「从 QQ 音乐校准进度」那条手动链路的门槛：歌曲身份一致、
        总时长一致、补上采样延迟、最小偏差。自动校准只是省掉「点确认」这一步，
        绝不放宽任何一条 —— 误校比不校更糟（歌词会整体跳走一截）。
        """
        if not isinstance(res, dict) or not res.get("ok"):
            return False, 0.0, (res or {}).get("reason") or "not-ok"
        expected = res.get("expected") or ("", "")
        if expected != ((song or {}).get("title") or "",
                        (song or {}).get("artist") or ""):
            return False, 0.0, "song-changed"
        qq_dur = float(res.get("duration") or 0.0)
        if qq_dur > 0 and duration > 0 and abs(qq_dur - duration) > 8.0:
            return False, 0.0, "duration-mismatch"
        at = float(res.get("at") or now_mono)
        target = float(res.get("pos") or 0.0) + max(0.0, now_mono - at)
        if abs(target - cur_pos) < drift_limit:
            return False, target, "aligned"
        return True, target, "drift"


    def _maybe_auto_calibrate(self):
        """QQ 音乐：定期用「播放器自己界面上的进度」把锚点拉回来。

        为什么必须这么做：QQ 音乐的 SMTC 会双向撒谎 —— 报 PAUSED 其实在放
        （2026-11-12 实测位置冻在 104.7s）、报 PLAYING 其实已停、位置偶尔整体
        偏几秒。它自己界面上的时间是与这些声明**无关**的唯一真相，手动校准
        早就这么用了；这里把它变成常驻自愈，否则用户得反复点菜单。

        代价是每 30 秒一次 UIA 读取（探针自带独立 STA 线程 + 超时 + 令牌闸门，
        卡死只会超时，不会拖住采集线程或界面）。
        """
        if not getattr(self, "_qc_enabled", True):
            return
        if self.status != "PLAYING":
            return
        if "qqmusic" not in ((self.song or {}).get("source") or "").lower():
            return
        if self._probe_busy or self._qc_busy:
            return
        now = time.monotonic()
        if now - self._qc_last < 30.0:
            return
        self._qc_last = now
        # 复审优先（用户点名的「探针不管歌词配不配」）：先做纯本地检查，命中就
        # 走和 _apply_tick 相同的后台重取。这里**不额外增加** UIA 读取次数。
        self._maybe_audit_lyric_fit(float(self.duration or 0.0), source="巡回复审")
        self._qc_busy = True
        expected = ((self.song or {}).get("title") or "",
                    (self.song or {}).get("artist") or "")
        dur = float(self.duration or 0.0)

        def worker():
            try:
                res = _QQMusicProbe().read(
                    timeout=4.0, duration_hint=dur, playing=True)
            except Exception:
                log("QQ 自动校准探针失败:\n" + traceback.format_exc())
                res = {"ok": False, "reason": "exception"}
            res["expected"] = expected
            self.autocal_done.emit(res)

        threading.Thread(target=worker, daemon=True,
                         name="qq-autocal").start()


    def _on_autocal_done(self, res):
        """主线程：套用自动校准结果（绝不弹窗）。"""
        self._qc_busy = False
        cur = self._current_pos()
        apply, target, reason = self.qq_autocal_decision(
            res, self.song, float(self.duration or 0.0), cur, time.monotonic())
        now = time.monotonic()
        if apply:
            log("QQ 自动校准：界面 %.1fs vs 当前 %.1fs（差 %+.1fs）→ 硬对齐"
                % (target, cur, target - cur))
            self._qc_log_last = now
            self._apply_calibration(target, label="自动校准")
            return
        # 没纠正也要留下「它确实跑过、量到多少」的证据：否则偏差本来就小的时候
        # 日志一片安静，用户完全无法判断自动校准有没有在工作。节流 60 秒。
        if reason in ("busy", "timeout"):
            return                       # 探针忙/超时属于正常噪音，不记
        if now - self._qc_log_last < 60.0:
            return
        self._qc_log_last = now
        probe_pos = float((res or {}).get("pos") or 0.0)
        if reason == "aligned":
            log("QQ 自动校准检查：界面 %.1fs vs 当前 %.1fs（差 %+.1fs）→ 已对齐，不动"
                % (probe_pos, cur, probe_pos - cur))
        else:
            log("QQ 自动校准未采用：%s（界面约 %.1fs / 当前 %.1fs / 时长 %.1f vs %.1f）"
                % (reason, probe_pos, cur, float((res or {}).get("duration") or 0.0),
                   float(self.duration or 0.0)))


    def _on_probe_done(self, res):
        """主线程：展示候选值，用户确认后才改锚点。"""
        self._probe_busy = False
        if not isinstance(res, dict) or not res.get("ok"):
            reason = (res or {}).get("reason") if isinstance(res, dict) else ""
            msg = {
                "no-window": _tr("没有找到播放器窗口（可能已收进托盘）"),
                "timeout": _tr("读取播放器超时，请稍后再试"),
                "ambiguous": _tr("播放器进度暂时无法确定（暂停或页面在动）"),
                "few-times": _tr("播放器界面没有显示进度时间"),
                "no-duration": _tr("当前歌曲总时长未知，暂时无法用进度条校准"),
                "capture": _tr("播放器窗口最小化或无法截取，请展开窗口后重试"),
                "no-bar": _tr("没有找到播放器进度条，请切换到播放页后重试"),
                "bar-unreadable": _tr("播放器进度条暂时无法识别，请重试"),
                "bar-stalled": _tr("播放器进度条没有移动，请确认正在播放"),
                "com-init": _tr("系统组件不可用，无法读取播放器进度"),
                "uia-create": _tr("系统组件不可用，无法读取播放器进度"),
                "busy": _tr("上一次读取尚未结束，请稍后再试"),
            }.get(reason, _tr("读取失败，请稍后再试"))
            log("QQ 进度校准未完成：reason=%s" % reason)
            self._notify(_tr("桌面歌词"), msg,
                                  QSystemTrayIcon.Information, 2600)
            return
        # 采样期间切了歌：这次结果对应的是上一首，直接作废，绝不能套到新歌上
        expected = res.get("expected") or ("", "")
        if expected != ((self.song or {}).get("title") or "",
                        (self.song or {}).get("artist") or ""):
            log("QQ 进度校准作废：采样期间歌曲已切换")
            self._notify(_tr("桌面歌词"),
                                  _tr("读取期间歌曲已切换，请重新校准"),
                                  QSystemTrayIcon.Information, 2400)
            return
        qq_pos = float(res.get("pos") or 0.0)
        qq_dur = float(res.get("duration") or 0.0)
        if qq_dur > 0 and self.duration > 0 and abs(qq_dur - self.duration) > 8.0:
            # 总时长对不上，说明读到的可能是另一个窗口/另一首歌：宁可放弃
            log("QQ 进度校准作废：总时长不符（QQ %.1fs vs SMTC %.1fs）"
                % (qq_dur, self.duration))
            self._notify(_tr("桌面歌词"),
                                  _tr("播放器的歌曲与当前歌词不一致，未校准"),
                                  QSystemTrayIcon.Information, 2600)
            return
        # 探针结果里的 at 是采样时的单调时钟：补上回到主线程这段延迟
        elapsed = max(0.0, time.monotonic() - float(res.get("at") or time.monotonic()))
        qq_pos += elapsed
        cur = self._current_pos()
        diff = qq_pos - cur
        if abs(diff) < 0.8:
            self._notify(_tr("桌面歌词"),
                                  _tr("进度已经对齐（差 %.1fs），无需校准") % diff,
                                  QSystemTrayIcon.Information, 2200)
            return
        if self._calib_dialog(qq_pos, qq_dur, cur, diff):
            self._apply_calibration(qq_pos)


    def _build_calib_dialog(self, qq_pos: float, qq_dur: float,
                            cur: float, diff: float) -> QMessageBox:
        """构造（但不弹出）校准确认框：可测、可截图，逻辑与样式分离。"""
        box = build_message_box(
            self, _tr("按播放器界面校准进度"),
            _tr("播放器进度：%s") % self._fmt_time(qq_pos),
            accent=self.accent1)
        # ⚠️ 全部说明必须一次性写进 informativeText：build_message_box 之后
        # 再 setInformativeText 会把前面传进去的内容整体覆盖掉（实测确认框
        # 因此只剩 QQ 进度，看不到当前歌词和偏差）。
        detail = _tr("当前歌词：%s（%s%0.1f 秒）") % (
            self._fmt_time(cur),
            _tr("偏慢") if diff > 0 else _tr("偏快"), abs(diff))
        detail += "\n" + (
            _tr("校准只调整歌词时间基准，不会操作 QQ 音乐。\n总时长：%s")
            % self._fmt_time(qq_dur) if qq_dur > 0 else
            _tr("校准只调整歌词时间基准，不会操作播放器。"))
        box.setInformativeText(detail)
        box.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
        box.button(QMessageBox.Ok).setText(_tr("校准"))
        box.button(QMessageBox.Cancel).setText(_tr("取消"))
        box.setDefaultButton(QMessageBox.Ok)
        return box


    def _calib_dialog(self, qq_pos: float, qq_dur: float,
                      cur: float, diff: float) -> bool:
        """确认框：把「QQ 音乐看到的值 / 当前歌词的值 / 偏差」摆清楚再让用户点。

        必须置顶并抢一次前台（2026-12-02 事故）：exec() 的模态框若被别的播放器
        窗口盖住，主窗口已经 setEnabled(False) 却又看不到按钮 —— 用户表现为
        「软件卡死，完全点不动」，只能强杀进程。
        """
        box = self._build_calib_dialog(qq_pos, qq_dur, cur, diff)
        box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        QTimer.singleShot(0, lambda: (box.raise_(), box.activateWindow()))
        return box.exec() == QMessageBox.Ok


    def _apply_calibration(self, pos: float, label: str = "手动校准"):
        """一次性硬对齐到 QQ 音乐的真实进度，并锁住旧 SMTC 快照。

        label 只影响日志（手动点菜单 / 自动校准走同一套对齐逻辑）。
        """
        self.anchor_pos = float(pos)
        self.anchor_ts = time.monotonic()
        # ⚠️ 不能把 _last_tick_pos 清成 None：那会让下一拍走 `da=True` 直接硬对齐，
        # 立刻把刚校准好的锚点拽回僵死的 SMTC 旧值。保留它，让旧快照判定去拦。
        self._frozen_report = False
        self._drift_n = 0
        # 记下校准瞬间 SMTC 的原始位置：只要它还停在这里，就说明是旧快照
        self._calib_smtc_pos = self._last_tick_pos
        self._calib_blocked_logged = False
        log("%s：歌词进度硬对齐到 QQ 音乐 %.1fs（旧快照 %.1fs 将被忽略）"
            % (label, pos,
               self._calib_smtc_pos if self._calib_smtc_pos is not None else -1.0))
        self._spans_cache.clear()
        self.update()


    def _notify(self, title, message, *_args, **_kwargs):
        """Process-wide silent notice: log + tray tooltip, never a system toast.

        Windows toasts play the system notification sound, and the app must never
        make noise; every former tray.showMessage call routes here instead.
        """
        try:
            log("notify: %s | %s" % (title, message))
        except Exception:
            pass
        try:
            self.tray.setToolTip("%s：%s" % (title, message))
        except Exception:
            pass
