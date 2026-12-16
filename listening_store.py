# -*- coding: utf-8 -*-
"""Local listening history and report data.

Privacy boundary:
  * only song title / artist / date / hour / played seconds / play count /
    last-played timestamp are stored;
  * no file paths, account ids, device ids, IP addresses or raw audio;
  * the file never leaves this computer.

The data is deliberately aggregated by day + track instead of storing every tick.
That keeps the report useful while limiting the footprint to a few hundred KB.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import threading
import time

APP_NAME = "Desktop-sing"
MIN_PLAY_SECONDS = 20.0
MAX_ENTRIES = 5000
RETENTION_DAYS = 365

# ---------------------------------------------------------------------------
# Media filtering
#
# A browser publishes every HTML5 <video> as a media session, so a Douyin or
# Bilibili clip arrives with the page title ("抖音精选电脑版 - 抖音旗下优质视
# 频平台") and no artist. Those are video pages, not songs, and must never
# reach the listening report.
# ---------------------------------------------------------------------------

_VIDEO_SITE_MARKERS = (
    "抖音", "douyin",
    "哔哩哔哩", "bilibili", "b23.tv", "b站",
    "快手", "kuaishou",
    "西瓜视频", "ixigua",
    "腾讯视频", "v.qq.com",
    "爱奇艺", "iqiyi",
    "优酷", "youku",
    "芒果tv", "芒果视频", "mgtv",
    "youtube", "youtu.be",
    "小红书", "xiaohongshu",
    "acfun", "acfun.cn",
    "全民k歌", "全民K歌",
)

_BROWSER_SOURCES = (
    "chrome.exe", "msedge.exe", "firefox.exe", "browserhost.exe",
    "msedgewebview2.exe", "opera.exe", "brave.exe", "vivaldi.exe",
    "360se.exe", "360chrome.exe", "qqbrowser.exe", "ucbrowser.exe",
    "maxthon.exe", "liebao.exe", "chromium.exe", "safari.exe",
    "chrome", "msedge", "microsoftedge", "firefox", "browserhost",
)

# Rows written by the demo/screenshot helpers are not real listening and must
# never show up in the report.
_DEMO_ARTISTS = frozenset((
    "演示歌手", "示範歌手", "demo artist", "デモアーティスト",
))


def _has_video_site_marker(text: str) -> bool:
    blob = (text or "").lower()
    return any(marker in blob for marker in _VIDEO_SITE_MARKERS)


def _is_browser_source(source: str) -> bool:
    src = (source or "").strip().lower()
    if not src:
        return False
    return any(token in src for token in _BROWSER_SOURCES)


def is_video_site_media(info: dict | None) -> bool:
    """Whether a media session is a browser video page instead of a song."""
    if not info:
        return False
    title = str(info.get("title") or "")
    artist = str(info.get("artist") or "")
    if _has_video_site_marker("%s %s" % (title, artist)):
        return True
    # A page video exposes the page title but no artist metadata.
    if _is_browser_source(str(info.get("source") or "")) and not artist.strip():
        return True
    return False


def is_demo_session(session: dict) -> bool:
    """Whether a stored row is demo/preset data rather than real playback."""
    row = session or {}
    artist = str(row.get("a") or "").strip().lower()
    if artist in _DEMO_ARTISTS:
        return True
    return _has_video_site_marker("%s %s" % (row.get("t") or "", row.get("a") or ""))


def default_path() -> str:
    override = (os.environ.get("DESKTOP_SING_LISTEN_PATH") or "").strip()
    if override:
        return override
    base = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME)
    return os.path.join(base, "listening.json")


def _track_key(title: str, artist: str) -> str:
    return ("%s\x1f%s" % ((title or "").strip().lower(),
                          (artist or "").strip().lower()))


def _day(ts: float) -> str:
    return _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _hour(ts: float) -> int:
    return int(_dt.datetime.fromtimestamp(ts).hour)


def _fmt_minutes(seconds: float) -> int:
    return max(0, int(round(float(seconds or 0.0) / 60.0)))


class ListeningStore:
    """Small atomic JSON store for listening sessions."""

    def __init__(self, path: str = ""):
        self.path = path or default_path()
        self._lock = threading.RLock()
        self.data = self._load()

    def _load(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict) and isinstance(raw.get("sessions"), list):
                rows = [s for s in raw["sessions"] if isinstance(s, dict)]
                # Demo/preset rows and browser video pages are not real
                # listening: drop them here so a stale file cannot resurface
                # them in the report.
                kept = [s for s in rows if not is_demo_session(s)]
                if len(kept) != len(rows):
                    self.data = {"v": 1, "sessions": kept}
                    self.save()
                    return self.data
                return {"v": 1, "sessions": rows}
        except (OSError, ValueError, TypeError):
            pass
        return {"v": 1, "sessions": []}

    def save(self):
        with self._lock:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.data, f, ensure_ascii=False, separators=(",", ":"))
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, self.path)
            except OSError:
                try:
                    if os.path.exists(self.path + ".tmp"):
                        os.remove(self.path + ".tmp")
                except OSError:
                    pass

    def add_session(self, title: str, artist: str, album: str = "",
                    source: str = "", seconds: float = 0.0,
                    started_at: float | None = None,
                    plays: int = 0,
                    total_seconds: float | None = None) -> bool:
        title = (title or "").strip()
        artist = (artist or "").strip()
        seconds = max(0.0, float(seconds or 0.0))
        total = max(0.0, float(total_seconds if total_seconds is not None
                               else seconds))
        plays = max(0, int(plays or 0))
        # Only a final, accepted session may create a report row. A partial
        # refresh before 20 seconds must not become visible.
        if not title:
            return False
        ts = float(started_at or time.time())
        day = _day(ts)
        hour = _hour(ts)
        key = _track_key(title, artist)
        with self._lock:
            found = None
            for s in self.data["sessions"]:
                if s.get("d") == day and s.get("k") == key:
                    found = s
                    break
            # A report refresh may persist a partial session. The final flush
            # then only adds the remaining seconds and the play count, so the
            # minimum must be evaluated against the whole session, not the
            # delta being committed now.
            persisted = float(found.get("s") or 0.0) if found else 0.0
            if max(total, persisted + seconds) < MIN_PLAY_SECONDS:
                return False
            if found is None:
                # Album/source are intentionally not persisted: they are not
                # needed for the report and would collect more than necessary.
                found = {"d": day, "k": key, "t": title, "a": artist,
                         "s": 0.0, "n": 0, "h": hour, "last": ts}
                self.data["sessions"].append(found)
            found["s"] = float(found.get("s") or 0.0) + seconds
            found["n"] = int(found.get("n") or 0) + plays
            found["last"] = max(float(found.get("last") or 0.0), ts)
            self._prune()
            self.save()
        return True

    def _prune(self, now: float | None = None):
        now = float(now or time.time())
        cutoff = now - RETENTION_DAYS * 86400.0
        sessions = []
        for s in self.data.get("sessions", []):
            try:
                last = float(s.get("last") or 0.0)
            except (TypeError, ValueError):
                continue
            if last >= cutoff:
                sessions.append(s)
        sessions.sort(key=lambda x: float(x.get("last") or 0.0))
        if len(sessions) > MAX_ENTRIES:
            sessions = sessions[-MAX_ENTRIES:]
        self.data["sessions"] = sessions

    def clear(self):
        with self._lock:
            self.data = {"v": 1, "sessions": []}
            self.save()

    def recent_tracks(self, limit: int = 20) -> list[dict]:
        with self._lock:
            grouped = {}
            for s in self.data.get("sessions", []):
                key = s.get("k") or _track_key(s.get("t", ""), s.get("a", ""))
                item = grouped.get(key)
                if item is None:
                    item = {"title": s.get("t", ""), "artist": s.get("a", ""),
                            "seconds": 0.0, "plays": 0, "last": 0.0, "days": set()}
                    grouped[key] = item
                item["seconds"] += float(s.get("s") or 0.0)
                item["plays"] += int(s.get("n") or 0)
                item["last"] = max(item["last"], float(s.get("last") or 0.0))
                item["days"].add(s.get("d", ""))
            rows = sorted(grouped.values(), key=lambda x: x["last"], reverse=True)
            for r in rows:
                r["days"] = len(r["days"])
                r["minutes"] = _fmt_minutes(r["seconds"])
            return rows[:max(1, int(limit))]

    def track_summary(self, title: str, artist: str) -> dict | None:
        """这一首在本机的收听小结；没听过返回 None（调用方据此隐藏整块）。

        播放器左栏封面下方原来是一片空白。这里给的是**本机真实记录**，
        不是第三方曲库的播放量：听过几次、累计多少分钟、最近哪天听的。
        歌手为空时按标题兜底匹配（悬浮条/SMTC 有时拿不到歌手）。
        """
        want = _track_key(title, artist)
        want_t = (title or "").strip().lower()
        if not want_t:
            return None
        with self._lock:
            seconds = 0.0
            plays = 0
            last = 0.0
            days = set()
            for s in self.data.get("sessions", []):
                key = s.get("k") or _track_key(s.get("t", ""), s.get("a", ""))
                same = key == want
                if not same and not (artist or "").strip():
                    same = (s.get("t", "").strip().lower() == want_t)
                if not same:
                    continue
                seconds += float(s.get("s") or 0.0)
                plays += int(s.get("n") or 0)
                last = max(last, float(s.get("last") or 0.0))
                days.add(s.get("d", ""))
        if plays <= 0 and seconds <= 0:
            return None
        return {"plays": plays, "minutes": _fmt_minutes(seconds),
                "days": len(days), "last": last}

    def stats(self, now: float | None = None) -> dict:
        now = float(now or time.time())
        today = _dt.datetime.fromtimestamp(now).date()
        month_key = today.strftime("%Y-%m")
        sessions = list(self.data.get("sessions", []))
        total_s = today_s = month_s = 0.0
        plays = 0
        month_tracks = set()
        artists = {}
        tracks = {}
        hours = {}
        active_days = set()
        day_seconds = {}
        for s in sessions:
            try:
                sec = float(s.get("s") or 0.0)
            except (TypeError, ValueError):
                continue
            d = str(s.get("d") or "")
            if not d:
                continue
            total_s += sec
            day_seconds[d] = day_seconds.get(d, 0.0) + sec
            active_days.add(d)
            if d == today.strftime("%Y-%m-%d"):
                today_s += sec
            # 「听歌报告」以本月为口径：大数字、最爱时段、歌手榜、热门歌曲
            # 必须同源，否则同一页会混出「本月已听 371 分」+「全历史歌手榜」。
            if not d.startswith(month_key):
                continue
            month_s += sec
            plays += int(s.get("n") or 0)
            if s.get("k"):
                month_tracks.add(s.get("k"))
            artist = (s.get("a") or "").strip()
            title = (s.get("t") or "").strip()
            if artist:
                artists[artist] = artists.get(artist, 0.0) + sec
            key = _track_key(title, artist)
            if key not in tracks:
                tracks[key] = {"title": title, "artist": artist,
                               "seconds": 0.0, "plays": 0}
            tracks[key]["seconds"] += sec
            tracks[key]["plays"] += int(s.get("n") or 0)
            try:
                h = int(s.get("h", 0)) % 24
            except (TypeError, ValueError):
                h = 0
            hours[h] = hours.get(h, 0.0) + sec

        # Consecutive active days, ending today or yesterday.
        streak = 0
        cursor = today if today.strftime("%Y-%m-%d") in active_days \
            else today - _dt.timedelta(days=1)
        while cursor.strftime("%Y-%m-%d") in active_days:
            streak += 1
            cursor -= _dt.timedelta(days=1)

        daily = []
        for i in range(6, -1, -1):
            d = today - _dt.timedelta(days=i)
            key = d.strftime("%Y-%m-%d")
            daily.append({"date": key, "label": d.strftime("%m/%d"),
                          "seconds": day_seconds.get(key, 0.0),
                          "minutes": _fmt_minutes(day_seconds.get(key, 0.0))})

        # 取 6 位：报告页大标题占用第 1 名，列表还要显示 5 行 —— 取 5 位时
        # 列表只有 4 行，卡片底部会空出一大块。
        top_artists = sorted(artists.items(), key=lambda kv: kv[1], reverse=True)[:6]
        # 热门歌曲按「播放次数」排序（用户口径）；次数相同再看累计时长。
        top_tracks = sorted(tracks.values(),
                            key=lambda x: (x["plays"], x["seconds"]),
                            reverse=True)[:8]
        peak_hour = max(hours.items(), key=lambda kv: kv[1])[0] if hours else 0
        return {
            "total_seconds": total_s,
            "total_minutes": _fmt_minutes(total_s),
            "today_seconds": today_s,
            "today_minutes": _fmt_minutes(today_s),
            "month_seconds": month_s,
            "month_minutes": _fmt_minutes(month_s),
            "month_plays": plays,
            "month_tracks": len(month_tracks),
            "month_artists": len(artists),
            "unique_tracks": len(tracks),
            "active_days": len(active_days),
            "streak": streak,
            "peak_hour": "%02d:00" % peak_hour if hours else "--:--",
            "top_artist": (top_artists[0][0] if top_artists else ""),
            "top_artist_minutes": _fmt_minutes(top_artists[0][1]) if top_artists else 0,
            "top_artists": [{"name": n, "seconds": s,
                             "minutes": _fmt_minutes(s)}
                            for n, s in top_artists],
            "top_tracks": [{"title": t["title"], "artist": t["artist"],
                            "seconds": t["seconds"],
                            "minutes": _fmt_minutes(t["seconds"]),
                            "plays": t["plays"]} for t in top_tracks],
            "daily": daily,
        }


class ListeningTracker:
    """Accumulate real playing seconds from the existing media tick stream.

    Seconds are sampled from the existing media tick stream. Report refreshes
    may persist the current delta, while final flushes count the play exactly
    once. Short previews (< 20 s) are ignored entirely.
    """

    def __init__(self, store: ListeningStore, enabled=None, logger=None):
        self.store = store
        self._enabled = enabled or (lambda: True)
        self._enabled_default = enabled is None
        self._logger = logger
        self._song = None
        self._song_key = None
        self._status = ""
        self._last_mono = None
        self._seconds = 0.0
        self._persisted_seconds = 0.0
        self._play_counted = False
        self._started_at = None

    def _log(self, message: str):
        if self._logger is None:
            return
        try:
            self._logger(message)
        except Exception:
            pass

    def on_media(self, info):
        if info and is_video_site_media(info):
            # Browser video pages (Douyin, Bilibili, ...) are not songs:
            # close the current session and keep them out of the report.
            self._log("听歌统计跳过视频网站媒体: %r" % (info.get("title"),))
            info = None
        incoming_key = None
        if info and (info.get("title") or "").strip():
            incoming_key = (_track_key(info.get("title", ""), info.get("artist", "")),
                            str(info.get("source") or ""))
        # Compare before the final flush: flushing clears the current session.
        same_track = (self._song is not None and incoming_key == self._song_key)
        if same_track:
            self._status = ""
            self._last_mono = time.monotonic()
            return
        self.flush(final=True)
        if info and (info.get("title") or "").strip():
            self._song = dict(info)
            self._song_key = incoming_key
            self._started_at = time.time()
            self._seconds = 0.0
            self._persisted_seconds = 0.0
            self._play_counted = False
        else:
            self._song = None
            self._song_key = None
            self._started_at = None
            self._seconds = 0.0
            self._persisted_seconds = 0.0
            self._play_counted = False
        self._status = ""
        self._last_mono = time.monotonic()

    def on_tick(self, pos, duration, status):
        now = time.monotonic()
        if (self._last_mono is not None and self._song
                and self._status == "PLAYING" and self._tracking_on()):
            dt = now - self._last_mono
            # A suspended laptop or a stalled collector must not become listening time.
            if 0.0 < dt <= 2.5:
                self._seconds += dt
        self._last_mono = now
        self._status = status

    def flush(self, final: bool = False, force: bool = False):
        """Persist the current session without duplicating play counts.

        ``final=False`` is used by report refreshes: it makes the current
        seconds visible immediately, but does not count a play. ``final=True``
        is used on track change, stop and exit: it commits the remaining
        seconds and increments the play counter once, provided the session
        reached the 20-second minimum. ``force=True`` commits the remaining
        seconds even when the user has just turned statistics off.
        """
        if self._song and (force or self._tracking_on()):
            delta = max(0.0, self._seconds - self._persisted_seconds)
            want_play = int(final and not self._play_counted
                            and self._seconds >= MIN_PLAY_SECONDS)
            # Partial refreshes are useful only after the track crossed the
            # threshold. Persisting a 5-second delta and then stopping would
            # otherwise leave a sub-threshold row in the report.
            if final or self._seconds >= MIN_PLAY_SECONDS:
                accepted = self.store.add_session(
                    self._song.get("title", ""), self._song.get("artist", ""),
                    self._song.get("album", ""), self._song.get("source", ""),
                    delta, self._started_at, plays=want_play,
                    total_seconds=self._seconds)
                if accepted:
                    self._persisted_seconds = self._seconds
                    if want_play:
                        self._play_counted = True
        if final:
            self._song = None
            self._song_key = None
            self._seconds = 0.0
            self._persisted_seconds = 0.0
            self._play_counted = False
            self._started_at = None

    def _tracking_on(self) -> bool:
        try:
            return bool(self._enabled())
        except Exception:
            return bool(self._enabled_default)

    def reset(self):
        """Discard the in-memory session without writing it to the store."""
        self._song = None
        self._song_key = None
        self._status = ""
        self._last_mono = None
        self._seconds = 0.0
        self._persisted_seconds = 0.0
        self._play_counted = False
        self._started_at = None

