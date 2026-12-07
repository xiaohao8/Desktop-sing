r"""网易云原生播放事件：只读增量日志，不依赖 SMTC 也不依赖注入插件。

为什么需要
----------
网易云音乐（实测 3.1.23 微软商店版）把 SMTC 放在服务端 A/B 实验
``PH-PC-SMTC`` 里，未命中灰度的客户端**根本不注册媒体会话**；它的客户端装在
``C:\Program Files\WindowsApps\`` 下，普通用户只读，社区通行的 BetterNCM +
InfLink-rs 注入也写不进去。只信 SMTC 就等于「网易云完全没有歌词」。

它自己会把播放事件写进 ``%LOCALAPPDATA%\Netease\CloudMusic\cloudmusic.elog``：
逐字节替换混淆，但替换表是**定长一对一**的，解出来就是普通文本行。
实测这台机器最近 2MB 里有 1731 行 ``【playing】`` 事件，包含曲目 JSON、
起播（位置归零）、seek 位置、播放/暂停状态 —— 比「窗口标题 + 墙钟」精确得多，
而且**能拿到真实时长和封面**。

思路来自 xiaotang-daozai（岛仔）的 ``src/netease_playback.rs``（GPL-3.0），
按其换表与事件语义移植；事件名在本机实测后做了加固（见下）。

为什么不是唯一来源
------------------
``elog`` 的换表和事件名属于网易云的实现细节，客户端大版本升级后可能变。
所以本模块只做「能读就用」，读不到就返回 None，交给上游继续退到窗口标题兜底。
"""
import json
import os
import re
import time
import urllib.parse

# 首次定位从尾部这么长的窗口开始找「当前这首」的起点；找不到就翻倍往后扩
BOOTSTRAP_START = 1 * 1024 * 1024
BOOTSTRAP_MAX = 16 * 1024 * 1024
# 单次读取上限：防止长时间没轮询后一次性读爆内存。
MAX_READ = 4 * 1024 * 1024
# 一行超过这个长度说明解出来的不是文本（换表变了），直接丢弃该行。
MAX_LINE = 256 * 1024

# ---- 读取失败 / 自愈参数 ---------------------------------------------------
# elog 的读取失败必须**可区分、可见、可恢复**：以前 OSError 被吞成「没有新
# 内容」，poll() 继续返回 engaged 旧快照，界面就永远停在「上一首 · 已暂停」
# （2026-12-01 实测：网易云播 11 秒后暂停，之后再播，界面再没动过，日志里
# 一个字都没有）。下面这组参数把「读不了」变成一条有状态的路径：
# 节流日志 → 连续失败阈值 → 重建 → 冷却/退避 → 标记不可用。
READ_FAIL_LOG_EVERY = 30.0     # 连续失败日志的最短间隔（秒）
READ_FAIL_REBUILD = 3          # 连续失败达到这个次数就重建一次源
REBUILD_COOLDOWN = 60.0        # 两次重建之间的最短间隔
REBUILD_BACKOFF_MAX = 600.0    # 重建连续失败时的退避上限（秒）
SNAPSHOT_TTL = 8.0             # 读不到新数据超过这么久，旧快照不再供数

_MARK = "【playing】,"
_TRACK_MARK = b"playOneTrackInPlayingList"
_EVENT_RE = re.compile(r'\s*"([^"]+)",(.*)$', re.S)
# 每行都带的本机时间戳（回放历史事件时用它还原真实间隔）
_TS_RE = re.compile(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]")


def log_path():
    """网易云的 elog 路径；取不到返回空串。"""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
    return os.path.join(base, "Netease", "CloudMusic", "cloudmusic.elog")


def decode(byte):
    """elog 的逐字节替换：定长一对一，所以可以整块解码而不影响行结构。

    与岛仔 ``netease_playback.rs::decode`` 同表；表本身来自
    ``dsh-pet-qqmusic/lib/netease-elog.js``。
    """
    high = byte >> 4
    low = byte & 15
    return (((high ^ ((low + 8) & 15)) << 4) | ((byte >> 6) << 2)
            | ((~high) & 3)) & 0xFF


# 256 字节的整表，供 bytes.translate 一次替换完
_TABLE = bytes(decode(_b) for _b in range(256))


def decode_bytes(raw):
    """整块解码。

    换表是**逐字节一对一**的替换，所以直接用 ``bytes.translate`` 走 C 层：
    逐字节 Python 循环解 1MB 要 ~150ms，而这发生在 SMTC 采集线程的首拍上，
    会把 tick 一起卡住（实测冒烟里最慢一次 poll = 156ms）。translate 之后
    同一份数据降到亚毫秒级。
    """
    return raw.translate(_TABLE)


def tidy_cover(url):
    """把封面 URL 收敛成缩略图。

    网易云给的 ``picUrl`` 是**原图**，实测一张 5.0MB —— 界面只显示几百像素，
    下原图纯粹浪费内存和解码时间，缓存也容易撑爆。它的 CDN 支持 ``param``
    参数按尺寸裁图（岛仔 netease_playback.rs 也是这么做的）。
    只在确实是 ``*.music.126.net`` 时加，别的 CDN 拼参数可能 404。
    """
    text = (url or "").strip()
    if not text or len(text) > 4096:
        return ""
    try:
        parts = urllib.parse.urlsplit(text)
    except Exception:
        return ""
    if parts.scheme not in ("http", "https"):
        return ""
    host = (parts.hostname or "").lower()
    if not (host == "music.126.net" or host.endswith(".music.126.net")):
        return text
    return urllib.parse.urlunsplit(
        ("https", parts.netloc, parts.path, "param=500y500", ""))


def _ms_to_s(value):
    try:
        ms = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not (ms == ms) or ms < 0:          # NaN / 负数
        return 0.0
    secs = ms / 1000.0
    # 超过 24 小时视为脏值（岛仔同口径），宁可不显示时长也别把进度条拉满
    return secs if 0.0 <= secs <= 86400.0 else 0.0


def _song_id(value):
    if isinstance(value, int) and value > 0:
        return value
    if isinstance(value, str):
        digits = value.split("_", 1)[0].strip()
        if digits.isdigit() and int(digits) > 0:
            return int(digits)
    return None


def parse_track(obj):
    """从事件 JSON 里取 (title, artist, album, duration秒, cover, song_id)。

    ``playOneTrackInPlayingList`` 把歌曲包在 ``track`` 里，
    ``checkPlayPrivilege`` 则是扁平对象 —— 两个都要认。
    """
    if not isinstance(obj, dict):
        return None
    node = obj.get("track")
    if not isinstance(node, dict):
        node = obj
    title = (node.get("name") or "").strip()
    song_id = _song_id(node.get("id"))
    if not title or song_id is None:
        return None
    artists = node.get("artists")
    names = []
    if isinstance(artists, list):
        for a in artists:
            if isinstance(a, dict) and a.get("name"):
                names.append(str(a["name"]).strip())
    album = ""
    cover = ""
    alb = node.get("album")
    if isinstance(alb, dict):
        album = (alb.get("name") or "").strip()
        cover = tidy_cover(alb.get("picUrl"))
    if len(title) > 4096 or len(album) > 4096 or sum(len(n) for n in names) > 4096:
        return None
    return title, "/".join(n for n in names if n), album, \
        _ms_to_s(node.get("duration")), cover, song_id


class LogReadError(RuntimeError):
    """elog 的**真实读取失败**（区别于「文件在、只是没有新内容」）。

    带 ``stage``（stat / bootstrap / open / read）与底层异常，节流日志才能写清
    「哪一步读不了」。由 ``poll()`` 统一接住并转入失败恢复路径，不再向上抛。
    """

    def __init__(self, stage, cause):
        self.stage = stage
        self.cause = cause
        super().__init__("%s: %s: %s" % (stage, type(cause).__name__, cause))


def _log(msg):
    """诊断日志。模块级不 import app.env，避免测试与打包时的耦合。

    app.env 不可用时**不能静默吞掉**（那等于把读取失败的证据也一起丢掉），
    兜底写一个独立的小文件；连兜底都失败才放弃。
    """
    try:
        from app.env import log
        log(msg)
    except Exception:
        _fallback_log(msg)


_FALLBACK_PATH = None


def _fallback_log(msg):
    """app.env 不可用时的兜底出口：受限大小的本地文件，失败就算了。"""
    global _FALLBACK_PATH
    try:
        if _FALLBACK_PATH is None:
            base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
            folder = os.path.join(base, "Desktop-sing", "logs")
            os.makedirs(folder, exist_ok=True)
            _FALLBACK_PATH = os.path.join(folder, "netease-elog.log")
        path = _FALLBACK_PATH
        try:
            too_big = os.path.getsize(path) > 512 * 1024
        except OSError:
            too_big = False
        if too_big:
            os.replace(path, path + ".1")
        with open(path, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


class NeteaseLogSource:
    """增量 tail 网易云 elog，给出与 SMTC 同形态的曲目/进度。"""

    def __init__(self, path=None):
        self._path = path or log_path()
        self._offset = 0
        self._carry = ""
        self._pid = ""
        self._reset_media()
        # ---- 读取健康度：reset()/rescue() 不清这些 ----
        self.state = "ok"              # ok/idle/missing/error/stale/unavailable
        self._fail_streak = 0          # 连续读取失败次数；成功即清零
        self._last_fail_log_t = 0.0    # 上次失败日志的 monotonic 时刻（节流）
        self._last_ok_t = 0.0          # 上次成功读取的 monotonic 时刻
        self._rebuild_t = 0.0          # 上次尝试重建的时刻
        self._rebuild_gap = 0.0        # 当前重建冷却（失败后翻倍）
        self._rebuild_fail = 0         # 重建连续失败次数
        self._unavailable = False      # 重建失败：不再供任何旧快照
        self._stale_logged = False
        self._last_error = ""
        self._last_size = 0
        self._present = False          # 文件是否存在（检测「消失」用）
        self._file_id = None           # (st_dev, st_ino)：识别「文件被替换」

    # ---------- 状态 ----------
    @property
    def health(self) -> dict:
        """给上层（watcher / 诊断脚本）看的健康快照。

        ``state`` 的语义：
          ok            正常读到新内容；
          idle          文件在、没有新内容，正常「空」；
          missing       没有 elog 文件（网易云没装 / 没开过），正常「无会话」；
          error         最近一次读取抛了 IO 异常（可能仍在用有限期旧快照）；
          stale         连续读不到、旧快照已过期，停止供数；
          unavailable   重建也失败，本进程不再从这个源供数（等退避后再试）。
        """
        return {
            "state": self.state,
            "fail_streak": self._fail_streak,
            "rebuild_fail": self._rebuild_fail,
            "rebuild_gap": self._rebuild_gap,
            "last_error": self._last_error,
            "engaged": bool(self.engaged),
            # 把三件事拆开，别让上层用一个 state 猜：
            #   read_state    读通路：ok / error / missing（文件在不在、读不读得动）
            #   session_state 媒体会话：active / none（有没有认出当前曲目）
            #   serving       实际供数：这一拍 poll() 会不会真的给快照
            "read_state": self._read_state(),
            "session_state": "active" if self.engaged else "none",
            "serving": self._serving(time.monotonic()),
            "path": self._path,
            "size": self._last_size,
            "offset": self._offset,
            "pid": self._pid,
            "song": self.title,
            # 只用于观测：最后一次「有效媒体事件」距今多久。暂停可以合法地
            # 长时间没有新事件，所以这个值**不参与供数判定**，别拿它当 TTL。
            "event_age": (time.monotonic() - self._last_event_t)
                         if self._last_event_t else None,
        }

    def _read_state(self) -> str:
        """读通路健康度：只看「文件在不在、最近一次读取成不成功」。"""
        if self.state == "missing":
            return "missing"
        if self._fail_streak > 0:
            return "error"
        return "ok"

    def _serving(self, now: float) -> bool:
        """这一拍是否真的会供数：有会话 + 读通路未判死 + 快照未过期。

        注意 ``event_age`` 不参与：合法暂停可以几十小时没有新事件。
        """
        if not self.engaged or self._unavailable:
            return False
        if self._fail_streak <= 0:
            return True
        return (now - self._last_ok_t) <= SNAPSHOT_TTL

    def _state_text(self) -> str:
        return ("state=%s engaged=%s song=%r pid=%s offset=%s/%s "
                "fail=%d rebuild_fail=%d last_error=%s"
                % (self.state, self.engaged, self.title, self._pid or "-",
                   self._offset, self._last_size, self._fail_streak,
                   self._rebuild_fail, self._last_error or "-"))

    def _reset_media(self):
        self.title = ""
        self.artist = ""
        self.album = ""
        self.cover = ""
        self.song_id = None
        self.duration = 0.0
        self.base_pos = 0.0
        self.playing = False
        self.ready = False
        # 「来自 playOneTrackInPlayingList」= 这条曲目是播放列表里正在放的那首。
        # 起播事件（load完成）通常晚 ~1 秒才到；如果非要等它才算就绪，切歌那一秒
        # 本源会掉线，上游只能退回窗口标题源、再切回来 —— 界面闪一下、歌词白抓一次。
        self._from_list = False
        self.observed_at = 0.0      # monotonic
        self._last_event_t = 0.0    # 最后一次有效媒体事件（monotonic，仅观测）

    def reset(self):
        self._offset = 0
        self._carry = ""
        self._pid = ""
        self._reset_media()

    def rescue(self):
        """从尾部重放一次（丢掉 pid 锁定与半行缓冲）。

        只在**外部确认「网易云确实在出声」**时调用：这等同于重新起一次源，
        用来兜住「事件漏了 / pid 变了 / 换了不认识的播放事件」导致的永久失联。
        不能无条件调：用户真的暂停时，重放会把上一首的「起播」事件再喂一遍，
        `playing` 会被误置为 True。

        刻意不动 `_rebuild_fail` / `_rebuild_gap`：rescue 只是把读取游标拨回
        开头重放一遍，退避等级属于「读通路最近失败了多少次」，不因一次重放
        而被抹掉 —— 重放后仍读不到新内容时，继续按原等级等待，避免变成
        「外部每喊一次就立刻重建一次」的循环。
        """
        self._offset = 0
        self._carry = ""
        self._pid = ""

    @property
    def engaged(self):
        # 有曲目身份 + 至少一个「确实在放」的证据（起播/位置/状态，或播放列表事件）
        return bool(self.title) and (self.ready or self._from_list)

    def position(self, now=None):
        now = time.monotonic() if now is None else now
        pos = self.base_pos
        if self.playing:
            pos += max(0.0, now - self.observed_at)
        if self.duration > 0:
            return min(pos, self.duration)
        return max(0.0, pos)

    def _rebase(self, now):
        self.base_pos = self.position(now)
        self.observed_at = now

    # ---------- 单行解析 ----------
    def _event_mono(self, line, now_mono, now_epoch):
        """把日志行自带的时间戳折算到本机单调时钟上。

        为什么必须用它：首次回放会把「起播 / seek / 暂停」这些**过去**的事件
        一次性喂进来。若一律按「现在」处理，`load完成`（位置 0）和几分钟后的
        `state 2`（暂停）会落在同一时刻 —— 暂停位置就被算成 0，界面停在第一句。
        日志每行都带 `[YYYY-MM-DD HH:MM:SS]`，用它还原真实间隔即可。
        """
        if now_epoch is None:
            return now_mono
        m = _TS_RE.search(line)
        if not m:
            return now_mono
        try:
            ev = time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
        except Exception:
            return now_mono
        # 未来时间戳（时钟偏差）夹到当下；过去的按真实间隔回推
        return now_mono - max(0.0, now_epoch - ev)

    def _on_line(self, line, now_mono, now_epoch=None):
        if _MARK not in line:
            return
        body = line.split(_MARK, 1)[1]
        m = _EVENT_RE.match(body)
        if not m:
            return
        event, args = m.group(1), m.group(2)
        now = self._event_mono(line, now_mono, now_epoch)

        # 多开时会混进另一个实例的事件；只认已经在跟的那个 pid。
        # 但网易云重启后 pid 会变：若把新进程一律挡掉，切换播放器/重启之后
        # 本源就再也接不到任何换歌事件，界面永远停在上一首（2026-12-02 实锤：
        # 40040 退场、7292 接班，之后所有事件都被 pid 过滤丢弃）。
        # 所以「换歌/起播」这类事件允许改挂到新 pid 上，其余噪声仍按旧 pid 过滤。
        pid_m = re.match(r"\[(\d+):", line)
        pid = pid_m.group(1) if pid_m else ""
        if self._pid and pid and pid != self._pid:
            if _TRACK_MARK.decode("ascii") in line or "load完成" in line:
                self._pid = pid
            else:
                return

        if "exitApp" in args:
            self._reset_media()
            return

        if event in ("playOneTrackInPlayingList", "checkPlayPrivilege"):
            try:
                obj = json.loads(args)
            except Exception:
                return
            meta = parse_track(obj)
            if not meta:
                return
            title, artist, album, dur, cover, sid = meta
            if sid != self.song_id:
                # 换歌：位置归零，等随后的 load完成 / setPlayingPosition 校正
                if event == "checkPlayPrivilege" and self.song_id is not None:
                    return      # 同一首的前置校验，不是换歌
                self._reset_media()
                self.song_id = sid
                self.title = title
            self._pid = pid or self._pid
            self._last_event_t = now
            if event == "playOneTrackInPlayingList":
                self._from_list = True
            self.artist = artist or self.artist
            self.album = album or self.album
            self.cover = cover or self.cover
            if dur > 0:
                self.duration = dur
            return

        if event in ("native播放资源load完成，开始播放",) or \
                (event.startswith("native") and "load完成" in event):
            try:
                obj = json.loads(args)
            except Exception:
                return
            sid = _song_id(obj.get("songId"))
            if sid is not None and sid != self.song_id:
                self._reset_media()
                self.song_id = sid
            self._pid = pid or self._pid
            self.base_pos = 0.0
            self.playing = True
            self.observed_at = now
            self._last_event_t = now
            self.ready = True
            return

        if event == "setPlayingPosition" and self.song_id is not None:
            try:
                pos = float(args.split(",", 1)[0].strip())
            except (TypeError, ValueError):
                return
            if not (0.0 <= pos <= 86400.0):
                return
            self._pid = pid or self._pid
            self.base_pos = pos
            self.observed_at = now
            self._last_event_t = now
            self.ready = True
            return

        if event.startswith("native") and event.endswith("state") \
                and self.song_id is not None:
            try:
                status = int(args.split(",", 1)[0].strip())
            except (TypeError, ValueError):
                return
            if status not in (1, 2):
                return
            self._pid = pid or self._pid
            self._rebase(now)          # 先把当前位置固定，再切状态
            self.playing = status == 1
            self.observed_at = now
            self._last_event_t = now
            self.ready = True
            return

        if event == "pause" and self.song_id is not None:
            # 裸 pause 事件：只有「停」的意思，位置停在当前推算值
            self._pid = pid or self._pid
            self._rebase(now)
            self.playing = False
            self.observed_at = now
            self._last_event_t = now
            self.ready = True
            return

        if event.startswith("onPlayEnd"):
            try:
                obj = json.loads(args)
            except Exception:
                return
            if obj.get("reason") != "end":
                return
            played = _ms_to_s(obj.get("playedTime"))
            if played > 0:
                self.base_pos = played
            elif self.duration > 0:
                self.base_pos = self.duration
            self.playing = False
            self.observed_at = now

    # ---------- 轮询 ----------
    def _bootstrap_offset(self, size, handle=None):
        """当前这首的起点：从尾部往前扩，直到窗口包住最后一个「曲目事件」。

        不能只回放尾部固定长度：实测日志约 1MB/10 分钟，一首歌放久了，它的
        「起播」事件早被挤出尾部窗口 —— 那样 ``playing`` 会一直是 False、
        位置永远停在 0（现象就是歌词卡在第一句）。而回放整份日志又会把几十首
        旧歌重来一遍。折中做法：找到最后一个曲目事件，从它开始回放，
        起播 / seek / 播放状态都在后面紧跟着。

        ``handle`` 传入时复用调用方已打开的句柄，保证「定位」和「读取」看到的
        是同一个文件（避免 stat → open 的替换竞态）。
        """
        window = BOOTSTRAP_START
        while True:
            start = max(0, size - window)
            try:
                if handle is not None:
                    handle.seek(start)
                    raw = handle.read(size - start)
                else:
                    with open(self._path, "rb") as f:
                        f.seek(start)
                        raw = f.read(size - start)
            except FileNotFoundError:
                return "missing"
            except OSError as exc:
                # 不再「读不到就当开头」：那会让上层以为只是没有新内容。
                raise LogReadError("bootstrap", exc) from exc
            dec = decode_bytes(raw)
            pos = dec.rfind(_TRACK_MARK)
            if pos >= 0:
                # decode 是逐字节替换，所以解码流里的字节下标 == 文件里的字节偏移
                nl = dec.rfind(b"\n", 0, pos)
                return start + (nl + 1 if nl >= 0 else 0)
            if start == 0 or window >= BOOTSTRAP_MAX:
                return start
            window = min(window * 2, BOOTSTRAP_MAX)

    def _read_new(self):
        """读新增字节并解析。

        返回 ``"ok"``（读到新内容）/ ``"idle"``（文件在、没有新内容）/
        ``"missing"``（文件不存在）。**真正的 IO 失败抛 LogReadError** ——
        以前这里把 OSError 吞成 False，上层分不清「正常空读」和「读不了」，
        于是每拍都返回旧快照：界面看起来只是「不动了」，日志里一个字没有。
        """
        try:
            f = open(self._path, "rb")
        except FileNotFoundError:
            return "missing"
        except OSError as exc:
            raise LogReadError("open", exc) from exc
        with f:
            # 大小和身份都取自**同一个已打开的句柄**：先 stat 再 open 的两步之间，
            # 客户端可能已经把文件换掉，于是拿新文件从旧偏移开始读（TOCTOU）。
            try:
                st = os.fstat(f.fileno())
            except OSError as exc:
                raise LogReadError("stat", exc) from exc
            size = st.st_size
            self._last_size = size
            self._present = True
            # 文件身份（设备 + inode）：网易云重启会**重建** elog。新文件可能比旧
            # 游标还大，只比较 size 会从旧偏移继续读 —— 新客户端的起播事件被跳过，
            # 界面就停在上一首。识别到身份变化时，游标 / 半行缓冲 / pid 锁定 /
            # 旧曲目全部作废，从新文件重新回放。
            ident = (st.st_dev, st.st_ino)
            if self._file_id is not None and ident != self._file_id:
                self._offset = 0
                self._carry = ""
                self._pid = ""
                self._reset_media()
                _log("elog 文件被替换（inode 变化）：重置游标与解析状态（%s）"
                     % self._state_text())
            self._file_id = ident
            if size < self._offset:                 # 日志被截断/轮转
                self._offset = 0
                self._carry = ""
            start = self._offset
            if size == start:
                return "idle"
            if start == 0:
                # 首次：从「当前这首」的曲目事件开始回放，而不是固定的尾部窗口
                start = self._bootstrap_offset(size, f)
                if start == "missing":
                    return "missing"
            if size - start > MAX_READ:
                start = size - MAX_READ
            try:
                f.seek(start)
                raw = f.read(size - start)
            except OSError as exc:
                raise LogReadError("read", exc) from exc
            self._offset = size
            if not raw:
                return "idle"
        text = self._carry + decode_bytes(raw).decode("utf-8", "replace")
        lines = text.split("\n")
        self._carry = lines.pop()                   # 最后一段可能没写完，留到下一拍
        if len(self._carry) > MAX_LINE:
            self._carry = ""
        now = time.monotonic()
        now_epoch = time.time()
        for line in lines:
            if len(line) <= MAX_LINE:
                self._on_line(line, now, now_epoch)
        return "ok"

    def _snapshot(self):
        return {
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "proc": "cloudmusic",
            "pos": self.position(),
            "duration": self.duration,
            "status": "PLAYING" if self.playing else "PAUSED",
            "cover_url": self.cover,
            "song_id": self.song_id,
        }

    def _on_read_ok(self, now):
        recovered = self._fail_streak > 0 or self._unavailable
        self._last_ok_t = now
        self._fail_streak = 0
        # 「读通」不等于「媒体会话恢复」：idle（文件可读但没有可识别曲目）时
        # 清掉重建退避，等于让下一次故障可以立刻再重建 —— 退避纪律失效。
        # 只读通路健康度（_last_ok_t / _fail_streak）在这里归零，重建纪律要等
        # 真的重新有了会话才清。
        if self.engaged:
            self._rebuild_fail = 0
            self._rebuild_gap = 0.0
        self._unavailable = False
        self._stale_logged = False
        self._last_error = ""
        if recovered:
            self.state = "ok" if self.engaged else "idle"
            _log("elog 读取恢复：连续失败已清零，重新按日志供数（%s）"
                 % self._state_text())

    def _on_missing(self, now):
        """文件不存在：这是「没有会话」的正常状态，不是读取失败。

        但如果上一拍还在供数，说明网易云刚退出 / 日志被清理 —— 必须清空
        曲目，否则 ``engaged`` 会一直挂着上一首。
        """
        if self._present:
            self._present = False
            # 文件消失＝客户端退出/日志被清理。解析游标、半行缓冲、pid 锁定
            # 都必须一起作废：下次文件重建时若尺寸不小于旧 offset，只比较 size
            # 会从旧游标继续读，新文件的起播事件就被跳过了。只在「存在→消失」
            # 这一拍清一次，避免每拍 poll 都重复清媒体字段。
            self._file_id = None
            self._offset = 0
            self._carry = ""
            self._pid = ""
            self._reset_media()
            _log("elog 文件消失（网易云已退出或被清理）：清空会话与游标（%s）"
                 % self._state_text())
        self._fail_streak = 0
        self._rebuild_fail = 0
        self._rebuild_gap = 0.0
        self._unavailable = False
        self._stale_logged = False
        self._last_error = ""
        self.state = "missing"

    def _should_log_failure(self, now):
        if self._last_fail_log_t == 0.0:
            return True
        if now - self._last_fail_log_t >= READ_FAIL_LOG_EVERY:
            return True
        # 阈值/量级跳变各记一条，长故障也能看出「失败在累积」
        return self._fail_streak in (READ_FAIL_REBUILD, 10, 50, 200)

    def _on_read_failure(self, exc, now):
        """真正的读取异常：节流日志 → 计数 → 达阈值重建 → 有限期旧快照。"""
        self._fail_streak += 1
        self._last_error = str(exc)
        self.state = "error"
        if self._should_log_failure(now):
            self._last_fail_log_t = now
            _log("elog 读取失败（连续第 %d 次，stage=%s）：%s；%s"
                 % (self._fail_streak, getattr(exc, "stage", "?"), exc,
                    self._state_text()))
        if self._fail_streak >= READ_FAIL_REBUILD:
            self._maybe_rebuild(now)
        return self._degraded_snapshot(now)

    def _maybe_rebuild(self, now):
        """连续失败达到阈值后重建源；带冷却与指数退避，避免反复重建。"""
        if now - self._rebuild_t < self._rebuild_gap:
            return
        self._rebuild_t = now
        attempt = self._rebuild_fail + 1
        _log("elog 连续读取失败 %d 次 → 重建事件源（第 %d 次，冷却 %.0fs）"
             % (self._fail_streak, attempt, self._rebuild_gap))
        # 重建 = 丢掉 pid 锁定 / 半行缓冲 / 旧曲目，从当前尾部重新回放
        self.reset()
        try:
            probe = self._read_new()
        except LogReadError as exc:
            self._rebuild_fail = attempt
            self._rebuild_gap = min(REBUILD_COOLDOWN * (2 ** (attempt - 1)),
                                    REBUILD_BACKOFF_MAX)
            self._unavailable = True
            self.state = "unavailable"
            self._last_error = str(exc)
            _log("elog 重建失败（第 %d 次，stage=%s）：%s；%.0fs 内不再重试，"
                 "状态=unavailable，旧快照不再供数"
                 % (attempt, getattr(exc, "stage", "?"), exc,
                    self._rebuild_gap))
            return
        if probe == "missing":
            self._rebuild_fail = attempt
            self._rebuild_gap = min(REBUILD_COOLDOWN * (2 ** (attempt - 1)),
                                    REBUILD_BACKOFF_MAX)
            self._unavailable = True
            self.state = "missing"
            _log("elog 重建时文件不存在：%s；%.0fs 内不再重试（不是读取失败，"
                 "按「无会话」处理）" % (self._path, self._rebuild_gap))
            return
        self._fail_streak = 0
        self._rebuild_fail = 0
        self._rebuild_gap = 0.0
        self._unavailable = False
        self._stale_logged = False
        self._last_ok_t = now
        # 重建成功只代表**读取通路**恢复；没有可识别曲目时是 idle，不是 ok。
        # 否则 health 会报 ok 而 poll() 返回 None，watcher 还会误记
        # 「恢复供数」——三种状态（读通、有会话、在供数）不能混用。
        self.state = "ok" if self.engaged else "idle"
        _log("elog 重建成功（读取通路恢复，探测结果 %s，engaged=%s）"
             % (probe, self.engaged))

    def _degraded_snapshot(self, now):
        """读失败的这一拍该给什么。

        · 刚失败一两次：给「仍然新鲜」的旧快照，界面不闪；
        · 超过 ``SNAPSHOT_TTL`` 或重建失败：返回 None，让上层走降级/就绪，
          绝不再把过期状态伪装成实时（这正是「冻在上一首」的根源）。
        """
        if self._unavailable:
            return None
        if not self._last_ok_t:
            # 一次都没成功读过：本来就没有「旧快照」可给，状态保持 error。
            return None
        if now - self._last_ok_t > SNAPSHOT_TTL:
            if not self._stale_logged:
                self._stale_logged = True
                self.state = "stale"
                _log("elog 已 %.1fs 读不到新数据，旧快照停止供数（%s）"
                     % (now - self._last_ok_t, self._state_text()))
            return None
        if not self.engaged:
            return None
        return self._snapshot()

    def poll(self):
        """返回信息 dict / None。

        三种「没有数据」必须分开：``missing``（没有 elog 文件）与 ``idle``
        （文件在、没新内容且没有可认的曲目）是正常空状态；``error / stale /
        unavailable`` 是真读不了 —— 有节流日志、有重建，且不会无限返回旧快照。
        """
        now = time.monotonic()
        if not self._path:
            self.state = "missing"
            return None
        try:
            result = self._read_new()
        except LogReadError as exc:
            return self._on_read_failure(exc, now)
        if result == "missing":
            self._on_missing(now)
            return None
        self._on_read_ok(now)
        if not self.engaged:
            self.state = "idle"
            return None
        self.state = "ok"
        return self._snapshot()
