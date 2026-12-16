# -*- coding: utf-8 -*-
"""媒体监听：SMTC 会话、WASAPI 音频探针与 QQ 音乐进度探针。

从 lyrics_overlay 抽出：播放状态采集与时间轴校准，不含 UI。
"""
import asyncio
import ctypes
import math
import os
import re
import threading
import time
import traceback
import uuid

from PySide6.QtCore import QObject, QTimer, Signal

from app.env import log, to_thread
from listening_store import is_video_site_media
from media.netease_log import NeteaseLogSource
from media.timeline import TimelineTracker
from media.title_source import TitleProgressSource


# ---- SMTC 绑定：延迟导入 ----------------------------------------------------
# 只 import winsdk 就要 ~155ms（它是一大坨 winrt 投影模块），启动关键路径上完全没必要
# 先付这笔钱。真正的导入挪到采集线程第一次跑的时候，那时主线程正在建窗/画首帧，
# 用户看到窗口的时间提前，采集数据晚一两百毫秒到达并无感。
MediaManager = None
DataReader = None


def _load_smtc() -> bool:
    """按需导入 SMTC 绑定，成功返回 True（重复调用只付一次导入）"""
    global MediaManager, DataReader
    if MediaManager is not None:
        return True
    try:
        from winsdk.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as _Mgr,
        )
        from winsdk.windows.storage.streams import DataReader as _Reader
    except ImportError:  # Python >= 3.12 的 winrt-* 命名空间包
        try:
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as _Mgr,
            )
            from winrt.windows.storage.streams import DataReader as _Reader
        except ImportError:
            log("SMTC 绑定不可用：需要 winsdk（或 winrt-Windows.Media.Control）")
            return False
    MediaManager, DataReader = _Mgr, _Reader
    return True

# ======================================================================
# 媒体监听
# ======================================================================

def _to_seconds(v) -> float:
    if hasattr(v, "total_seconds"):
        return v.total_seconds()
    return float(v) / 10_000_000.0


# 锚点软对齐参数（2026-11-15，与 QQ 桌面歌词并排实测后引入）。
# 起因：`_apply_tick` 对「上报比外推落后 1~8s」的中间地带什么都不做，于是一次
# 缓冲停顿 / 播放器换快照基准 / 小于 8s 的 seek 回退所留下的超前会**永久**固化。
# 实测《这就是爱情》：00:41:38 显示 1:32（92s）而真实进度 88.3s，超前 4.3s；
# 同一偏移一直保持到 00:41:57（外推 111.2 / 上报 106.4）——换歌才归零。
# 收敛必须慢：单拍上限 0.5s ≈ 1s/s，宁可让歌词「多停一会儿」，也不能倒着跳行。
_DRIFT_MIN = 1.0      # 抖动带：偏差不到 1s 不折腾
_DRIFT_GAIN = 0.35    # 每拍收敛偏差的 35%
_DRIFT_STEP = 0.5     # 单拍最多挪 0.5s

# SMTC 的 position 是快照，播放中只补这段年龄；超过说明播放器时间戳不可信，
# 宁可维持旧行为（直传）也不能把歌词整体带快。
_SMTC_SNAPSHOT_MAX_AGE = 0.45

# 采集轮询粒度：播放中必须明显快于歌词换行间隔，否则「等下一次 tick」本身
# 就会固定拖慢半拍。QQ 音乐 SMTC 约每 100ms 刷新一次 position，120ms 一轮
# 足以跟上，同时把 WinRT 调用频率控制在可接受范围；暂停/停止没有换行需求，
# 保持 0.5s 省电。
_POLL_PLAYING = 0.12
_POLL_IDLE = 0.5


def _live_pos(raw_pos: float, last_updated, status: str, now: float = None) -> float:
    """SMTC position 是「last_updated_time 时刻的快照」，播放中补上快照年龄。

    ⚠️ 2026-11-30 起**采集主链路已改用** ``media/timeline.TimelineTracker``：
    固定年龄窗口对「一首歌只推一次位置」的长曲目会冻死，对「戳陈旧但位置是
    最新」的播放器会重复计数，也没有按曲目时长夹取。这个函数保留下来只为
    ``[17c]`` 冒烟用例继续锁住 FileTime 换算与异常时间戳的回退语义，
    **不要再往生产链路里加新调用**。

    QQ 音乐每 ~100ms 才刷新一次 position，但 last_updated_time 在两次刷新之间
    会从 ~0.1s 涨到 ~0.32s。只取 position 会让歌词在每个刷新周期末尾慢
    0.3~0.4s，再叠加切行动画就像固定慢半秒。

    旧版曾无条件按年龄外推，遇到 position 已是最新、时间戳却陈旧 8~12s 的
    播放器会重复计数。这里只补一个很小的年龄窗口，异常时间戳直接放弃外推。
    """
    if status != "PLAYING":
        return raw_pos
    if now is None:
        now = time.time()
    try:
        if hasattr(last_updated, "timestamp"):
            ts = last_updated.timestamp()
        else:
            ts = float(last_updated) / 10_000_000.0 - 11644473600.0
        age = now - ts
    except Exception:
        return raw_pos
    if not (0.0 <= age <= _SMTC_SNAPSHOT_MAX_AGE):
        return raw_pos
    return raw_pos + age


def _sane_duration(tl) -> float:
    """播放器上报的总时长，带脏数据防护。

    实测 QQ音乐 播 30 分钟的《The Campfire》时报 end_time=34.5s，position 却已到
    127.7s；这种值既会让界面显示成「2:07 / 0:34」，也会把酷狗的 duration 对齐
    参数带歪。规则只有一条：位置是「已播放了多少」，比 end_time 硬 —— pos 明显
    超过 dur，就当作时长未知（0）。
    """
    try:
        dur = max(0.0, _to_seconds(tl.end_time))
        if dur > 0 and _to_seconds(tl.position) > dur + 2.0:
            return 0.0
        return dur
    except Exception:
        return 0.0


# 「SMTC 会话没在播、降级源在播」要持续这么久才改判（避开换曲时的短暂静音）。
# 必须定义在函数之前：它被用作默认参数，默认值在 def 时就求值。
OVERRIDE_HOLD_SECONDS = 2.0


def _decide_stale_session(audible: bool, ext_playing: bool, since: float,
                          now: float, dead_sid: str, sid: str,
                          hold: float = OVERRIDE_HOLD_SECONDS):
    """要不要把当前 SMTC 会话让位给降级源，返回 ``(override, since, dead_sid)``。

    粘性是关键：一旦认定这个会话「没播也没出声」，就要一直压住，**只在它真的
    重新出声时才放手**。不粘的话每拍都要重新等保持期，期间 SMTC 会抢回显示 ——
    实测表现为两个播放器之间反复横跳，30 秒里触发了 4 次歌词重取。
    """
    if audible:
        return False, 0.0, ""
    if not ext_playing:
        # 降级源偶尔一拍问不到（elog 正在写、标题源限流）不等于「它没在播」：
        # 已经粘住的死会话不能因此放手，否则下一拍暂停中的 QQ 音乐又会抢回
        # 显示，界面就在两个播放器之间每十几秒横跳一次（实测 2026-12-02 19:45）。
        if dead_sid == sid:
            return False, since, dead_sid
        return False, 0.0, ""
    if not since:
        since = now
    if dead_sid == sid or (now - since) >= hold:
        return True, since, sid
    return False, since, dead_sid


def _stall_track(prev, pos, since: float, now: float, eps: float = 0.05):
    """跟踪 SMTC 上报位置「纹丝不动」了多久，返回 ``(新基准, 起点, 静止秒数)``。

    QQ 音乐按了暂停仍会继续上报 ``status=PLAYING``、位置一动不动（2026-11-28
    实锤）。停得越久越能确定它其实已经不放了 —— 这是「暂停后立刻让位」的证据。
    """
    if pos is None:
        return prev, 0.0, 0.0
    if prev is None or abs(pos - prev) > eps:
        return pos, 0.0, 0.0
    if not since:
        since = now
    return prev, since, now - since


def _should_handover(audible: bool, smtc_status: str, other_playing: bool,
                     stalled: float = 0.0, stall_limit: float = 1.2) -> bool:
    """当前 SMTC 会话已经不在放、另一个音乐源在出声 → 让位要不要立等。

    `OVERRIDE_HOLD_SECONDS` 那 2 秒是给「换曲瞬间的短暂静音」留的缓冲；用户
    亲手按了暂停、另一个平台已经接着放，这 2 秒就只是迟钝（2026-12-02 报障
    「换了十几秒才切」）。另外播放器常报着 PLAYING 却把位置冻住，位置静止
    ``stall_limit`` 秒也算「已经不在放」。这里是纯函数，两档语义都钉在测试里。
    """
    if audible:
        return False
    if smtc_status != "PLAYING":
        return bool(other_playing)
    return bool(other_playing) and stalled >= stall_limit


def _process_exists_like(*needles) -> bool:
    """是否有任一进程的 exe 名包含 needles 之一（小写子串匹配）。

    Toolhelp32 快照一次几百微秒，采集线程每拍调一次可以接受；比 WMI 便宜得多，
    也不用额外依赖。用来回答「网易云这个客户端还在不在」——elog 的 pid 有时
    根本没解析出来（日志行前缀没有 pid），只能退回按进程名找。
    """
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        TH32CS_SNAPPROCESS = 0x2
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap:
            return True          # 拿不到快照就别乱下结论（宁可当成还在）

        class PROCESSENTRY32(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD),
                        ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD),
                        ("th32DefaultHeapID", ctypes.c_void_p),
                        ("th32ModuleID", wintypes.DWORD),
                        ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD),
                        ("pcPriClassBase", ctypes.c_long),
                        ("dwFlags", wintypes.DWORD),
                        ("szExeFile", ctypes.c_wchar * 260)]

        try:
            pe = PROCESSENTRY32()
            pe.dwSize = ctypes.sizeof(PROCESSENTRY32)
            needles = tuple(str(n).lower() for n in needles if n)
            ok = k32.Process32FirstW(snap, ctypes.byref(pe))
            while ok:
                name = (pe.szExeFile or "").lower()
                if any(n in name for n in needles):
                    return True
                ok = k32.Process32NextW(snap, ctypes.byref(pe))
            return False
        finally:
            k32.CloseHandle(snap)
    except Exception:
        return True             # 探测本身失败时不做任何「已退出」判定


def _pid_image(pid: str) -> str:
    """取 pid 的镜像文件名（小写）；进程不存在 / 无权限时返回空串。

    只用来回答「这个进程还在不在」：elog 快照里的 pid 是网易云写日志的那个
    实例，进程没了这条快照就不可能再变。用 kernel32 而不是 WMI/psutil，
    采集线程里不该有额外依赖和慢调用。
    """
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        h = kernel32.OpenProcess(0x1000, False, int(pid))   # QUERY_LIMITED
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_ulong(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return buf.value.replace("/", "\\").rsplit("\\", 1)[-1].lower()
            return ""
        finally:
            kernel32.CloseHandle(h)
    except Exception:
        return ""


def _autopause_target(ext_newer: bool, smtc_newer: bool, ext_kind: str) -> str:
    """两个平台都在放时，该暂停谁：``"smtc"`` / ``"netease"`` / ``""``（不动）。

    「以最后一次起播的为准」的落点是：把**另一个**停掉，别让两路声音叠着放。
    只在证据明确（时间差超过死区）时动手，拿不准就什么都不做 —— 误暂停用户
    正在听的歌比不暂停难解释得多。
    """
    if ext_newer:
        return "smtc"
    if smtc_newer and ext_kind == "netease":
        return "netease"      # 浏览器/标题源没有可靠的暂停入口，不冒险
    return ""


def _churn_gate(cur_key, key_ts, pending_key, pending_since, key, now,
                hits=0, hold=None):
    """换歌抖动抑制的纯函数版（方便单测）。

    返回 ``(是否落地, 新 pending_key, 新 pending_since, 新 hits)``。

    · 还没有当前曲目 ⇒ 立刻落地（首次识别不能等）。
    · 当前曲目已经显示够久（≥hold）且没在连换 ⇒ 正常换歌，立刻落地。
    · 正在连换（hits≥2，即短时间报出过两首以上的新曲目）⇒ 谁也别想落地，
      必须新曲目自己稳稳报够 hold 秒。
    · 否则（刚落地一首又来新的）⇒ 先压住，等这首稳够 hold 秒。
    """
    if hold is None:
        hold = CHURN_HOLD
    if cur_key is None or not key_ts:
        return True, pending_key, pending_since, 0
    calm = (now - key_ts) >= hold
    if pending_key != key:
        hits = hits + 1              # 又来一首新的：不管上首放了多久，都算一次连换
        pending_key, pending_since = key, now
    if hits >= 2:
        # 已经连换两首以上 ⇒ 谁也别想落地，必须这首自己稳够 hold 秒
        stable = (now - pending_since) >= hold
        return stable, pending_key, pending_since, (0 if stable else hits)
    if calm or (now - pending_since) >= hold:
        return True, pending_key, pending_since, 0
    return False, pending_key, pending_since, hits


def score_session(raw_status: str, audible: bool, age: float,
                  music_app: bool, sticky: bool,
                  stuck_playing: bool = False, priority: int = 0,
                  ignored: bool = False) -> tuple:
    """给一个 SMTC 会话打排序键（越大越优先）。

    返回 ``(未被忽略, 在播, 优先级, 音乐类, 与上次同源, 新鲜度)``。抽成纯函数的
    理由：这套排序规则是踩了五个坑才长成现在这样的，以前全埋在闭包里，任何一条
    被误改都只能靠真机复现发现。现在每条规则都有决策表测试兜着。

    参数都是「已经测好的事实」，不碰任何 COM 对象：

    raw_status   —— SMTC 自称的播放态短名（``_status_name`` 的结果）
    audible      —— 该进程此刻是否真的在输出声音（WASAPI）
    age          —— 时间线快照距今多少秒；负数表示时间戳不可信
    music_app    —— AUMID 是否属于音乐类应用
    sticky       —— 是否与上一拍选中的来源相同
    stuck_playing—— 自称在放、但位置为 0 且时间线陈旧且进程无声（幽灵会话）
    priority     —— 用户在「跟随优先级」里的位次（越大越优先），不在列表为 0
    ignored      —— 命中「忽略列表」：无论是否在播都排到最后

    规则来历（每条都是一次真机 bug）：

    1. ``audible`` 能把「自称暂停、其实在放」的会话救回来 —— QQ 音乐实测会
       报 PAUSED 而音频仍在输出，只看状态会把真在放的误判成停着，切错源。
    2. ``stuck_playing`` 则相反，把「自称在放、其实早死了」的压下去 —— Edge
       关掉播放页后仍留着 PLAYING+pos=0 的幽灵，它不能靠自称在放顶掉真会话。
    3. ``age > STALE_SESSION_AGE`` 直接判死刑：崩溃残留的会话永远不再更新，
       不排除就会挂在一个不动的 0.0s 上。
    4. ``sticky`` 只在「是否在播」之后比较，避免两个暂停会话之间来回跳。
    5. ``ignored`` 必须排在「是否在播」**之前**：被忽略的播放器即使正在放，
       也不能顶掉用户指定的那个。
    """
    playing = raw_status == "PLAYING"
    if not playing and audible:
        playing = True
    elif playing and stuck_playing:
        playing = False
    if age > STALE_SESSION_AGE:
        return (not ignored, False, 0, False, False, -1e9)
    # age < 0 是脏值（时间戳在未来），不能因为「负数最小」反而排到最前
    fresh = -age if age >= 0 else -1e9
    return (not ignored, playing, priority if not ignored else 0,
            music_app, sticky, fresh)


_SOURCE_RULES: tuple = ()      # 有序 [(pattern_lower, enabled)]：顺序即优先级，enabled=False 即忽略


def set_source_priority(rules) -> None:
    """设置单一有序播放器规则（EasyDesktopLyrics 式）。

    rules 元素可以是字符串（=启用，位置即优先级），或 dict
    `{"id"/"aumid"/"pattern": str, "enabled": bool}`（enabled=False 即忽略）。
    """
    global _SOURCE_RULES
    norm = []
    for r in (rules or ()):
        if isinstance(r, dict):
            pat = str(r.get("id") or r.get("aumid") or r.get("pattern") or "").strip().lower()
            en = bool(r.get("enabled", True))
        elif isinstance(r, (tuple, list)) and len(r) == 2:
            pat = str(r[0]).strip().lower()
            en = bool(r[1])
        else:
            pat = str(r).strip().lower()
            en = True
        if pat:
            norm.append((pat, en))
    _SOURCE_RULES = tuple(norm)


def set_source_prefs(priority=None, ignore=None) -> None:
    """向后兼容旧的两个 config 键：合成单一有序规则（优先项启用、忽略项禁用）。"""
    rules = [(str(p).strip().lower(), True) for p in (priority or ()) if str(p).strip()]
    rules += [(str(p).strip().lower(), False) for p in (ignore or ()) if str(p).strip()]
    set_source_priority(rules)


def set_auto_pause(on: bool) -> None:
    """两个平台一起放时，是否把「不是最后起播的那个」暂停掉。"""
    global _AUTO_PAUSE_OTHER
    _AUTO_PAUSE_OTHER = bool(on)


_AUTO_PAUSE_OTHER = True


def source_rank(aumid: str):
    """AUMID -> (priority, ignored)。按规则**顺序取第一条命中**：命中禁用项=忽略，
    命中启用项=优先级（越靠前越高）；都不命中=(0, False)。
    """
    aid = (aumid or "").lower()
    n = len(_SOURCE_RULES)
    for i, (pat, en) in enumerate(_SOURCE_RULES):
        if pat and pat in aid:
            if not en:
                return 0, True
            return n - i, False
    return 0, False


def _status_name(ps) -> str:
    """把 SMTC PlaybackStatus 归一化成 'PLAYING'/'PAUSED'/… 这类短名。

    两代投影的 str() 行为不一样：py3.8 的 winsdk 给「全限定名」
    （…PlaybackStatus.PLAYING），py3.12 的 winrt-* 3.2.1 却给裸数字（'4'）——
    1.0.4 构建曾因此把「正在播放」判成非播放，歌词整体冻结。
    枚举的 .name 在两代投影里都稳定，优先取它，str() 只作兜底。
    """
    name = getattr(ps, "name", None)
    if isinstance(name, str) and name:
        return name
    return str(ps).split(".")[-1]


# ======================================================================
# WASAPI 音频会话探针（SMTC 之外的「真的在出声吗」真相源）
# ======================================================================

class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


def _guid(text: str) -> "_GUID":
    u = uuid.UUID(text)
    g = _GUID()
    g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
    for i, b in enumerate(u.bytes[8:]):
        g.Data4[i] = b
    return g


_CLSID_MMDEVICE_ENUM = _guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_IID_MMDEVICE_ENUM = _guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_SESSION_MANAGER2 = _guid("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
_IID_SESSION_CONTROL2 = _guid("{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}")
# 设备电平表：设备级「此刻有没有声音」，与是哪个进程送的无关（仅诊断用）
_IID_AUDIO_METER = _guid("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")

_AUDIO_STATE_ACTIVE = 1        # AudioSessionStateActive


class _AudioProbe:
    """判断「某个播放器进程此刻是否真的在往默认输出设备送音频」。

    为什么需要它：QQ 音乐等播放器会偶发 **SMTC 僵死**——音乐还在正常放，
    但 SMTC 的 playback_status 变成 PAUSED、timeline.position 再也不更新
    （实测 2026-11-12 22:46:42：位置冻在 104.7s，last_updated_time 陈旧度
    一路涨到 134s，而 QQ 音乐界面显示仍在播放）。只信 SMTC 就会把歌词和
    进度条一起冻在原地，用户看到的就是「完全不同步，重新获取也没用」——
    重新抓词救不了停摆的时钟，所以必须在 SMTC 之外再找一个真相源。

    WASAPI 的 IAudioSessionControl2::GetState 与 SMTC 完全独立：
    AudioSessionStateActive 表示该进程正在向这个设备送音频（真在放），
    Inactive/Expired 表示没在出声（真暂停 / 已释放）。

    ⚠️ 2026-11-13 事故教训：2.0.3 曾把 CoInitializeEx(APARTMENTTHREADED)
    直接做在 SMTC 采集线程上——商店版（MSIX 沙箱）里该线程随后在
    try_get_media_properties_async 上永久挂死（日志停在「SMTC 会话切换」，
    连心跳都不再打，歌词彻底不获取）。普通进程复现不出（公寓模型行为不同），
    但不能赌环境：**WASAPI 枚举必须放在自己的线程里**，采集线程只读快照，
    两个 COM 世界互不相干。探针线程就算整个挂死/被沙箱拒绝，应用行为也只是
    退回「只信 SMTC」（= 2.0.2 及更早），绝不会拖死歌词。
    """

    def __init__(self, interval: float = 1.0):
        self._interval = interval
        self._lock = threading.Lock()
        self._table = {}           # 进程名小写 -> 是否 ACTIVE（快照）
        self._levels = {}          # 进程名小写 -> 该进程会话电平峰值（快照，-1=未知）
        self._stamp = 0.0          # 快照时间（monotonic）
        self._peak = -1.0          # 默认输出设备电平峰值（0~1，-1=未知）
        self._peak_stamp = 0.0     # 峰值采样时间（monotonic）
        self._stop = threading.Event()
        _AudioProbe._instances.append(self)
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="audio-probe")
        self._thread.start()

    # 进程退出前把探针线程停干净：os._exit 直接 ExitProcess，线程若正卡在
    # COM 调用里，终止瞬间会偶发 0xC0000005（自检日志已 PASS 却报崩溃）。
    _instances = []

    @classmethod
    def stop_all(cls, timeout: float = 2.0):
        """要求所有探针线程收工，最多等 timeout 秒（供退出/自检使用）。"""
        for it in list(cls._instances):
            it._stop.set()
        deadline = time.monotonic() + max(0.1, timeout)
        for it in list(cls._instances):
            th = getattr(it, "_thread", None)
            if th is None or not th.is_alive():
                continue
            th.join(max(0.05, deadline - time.monotonic()))
        cls._instances.clear()

    # ---------- 后台线程：所有 COM 调用只发生在这里 ----------
    def _loop(self):
        ole = None
        first = True
        while not self._stop.is_set():
            table = {}
            levels = {}
            try:
                if ole is None:
                    ole = ctypes.OleDLL("ole32")
                    # 0x2 = COINIT_APARTMENTTHREADED（本线程私有，随便选）
                    ole.CoInitializeEx(None, 0x2)
                table, levels, peak = self._enumerate(ole)
            except Exception:
                table, levels, peak = {}, {}, -1.0
            if first:
                first = False
                if table:
                    log("WASAPI 音频会话枚举可用（%d 个会话），SMTC 僵死兜底已开启"
                        % len(table))
                else:
                    log("WASAPI 音频会话枚举不可用（沙箱限制或无输出设备），"
                        "SMTC 僵死兜底关闭（不影响其它功能）")
            with self._lock:
                self._table = table
                self._levels = levels
                self._stamp = time.monotonic()
                self._peak = peak
                self._peak_stamp = self._stamp
            time.sleep(self._interval)

    # ---------- COM 基础设施（仅探针线程调用） ----------

    # 每次调用现建一个 WINFUNCTYPE 原型，虽然当前调用期间原型是活的，但它一旦
    # 被 GC 就会释放底层 thunk —— 探针线程正卡在 COM 调用里、主线程 os._exit
    # 又同时回收解释器对象时，实测偶发 0xC0000409（selftest 8 次里挂 1 次，
    # 退出码 -1073740791，日志里 PASS 已写完却仍判失败）。原型本身没什么成本，
    # 按签名缓存住、活到进程结束即可彻底回避这类竞态。
    _PROTO_CACHE = {}
    _PROTO_LOCK = threading.Lock()

    @staticmethod
    def _call(ptr, index, restype, *argtypes):
        """取 COM 对象 vtable[index] 并绑定成可调用的函数对象。"""
        vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        key = (restype, argtypes)
        proto = _AudioProbe._PROTO_CACHE.get(key)
        if proto is None:
            proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
            with _AudioProbe._PROTO_LOCK:
                _AudioProbe._PROTO_CACHE.setdefault(key, proto)
                proto = _AudioProbe._PROTO_CACHE[key]
        return proto(vtbl[index])

    def _release(self, ptr):
        try:
            self._call(ptr, 2, ctypes.c_ulong)(ptr)
        except Exception:
            pass

    def _enumerate(self, ole):
        """枚举默认输出设备上的音频会话 + 该设备的电平峰值。

        返回 (会话表, 峰值)。峰值来自 IAudioMeterInformation，是
        **设备级**信号（与哪个进程送的音频无关），停摆诊断用它回答
        「此刻到底有没有声音」。取不到给 -1.0，绝不冒充 0 —— 诊断里
        0 会被读成「确实静音」。
        """
        out = {}
        levels = {}        # 进程名小写 -> 该进程所有会话里最大的电平峰值
        peak = -1.0
        enum_dev = ctypes.c_void_p()
        mgr = ctypes.c_void_p()
        enum_sess = ctypes.c_void_p()
        dev = ctypes.c_void_p()
        try:
            hr = ole.CoCreateInstance(
                ctypes.byref(_CLSID_MMDEVICE_ENUM), None, 1,
                ctypes.byref(_IID_MMDEVICE_ENUM), ctypes.byref(enum_dev))
            if hr != 0:
                return out, levels, peak
            # eRender=0, eConsole=0
            if self._call(enum_dev, 4, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                          ctypes.POINTER(ctypes.c_void_p))(enum_dev, 0, 0,
                                                           ctypes.byref(dev)) != 0:
                return out, levels, peak
            # 设备电平（设备级，仅诊断用）：失败不影响会话枚举
            meter = ctypes.c_void_p()
            try:
                if self._call(dev, 3, ctypes.c_ulong, ctypes.POINTER(_GUID),
                              ctypes.c_ulong, ctypes.c_void_p,
                              ctypes.POINTER(ctypes.c_void_p))(
                        dev, ctypes.byref(_IID_AUDIO_METER), 1, None,
                        ctypes.byref(meter)) == 0:
                    pk = ctypes.c_float()
                    if self._call(meter, 3, ctypes.c_ulong,
                                  ctypes.POINTER(ctypes.c_float))(
                            meter, ctypes.byref(pk)) == 0:
                        peak = float(pk.value)
            except Exception:
                peak = -1.0
            finally:
                if meter:
                    self._release(meter)
            if self._call(dev, 3, ctypes.c_ulong, ctypes.POINTER(_GUID), ctypes.c_ulong,
                          ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                    dev, ctypes.byref(_IID_SESSION_MANAGER2), 1, None,
                    ctypes.byref(mgr)) != 0:
                return out, levels, peak
            # IAudioSessionManager2::GetSessionEnumerator = vtable[5]
            if self._call(mgr, 5, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p))(
                    mgr, ctypes.byref(enum_sess)) != 0:
                return out, levels, peak
            count = ctypes.c_int()
            self._call(enum_sess, 3, ctypes.c_ulong, ctypes.POINTER(ctypes.c_int))(
                enum_sess, ctypes.byref(count))
            for i in range(count.value):
                ctl = ctypes.c_void_p()
                if self._call(enum_sess, 4, ctypes.c_ulong, ctypes.c_int,
                              ctypes.POINTER(ctypes.c_void_p))(enum_sess, i,
                                                              ctypes.byref(ctl)) != 0:
                    continue
                try:
                    ctl2 = ctypes.c_void_p()
                    pid = ctypes.c_ulong(0)
                    state = ctypes.c_int(0)
                    hr2 = self._call(ctl, 0, ctypes.c_ulong, ctypes.POINTER(_GUID),
                                     ctypes.POINTER(ctypes.c_void_p))(
                        ctl, ctypes.byref(_IID_SESSION_CONTROL2), ctypes.byref(ctl2))
                    if hr2 == 0:
                        # IAudioSessionControl2: GetProcessId=14, GetState=3
                        self._call(ctl2, 14, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong))(
                            ctl2, ctypes.byref(pid))
                        self._call(ctl2, 3, ctypes.c_ulong, ctypes.POINTER(ctypes.c_int))(
                            ctl2, ctypes.byref(state))
                        self._release(ctl2)
                    else:
                        self._call(ctl, 3, ctypes.c_ulong, ctypes.POINTER(ctypes.c_int))(
                            ctl, ctypes.byref(state))
                    name = _pid_image_name(pid.value)
                    # 单会话电平峰值：IAudioSessionControl(QI IAudioMeterInformation)
                    # 实测可用（2026-12-13：醉里音乐 0.48、暂停的 QQ 音乐 0.000000）。
                    # 这是**按进程**的真相：设备电平会被别的播放器撑起来，判断不了
                    # 「这个播放器自己有没有在出声」。
                    pk = -1.0
                    meter = ctypes.c_void_p()
                    try:
                        if self._call(ctl, 0, ctypes.c_ulong, ctypes.POINTER(_GUID),
                                      ctypes.POINTER(ctypes.c_void_p))(
                                ctl, ctypes.byref(_IID_AUDIO_METER),
                                ctypes.byref(meter)) == 0:
                            f = ctypes.c_float()
                            if self._call(meter, 3, ctypes.c_ulong,
                                          ctypes.POINTER(ctypes.c_float))(
                                    meter, ctypes.byref(f)) == 0:
                                pk = float(f.value)
                    except Exception:
                        pk = -1.0
                    finally:
                        if meter:
                            self._release(meter)
                    if name:
                        key = name.lower()
                        # 同一进程可能有多个会话，任一 ACTIVE 即算在出声
                        out[key] = out.get(key, False) or (state.value == _AUDIO_STATE_ACTIVE)
                        if pk >= 0.0:
                            levels[key] = max(levels.get(key, 0.0), pk)
                finally:
                    self._release(ctl)
        except Exception:
            pass
        finally:
            for p in (enum_sess, mgr, dev, enum_dev):
                if p:
                    self._release(p)
        return out, levels, peak

    # ---------- 对外（快照读取，线程安全，绝不做 COM） ----------
    def active_processes(self):
        """返回 {进程名小写: 是否 ACTIVE} 的快照副本；探针不可用时为空 dict。"""
        with self._lock:
            return dict(self._table)

    def process_level(self, aumid: str) -> float:
        """该进程所有音频会话里最大的电平峰值；探针不可用/没有 meter 返回 -1。

        ``0.0`` 是**肯定**没出声（静音/暂停），``-1`` 是「不知道」，两者绝不能混用。
        """
        proc = _aumid_process(aumid)
        if not proc:
            return -1.0
        with self._lock:
            levels, stamp = dict(self._levels), self._stamp
        if not levels or time.monotonic() - stamp > max(5.0, self._interval * 5):
            return -1.0
        if proc in levels:
            return levels[proc]
        for k, v in levels.items():
            if k.rsplit(".", 1)[0] == proc or k.startswith(proc):
                return v
        return -1.0

    def is_active(self, aumid: str) -> bool:
        """SMTC 的 AUMID（如 'QQMusic.exe' / 'SpotifyAB.SpotifyMusic_xxx!Spotify'）
        对应的进程是否正在输出音频。拿不准时一律返回 False（保持旧行为）。"""
        proc = _aumid_process(aumid)
        if not proc:
            return False
        with self._lock:
            table, stamp = dict(self._table), self._stamp
        # 快照太陈旧 = 探针线程已挂/被沙箱拒绝 → 视为不可用，宁可不适配也不误判
        if not table or time.monotonic() - stamp > max(5.0, self._interval * 5):
            return False
        active = table.get(proc)
        if active is None:
            # 名字对不齐时退一步做前缀匹配（'qqmusic' vs 'qqmusiclite' 之类）
            for k, v in table.items():
                if k.rsplit(".", 1)[0] == proc or k.startswith(proc):
                    active = v
                    break
        if not active:
            return False
        # 会话状态 Active 不等于真的在出声：QQ 音乐暂停后会话仍可能挂着
        # Active，僵死桥接会把它误判成 PLAYING，导致暂停后歌词继续往后走。
        # 优先用**该进程自己的会话电平**（实测可用）：这台机器上放着的醉里音乐
        # 0.48、暂停的 QQ 音乐 0.000000，而设备电平被前者撑着，区分不了两者。
        level = self.process_level(aumid)
        if level >= 0.0:
            return level > 0.002
        # 拿不到 per-session meter 才退回设备电平（旧行为）
        peak = self.device_peak()
        return not (peak >= 0 and peak <= 0.002)

    def is_process_silent(self, aumid: str) -> bool:
        """该 AUMID 对应的进程此刻是否**确定**没有在出声。

        与 :meth:`is_active` 相反，这里只在拿到**肯定证据**时返回 True：
          · 默认输出设备此刻电平为 0（设备级，最硬的证据）；
          · 该进程有音频会话、但状态不是 ACTIVE。
        探针不可用（表为空/快照陈旧）时返回 False —— 拿不到证据不等于没声音。

        「该进程在会话表里完全找不到」**不算**证据：它可能把声音送到了
        另一条输出路径（蓝牙/HDMI），此时设备电平照样能证明有声音。用
        「找不到 + 设备静音」当证据会误伤正在用蓝牙外放的用户。

        反向桥接（判「真暂停」）靠它兜底；正向桥接（判「僵死但还在放」）
        靠 :meth:`is_active`。
        """
        proc = _aumid_process(aumid)
        if not proc:
            return False
        with self._lock:
            table, stamp = dict(self._table), self._stamp
        if not table or time.monotonic() - stamp > max(5.0, self._interval * 5):
            return False        # 探针不可用 → 不作判据
        # 该进程自己的会话电平为 0 ⇒ 肯定没在出声（比设备级更准：
        # 别的播放器在放时设备电平不为 0，看不出这个进程其实已经暂停）。
        level = self.process_level(aumid)
        if 0.0 <= level <= 0.002:
            return True
        # 设备电平为 0 ⇒ 整个默认输出设备此刻没有任何声音 ⇒ 肯定没在放
        peak = self.device_peak()
        if 0.0 <= peak <= 0.002:
            return True
        active = table.get(proc)
        if active is None:
            for k, v in table.items():
                if k.rsplit(".", 1)[0] == proc or k.startswith(proc):
                    active = v
                    break
        # 会话存在但不 ACTIVE ⇒ 该进程确实没在出声
        return active is False

    def device_peak(self) -> float:
        """默认输出设备此刻的电平峰值（0~1）；探针不可用/陈旧返回 -1。

        这是唯一与播放器声明无关的信号：不看 SMTC，也不看某个会话的状态。
        停摆诊断靠它区分「真的没声音」与「有声音但播放器说暂停」。
        """
        with self._lock:
            pk, stamp = self._peak, self._peak_stamp
        if stamp <= 0 or time.monotonic() - stamp > max(5.0, self._interval * 5):
            return -1.0
        return pk


# ======================================================================
# QQ 音乐进度校准探针（只读 UI Automation，手动一次性触发）
# ======================================================================
# 为什么需要：SMTC 偶发僵死时位置会停更，本地外推只能「撑」，撑久了就会偏；
# WASAPI 只知道「还在出声」，给不出真实秒数。QQ 音乐窗口里的进度文本/进度条
# 是唯一不注入、不读缓存、不点击播放器的真实锚点。
#
# 约束（与 _AudioProbe 同一套纪律）：
#   · 所有 COM 调用只在独立 STA 线程里发生，绝不上采集线程 / UI 线程；
#   · 只读：不点击、不拖动、不激活窗口、不抢焦点；
#   · 一次性：只有用户点菜单才跑，不常驻、不轮询、失败自动降级；
#   · 刷歌页没有 mm:ss 文本时，用 UIA 矩形 + PrintWindow 内存截图读进度条比例。
#     截图只存在于内存，不落盘、不激活窗口、不抢焦点。
#
# 必须用 UIA3（CLSID_CUIAUTOMATION8）：2026-11-23 实测 UIA2 在 QQ 音乐窗口上
# 整棵树只返回 1 个元素，读不到任何文本；UIA3 返回 60+ 个，进度文本可稳定读取。
_UIA_CLSID_CUIAUTOMATION8 = _guid("{E22AD333-B25F-460C-83D0-0581107395C9}")
_UIA_IID_IUIAUTOMATION = _guid("{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}")
_UIA_TREE_DESCENDANTS = 4
_UIA_PROP_CONTROLTYPE = 30003
_UIA_PROP_NAME = 30005
_UIA_PROP_BOUNDING = 30001
_UIA_TEXT_CONTROLTYPE = 50020
_VT_BSTR = 8
_VT_I4 = 3
_VT_ARRAY_R8 = 0x2005

_QQ_MMSS_RE = re.compile(r"^\s*(\d{1,3}):([0-5]\d)\s*$")


class _UIAVariant(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort),
                ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("data", ctypes.c_ubyte * 16)]


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def _uia_call(ptr, index, restype, *argtypes):
    """取 COM 对象 vtable[index] 并绑定成可调用函数（仅探针线程调用）。"""
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(vtbl[index])


def _uia_release(ptr):
    try:
        _uia_call(ptr, 2, ctypes.c_long)(ptr)
    except Exception:
        pass


def _parse_mmss(text: str):
    """' 03:59' -> 239.0；不是 mm:ss 返回 None（不猜、不做宽松转换）。"""
    m = _QQ_MMSS_RE.match(text or "")
    if not m:
        return None
    return float(int(m.group(1)) * 60 + int(m.group(2)))


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32),
                ("biWidth", ctypes.c_int32),
                ("biHeight", ctypes.c_int32),
                ("biPlanes", ctypes.c_uint16),
                ("biBitCount", ctypes.c_uint16),
                ("biCompression", ctypes.c_uint32),
                ("biSizeImage", ctypes.c_uint32),
                ("biXPelsPerMeter", ctypes.c_int32),
                ("biYPelsPerMeter", ctypes.c_int32),
                ("biClrUsed", ctypes.c_uint32),
                ("biClrImportant", ctypes.c_uint32)]


def _qq_capture_window(hwnd):
    """PrintWindow 抓一帧到内存，返回 (BGRA bytes, w, h, win_x, win_y)。

    PW_RENDERFULLCONTENT(2) 实测能在窗口被其他窗口遮挡时抓到 QQ 音乐刷歌页，
    且不会激活窗口。最小化窗口直接失败，不自动恢复、不抢焦点。
    """
    if not hwnd:
        return None
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        user32.IsIconic.argtypes = [ctypes.c_void_p]
        user32.IsIconic.restype = ctypes.c_int
        if user32.IsIconic(ctypes.c_void_p(hwnd)):
            return None
        user32.GetWindowRect.argtypes = [ctypes.c_void_p,
                                         ctypes.POINTER(_RECT)]
        user32.GetWindowRect.restype = ctypes.c_int
        rect = _RECT()
        if not user32.GetWindowRect(ctypes.c_void_p(hwnd),
                                    ctypes.byref(rect)):
            return None
        w = int(rect.right - rect.left)
        h = int(rect.bottom - rect.top)
        if w < 200 or h < 120 or w * h > 40_000_000:
            return None
        user32.GetWindowDC.argtypes = [ctypes.c_void_p]
        user32.GetWindowDC.restype = ctypes.c_void_p
        user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.ReleaseDC.restype = ctypes.c_int
        user32.PrintWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_uint]
        user32.PrintWindow.restype = ctypes.c_int
        gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
        gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p,
                                                 ctypes.c_int, ctypes.c_int]
        gdi32.CreateCompatibleBitmap.restype = ctypes.c_void_p
        gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.SelectObject.restype = ctypes.c_void_p
        gdi32.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                    ctypes.c_uint, ctypes.c_uint,
                                    ctypes.c_void_p, ctypes.c_void_p,
                                    ctypes.c_uint]
        gdi32.GetDIBits.restype = ctypes.c_int
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        gdi32.DeleteObject.restype = ctypes.c_int
        gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
        gdi32.DeleteDC.restype = ctypes.c_int

        src = user32.GetWindowDC(ctypes.c_void_p(hwnd))
        if not src:
            return None
        mem = bmp = old = None
        try:
            mem = gdi32.CreateCompatibleDC(src)
            bmp = gdi32.CreateCompatibleBitmap(src, w, h)
            if not mem or not bmp:
                return None
            old = gdi32.SelectObject(mem, bmp)
            if not user32.PrintWindow(ctypes.c_void_p(hwnd), mem, 2):
                return None
            bi = _BITMAPINFOHEADER()
            bi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            bi.biWidth = w
            bi.biHeight = -h
            bi.biPlanes = 1
            bi.biBitCount = 32
            buf = ctypes.create_string_buffer(w * h * 4)
            if gdi32.GetDIBits(mem, bmp, 0, h, buf,
                               ctypes.byref(bi), 0) != h:
                return None
            return (buf.raw, w, h, int(rect.left), int(rect.top))
        finally:
            if mem and old:
                gdi32.SelectObject(mem, old)
            if bmp:
                gdi32.DeleteObject(bmp)
            if mem:
                gdi32.DeleteDC(mem)
            user32.ReleaseDC(ctypes.c_void_p(hwnd), src)
    except Exception:
        return None


def _qq_bar_candidate(rects, win_rect):
    """从 UIA 矩形里挑刷歌页底部进度条，返回绝对坐标 (x,y,w,h)。

    QQ 音乐同一进度条会同时给出外层 1495px 与内层 1470px 两个矩形；取更窄的
    内层轨道，填充比例才不会被左右留白拉偏。页面里的歌曲卡片、滚动容器和
    窗口外的预加载页都用「位于窗口下半部、完整落在窗口内、宽而矮」排除。
    """
    cands = _qq_bar_candidates(rects, win_rect)
    if not cands:
        return None
    return cands[0]


def _qq_bar_candidates(rects, win_rect):
    """返回全部候选进度条，最靠下/最窄的排前面。"""
    left, top, win_w, win_h = win_rect
    if win_w <= 0 or win_h <= 0:
        return []
    min_w = max(200.0, win_w * 0.45)
    cands = []
    for raw in rects or ():
        if not raw or len(raw) != 4:
            continue
        try:
            x, y, w, h = (float(v) for v in raw)
        except (TypeError, ValueError):
            continue
        rx, ry = x - left, y - top
        if w < min_w or h < 6 or h > 80 or w / max(1.0, h) < 8.0:
            continue
        if rx < -2 or ry < win_h * 0.55:
            continue
        if rx + w > win_w + 2 or ry + h > win_h + 2:
            continue
        cands.append((rx, ry, w, h, x, y))
    if not cands:
        return []
    # 最靠下优先；同一 y 上外层/内层并存时取更窄的内层轨道。
    cands.sort(key=lambda c: (-c[1], c[2], c[3]))
    return [(x, y, w, h) for _rx, _ry, w, h, x, y in cands]


def _qq_rgb_at(buf, w, x, y):
    i = (y * w + x) * 4
    return (buf[i + 2], buf[i + 1], buf[i])


def _qq_color_dist(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])


def _qq_median_color(buf, w, x0, x1, y):
    vals = [_qq_rgb_at(buf, w, x, y) for x in range(x0, x1)]
    if not vals:
        return (0, 0, 0)
    return tuple(sorted(v[c] for v in vals)[len(vals) // 2]
                 for c in range(3))


def _qq_bar_ratio(buf, w, h, bar, win_x, win_y):
    """读进度条填充比例，返回 (ratio, contrast, row_y)；不可信返回 None。

    逐行找左右两端色差最大的行，再从左往右找第一次持续 12 列接近右轨道色的
    位置。额外要求边缘在 8 像素内完成大部分颜色跃迁，避免把渐变背景误判成
    进度条。
    """
    if not buf or not bar:
        return None
    lx, ly, lw, lh = bar
    x0 = int(round(lx - win_x))
    y0 = int(round(ly - win_y))
    x1 = int(round(lx + lw - win_x))
    y1 = int(round(ly + lh - win_y))
    x0, x1 = max(0, x0), min(w - 1, x1)
    y0, y1 = max(0, y0), min(h - 1, y1)
    if x1 - x0 < 200 or y1 - y0 < 2:
        return None
    span = x1 - x0 + 1
    edge_margin = max(6, span // 100)
    best = None
    for y in range(y0, y1 + 1):
        left = _qq_median_color(buf, w, x0, x0 + max(6, span // 12), y)
        right = _qq_median_color(buf, w, x1 - max(6, span // 12) + 1,
                                 x1 + 1, y)
        contrast = _qq_color_dist(left, right)
        if contrast < 60:
            continue
        row = [_qq_rgb_at(buf, w, x, y) for x in range(x0, x1 + 1)]
        edge = None
        run = 0
        for i, color in enumerate(row):
            if _qq_color_dist(color, right) < _qq_color_dist(color, left):
                run += 1
                if run >= 12:
                    edge = i - 11
                    break
            else:
                run = 0
        if edge is None or edge < edge_margin or edge > span - edge_margin:
            continue
        a = row[max(0, edge - 4)]
        b = row[min(span - 1, edge + 4)]
        sharpness = _qq_color_dist(a, b) / float(contrast)
        if sharpness < 0.55:
            continue
        score = contrast * sharpness
        if best is None or score > best[0]:
            best = (score, edge / float(max(1, span - 1)), contrast, y)
    if best is None:
        return None
    return (best[1], best[2], best[3])


def _qq_bar_position(first_ratio, second_ratio, duration_hint,
                     playing=True):
    """把两次进度条比例换算成播放位置；静止/无时长/越界一律拒绝。"""
    try:
        dur = float(duration_hint)
        first = float(first_ratio)
    except (TypeError, ValueError):
        return None
    if dur <= 0 or not (0.004 <= first <= 0.996):
        return None
    if not playing:
        return min(dur, max(0.0, first * dur))
    if second_ratio is None:
        return None
    try:
        second = float(second_ratio)
    except (TypeError, ValueError):
        return None
    if not (0.004 <= second <= 0.996):
        return None
    if second <= first + 0.0001:
        return None
    return min(dur, max(0.0, second * dur))


def _qq_rate_from_ratios(first_ratio, second_ratio, elapsed,
                         duration_hint=1.0):
    """两次进度条比例 → 播放倍速；只接受正常 0.5x~2x 的移动。"""
    try:
        first = float(first_ratio)
        second = float(second_ratio)
        dt = float(elapsed)
        dur = float(duration_hint)
    except (TypeError, ValueError):
        return None
    if dur <= 0 or dt <= 0.05 or not (0.004 <= first <= 0.996):
        return None
    if not (0.004 <= second <= 0.996) or second <= first:
        return None
    rate = (second - first) * dur / dt
    return rate if 0.45 <= rate <= 2.2 else None


def _qq_progress_from_ticks(ticks, duration_hint: float = 0.0):
    """从两次采样里挑出「当前进度」和「总时长」。

    ticks: [(第一次秒值, 第二次秒值), ...]
    规则（宁可不校准，也不校准错）：
      · 只有**唯一一个**值在增大 → 它就是当前进度，其余取最大者为总时长；
      · 一个都没动（播放器暂停）→ 用 SMTC 已确认的总时长做裁判：与它相差
        2s 以内的那个是总时长，另一个才是当前进度；
      · 两个以上在动（页面动画/换歌瞬间）→ 放弃。
    任何情况下都要求「进度 ≤ 总时长」，否则视为读错。
    """
    moving = [(a, b) for a, b in ticks if b > a]
    if len(moving) > 1:
        return None
    if len(moving) == 1:
        cur = moving[0][1]
        still = [a for a, b in ticks if b == a and a > 0]
        if not still:
            return None
        dur = max(still)
        if cur < 1.0 or cur > dur + 2.0:
            return None
        return cur, dur
    # 全静止：靠已确认的总时长区分「进度」与「总长」，两者必须是不同的值
    if duration_hint <= 0:
        return None
    values = sorted({a for a, _b in ticks})
    near = [v for v in values if abs(v - duration_hint) <= 2.0]
    if len(near) != 1:
        return None
    dur = near[0]
    rest = [v for v in values if v != dur]
    if len(rest) != 1:
        return None
    cur = rest[0]
    if cur > dur:
        return None
    return cur, dur


def _qq_refine_flip(cur: float, reader, deadline: float,
                    poll: float = 0.06):
    """把「每秒翻一次」的文本压到亚秒精度。

    文本值 `cur` 对应的真实位置在 [cur, cur+1) 之间，中点误差 ±0.5s。这里盯住
    它翻到 `cur+1` 的那一刻：翻牌瞬间真实位置恰好是整秒，于是把锚点定在那一刻，
    误差只剩轮询间隔（≤poll）。

    返回 (位置, 锚点单调时钟)。没等到翻牌就退回中点估计。
    reader() 读不到值时返回 None（视为本次跳过，不中断）。
    """
    pos, anchor = cur + 0.5, time.monotonic()
    while time.monotonic() < deadline:
        time.sleep(poll)
        t0 = time.monotonic()
        value = reader()
        t1 = time.monotonic()
        if value is not None and value > cur:
            return float(value), (t0 + t1) / 2.0
    return pos, anchor


def _calib_is_stale_snapshot(pos: float, snapshot) -> bool:
    """SMTC 是否仍停在「手动校准那一刻的旧快照」上。

    校准刚完成时，SMTC 往往仍冻在僵死值（可能比真实进度靠前，也可能靠后）。
    只要它报的还是同一个值，就说明没恢复，必须继续用校准后的锚点；一旦值变了
    （SMTC 恢复上报 / 用户 seek / 切歌），立即交回原链路。

    这比「保护 5 秒」更稳：5 秒后若仍卡在旧值，硬对齐会把刚校准的进度一把拽回，
    而这恰恰是最需要保护的场景。
    """
    return snapshot is not None and abs(pos - snapshot) < 0.1


_QUEUE_TEXT_NOISE = {"MV", "力", "劥", "劦", "取消喜欢", "更多操作", "定位",
                     "播放", "暂停", "已开始播放提示", "立即续费"}


def _queue_rows_from_elements(elements):
    """把 QQ 音乐「播放队列」的 UIA 元素聚合成可见行。

    elements: [(name, control_type, [x, y, w, h] | None), ...]
    返回 [{title, artist, y, queue_play}]，按屏幕 y 排序。

    行结构以「歌名列」为锚点（x 固定、图标在右侧），而不是依赖播放按钮：
    播放按钮只在鼠标悬停某行时才出现在 UIA 树里。queue_play 只有在元素中
    恰好带播放按钮时才有值，否则为 None，由 play_queue_item 悬停后重读。
    """
    texts = []
    for name, ctype, bounds in elements:
        if ctype != _UIA_TEXT_CONTROLTYPE or not bounds:
            continue
        text = (name or "").strip()
        if not text or text in _QUEUE_TEXT_NOISE:
            continue
        x, y, w, h = bounds
        if w <= 0 or h <= 0:
            continue
        texts.append((y + h / 2.0, x, text, bounds))
    if not texts:
        return []
    counts = {}
    for _y, x, _t, _b in texts:
        key = int(round(x))
        counts[key] = counts.get(key, 0) + 1
    col = max(counts, key=lambda k: (counts[k], k))
    texts = [t for t in texts if abs(t[1] - col) <= 3]
    texts.sort(key=lambda t: (t[0], t[1]))
    rows = []
    i = 0
    while i < len(texts):
        ty, _x, name, bounds = texts[i]
        artist = ""
        if i + 1 < len(texts) and 18 <= texts[i + 1][0] - ty <= 30:
            artist = texts[i + 1][2]
            i += 2
        else:
            i += 1
        play = None
        for ename, etype, eb in elements:
            if etype != 50000 or (ename or "").strip() != "播放" or not eb:
                continue
            if abs((eb[1] + eb[3] / 2.0) - ty) <= 26:
                play = [int(round(eb[0] + eb[2] / 2.0)),
                        int(round(eb[1] + eb[3] / 2.0))]
                break
        rows.append({"title": name, "artist": artist,
                     "y": int(round(ty)), "queue_play": play})
    seen, out = set(), []
    for row in rows:
        key = (row["title"], row["artist"])
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out


class _QQMusicProbe:
    """一次性读取 QQ 音乐窗口里的播放进度（只读 UIA3，独立 STA 线程）。

    调用方只需 `read(timeout)`：内部起线程、超时就放弃（daemon 线程），
    绝不会把 UI 线程或 SMTC 采集线程拖住。
    """

    WINDOW_EXES = ("qqmusic.exe", "qmbrowser.exe")
    # 同一时刻只允许一个探针线程：超时后旧线程可能还在收尾，
    # 用户连点菜单不能叠出第二个 COM 公寓。用「令牌 + 超时接管」而不是
    # 裸锁：万一某个线程永久卡在 UIA 里，20 秒后允许新探针接管，
    # 否则功能会被一次卡死永久废掉。旧线程收尾时令牌对不上，不会误放新锁。
    _gate_lock = threading.Lock()
    _gate_owner = None
    _gate_ts = 0.0
    _gate_seq = 0
    GATE_STALE = 20.0

    def __init__(self):
        self._oleaut = None

    # ---------- 对外 ----------
    def read(self, timeout: float = 4.0, duration_hint: float = 0.0,
             playing: bool = True) -> dict:
        """读取一次 QQ 音乐进度。

        duration_hint：SMTC 已确认的总时长，只在「暂停导致两次采样都不变」时
        用来区分当前进度与总时长；给 0 就只接受「有值在前进」的情况。
        playing：调用方当前是否在播放；暂停时不做翻转盯帧（值本来就不会变）。
        """
        # 令牌状态放类上（所有实例共享），读写一律走 type(self)，
        # 避免实例属性遮蔽导致「接管阈值」形同虚设。
        cls = type(self)
        with cls._gate_lock:
            if (cls._gate_owner is not None
                    and time.monotonic() - cls._gate_ts < cls.GATE_STALE):
                return {"ok": False, "reason": "busy"}
            cls._gate_seq += 1
            token = cls._gate_seq
            cls._gate_owner = token
            cls._gate_ts = time.monotonic()
        box = {}

        def runner():
            try:
                box.update(self._run(float(duration_hint), bool(playing)))
            except Exception:
                log("QQ 进度探针异常:\n" + traceback.format_exc())
                box.update({"ok": False, "reason": "exception"})
            finally:
                with cls._gate_lock:
                    if cls._gate_owner == token:
                        cls._gate_owner = None

        th = threading.Thread(target=runner, daemon=True, name="qq-probe")
        th.start()
        th.join(max(0.5, float(timeout)))
        if th.is_alive():
            return {"ok": False, "reason": "timeout"}
        return box or {"ok": False, "reason": "no-result"}

    # ---------- 探针线程 ----------
    def _run(self, duration_hint: float = 0.0, playing: bool = True) -> dict:
        ole = None
        uia = root = cond = arr = None
        elems = []
        fallback = []
        try:
            ole = ctypes.OleDLL("ole32")
            self._oleaut = ctypes.OleDLL("oleaut32")
            self._oleaut.SysFreeString.argtypes = [ctypes.c_void_p]
            self._oleaut.SysFreeString.restype = None
            if (ole.CoInitializeEx(None, 0x2) & 0xFFFFFFFF) not in (0, 1):
                return {"ok": False, "reason": "com-init"}
            hwnd, title = self._main_window()
            if not hwnd:
                return {"ok": False, "reason": "no-window"}
            uia = ctypes.c_void_p()
            if ole.CoCreateInstance(
                    ctypes.byref(_UIA_CLSID_CUIAUTOMATION8), None, 1,
                    ctypes.byref(_UIA_IID_IUIAUTOMATION),
                    ctypes.byref(uia)) != 0:
                return {"ok": False, "reason": "uia-create"}
            root = ctypes.c_void_p()
            if _uia_call(uia, 6, ctypes.c_long, ctypes.c_void_p,
                         ctypes.POINTER(ctypes.c_void_p))(
                    uia, ctypes.c_void_p(hwnd), ctypes.byref(root)) != 0:
                return {"ok": False, "reason": "element"}
            # 自检：拿到的根元素必须就是那个窗口，否则说明接口布局不对，宁可放弃
            got = (self._prop(root, _UIA_PROP_NAME) or "").strip()
            if got != (title or "").strip():
                return {"ok": False, "reason": "bad-root"}
            cond = ctypes.c_void_p()
            _uia_call(uia, 21, ctypes.c_long,
                      ctypes.POINTER(ctypes.c_void_p))(uia, ctypes.byref(cond))
            arr = ctypes.c_void_p()
            if _uia_call(root, 6, ctypes.c_long, ctypes.c_int, ctypes.c_void_p,
                         ctypes.POINTER(ctypes.c_void_p))(
                    root, _UIA_TREE_DESCENDANTS, cond,
                    ctypes.byref(arr)) != 0:
                return {"ok": False, "reason": "findall"}
            count = ctypes.c_int()
            _uia_call(arr, 3, ctypes.c_long,
                      ctypes.POINTER(ctypes.c_int))(arr, ctypes.byref(count))
            for i in range(count.value):
                elem = ctypes.c_void_p()
                if _uia_call(arr, 4, ctypes.c_long, ctypes.c_int,
                             ctypes.POINTER(ctypes.c_void_p))(
                        arr, i, ctypes.byref(elem)) != 0:
                    continue
                value = None
                bounds = None
                try:
                    if self._prop(elem, _UIA_PROP_CONTROLTYPE) == _UIA_TEXT_CONTROLTYPE:
                        value = _parse_mmss(self._prop(elem, _UIA_PROP_NAME) or "")
                    else:
                        bounds = self._bounds(elem)
                except Exception:
                    value = None
                if value is None:
                    if bounds:
                        fallback.append(bounds)
                    _uia_release(elem)
                else:
                    elems.append([elem, value])
            # 同一时间文本可能在页面里出现两次（详情页 + 底栏）：按值去重，
            # 否则「两个值同时在动」会让下面的唯一性判定永远失败。
            uniq, seen = [], set()
            for elem, value in elems:
                if value in seen:
                    _uia_release(elem)
                    continue
                seen.add(value)
                uniq.append([elem, value])
            elems = uniq
            if len(uniq) < 2:
                # 刷歌页没有 mm:ss 文本，也没有 RangeValue，只剩底部进度条。
                # 这里不返回失败：先记下 UIA 给出的矩形，由像素回退接手。
                if not fallback:
                    return {"ok": False, "reason": "few-times"}
                return self._run_bar_fallback(hwnd, fallback, duration_hint,
                                              playing)
            time.sleep(1.15)
            ticks = []
            for elem, first in uniq:
                second = _parse_mmss(self._prop(elem, _UIA_PROP_NAME) or "")
                if second is None:
                    return {"ok": False, "reason": "stale-element"}
                ticks.append((first, second))
            picked = _qq_progress_from_ticks(ticks, duration_hint)
            if not picked:
                return {"ok": False, "reason": "ambiguous"}
            cur, dur = picked
            idx = next((i for i, (a, b) in enumerate(ticks) if b > a), -1)
            if not playing or idx < 0:
                # 暂停中：文本是 floor 后的整秒，取中点把最大误差压到 ±0.5s
                return {"ok": True, "pos": float(cur) + 0.5,
                        "duration": float(dur),
                        "at": time.monotonic()}
            # 文本是 1 秒粒度：盯住它翻转的那一刻，把真实位置锚在「新值 + 已过去时间」
            elem = uniq[idx][0]
            pos, anchor = _qq_refine_flip(
                cur, lambda: _parse_mmss(self._prop(elem, _UIA_PROP_NAME) or ""),
                time.monotonic() + 1.4)
            if pos > cur:
                pos += max(0.0, time.monotonic() - anchor)
            return {"ok": True, "pos": float(pos), "duration": float(dur),
                    "at": time.monotonic()}
        finally:
            for elem, _v in elems:
                _uia_release(elem)
            for ptr in (arr, cond, root, uia):
                if ptr:
                    _uia_release(ptr)
            if ole is not None:
                try:
                    ole.CoUninitialize()
                except Exception:
                    pass

    def _prop(self, elem, prop_id):
        """IUIAutomationElement::GetCurrentPropertyValue（BSTR / int 两种）。"""
        var = _UIAVariant()
        if _uia_call(elem, 10, ctypes.c_long, ctypes.c_int,
                     ctypes.POINTER(_UIAVariant))(elem, prop_id,
                                                  ctypes.byref(var)) != 0:
            return None
        if var.vt == _VT_BSTR:
            ptr = ctypes.cast(ctypes.byref(var, 8),
                              ctypes.POINTER(ctypes.c_void_p))[0]
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr)
            finally:
                oleaut = self._oleaut
                if oleaut is not None:
                    try:
                        oleaut.SysFreeString(ctypes.c_void_p(ptr))
                    except Exception:
                        pass
        if var.vt == _VT_I4:
            return ctypes.cast(ctypes.byref(var, 8),
                               ctypes.POINTER(ctypes.c_int))[0]
        if var.vt == _VT_ARRAY_R8:
            try:
                sa = ctypes.cast(ctypes.byref(var, 8),
                                 ctypes.POINTER(ctypes.c_void_p))[0]
                if not sa:
                    return None
                lo, hi = ctypes.c_long(), ctypes.c_long()
                oleaut = self._oleaut
                oleaut.SafeArrayGetLBound(ctypes.c_void_p(sa), 1,
                                          ctypes.byref(lo))
                oleaut.SafeArrayGetUBound(ctypes.c_void_p(sa), 1,
                                          ctypes.byref(hi))
                vals = []
                for j in range(lo.value, hi.value + 1):
                    d = ctypes.c_double()
                    idx = ctypes.c_long(j)
                    oleaut.SafeArrayGetElement(
                        ctypes.c_void_p(sa), ctypes.byref(idx),
                        ctypes.byref(d))
                    vals.append(float(d.value))
                return vals
            finally:
                try:
                    self._oleaut.VariantClear(ctypes.byref(var))
                except Exception:
                    pass
        return None

    def _bounds(self, elem):
        """UIA BoundingRectangle（物理像素），返回 [x, y, w, h] 或 None。"""
        vals = self._prop(elem, _UIA_PROP_BOUNDING)
        if not vals or len(vals) != 4:
            return None
        try:
            x, y, w, h = (float(v) for v in vals)
        except (TypeError, ValueError):
            return None
        if not all(math.isfinite(v) for v in (x, y, w, h)):
            return None
        if w <= 0 or h <= 0:
            return None
        return [x, y, w, h]

    def _run_bar_fallback(self, hwnd, rects, duration_hint, playing):
        """文本缺失时读底部进度条：先筛候选，再抓两帧像素算比例。"""
        if duration_hint <= 0:
            return {"ok": False, "reason": "no-duration"}
        cap = _qq_capture_window(hwnd)
        if not cap:
            return {"ok": False, "reason": "capture"}
        buf, w, h, win_x, win_y = cap
        bars = _qq_bar_candidates(rects, (win_x, win_y, w, h))
        if not bars:
            return {"ok": False, "reason": "no-bar"}
        picked = None
        for bar in bars:
            first = _qq_bar_ratio(buf, w, h, bar, win_x, win_y)
            if first:
                picked = (bar, first)
                break
        if not picked:
            return {"ok": False, "reason": "bar-unreadable"}
        bar, first = picked
        first_at = time.monotonic()
        second = None
        second_at = first_at
        rate = None
        if playing:
            time.sleep(0.65)
            cap2 = _qq_capture_window(hwnd)
            if not cap2:
                return {"ok": False, "reason": "capture"}
            buf2, w2, h2, wx2, wy2 = cap2
            bars2 = _qq_bar_candidates(rects, (wx2, wy2, w2, h2))
            if not bars2:
                return {"ok": False, "reason": "no-bar"}
            # 第二帧优先复用同一候选，避免页面轻微重排时换到别的进度条。
            got = _qq_bar_ratio(buf2, w2, h2, bar, wx2, wy2)
            if not got:
                for bar2 in bars2:
                    got = _qq_bar_ratio(buf2, w2, h2, bar2, wx2, wy2)
                    if got:
                        break
            if not got:
                return {"ok": False, "reason": "bar-unreadable"}
            second = got[0]
            second_at = time.monotonic()
            rate = _qq_rate_from_ratios(first[0], second,
                                        second_at - first_at, duration_hint)
        pos = _qq_bar_position(first[0], second, duration_hint, playing)
        if pos is None:
            return {"ok": False, "reason": "bar-stalled"}
        res = {"ok": True, "pos": float(pos),
               "duration": float(duration_hint), "at": second_at}
        if rate is not None:
            res["rate"] = float(rate)
        return res

    def _main_window(self):
        """返回 (hwnd, 标题)：可见、有标题、面积最大的 QQ 音乐窗口。"""
        user32 = ctypes.windll.user32
        # 64 位下不显式声明参数类型，ctypes 会按 c_int 传 HWND（指针被截断）
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p,
                                                    ctypes.POINTER(ctypes.c_ulong)]
        user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
        user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        user32.IsWindowVisible.restype = ctypes.c_int
        user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                                          ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = [ctypes.c_void_p,
                                         ctypes.POINTER(_RECT)]
        user32.GetWindowRect.restype = ctypes.c_int
        best = [None, "", 0]

        @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        def cb(hwnd, _lparam):
            try:
                pid = ctypes.c_ulong(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                exe = (_pid_image_name(pid.value) or "").lower()
                if exe not in self.WINDOW_EXES:
                    return 1
                if not user32.IsWindowVisible(hwnd):
                    return 1
                # 跨进程读标题必须带超时：目标播放器一旦卡住，GetWindowTextW
                # 会把枚举线程连同 GIL 一起拖死（2026-12-14 15:10 实测）。
                from media.title_source import _window_text
                txt = _window_text(hwnd)
                if not txt.strip():
                    return 1
                rect = _RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
                area = max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top)
                if area > best[2]:
                    best[0], best[1], best[2] = hwnd, txt, area
            except Exception:
                pass
            return 1

        try:
            user32.EnumWindows(cb, None)
        except Exception:
            return None, ""
        return best[0], best[1]

    QUEUE_TITLE = "播放队列"

    def _queue_window(self):
        """返回 QQ 音乐「播放队列」窗口句柄（不要求窗口可见）。"""
        user32 = ctypes.windll.user32
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p,
                                                    ctypes.POINTER(ctypes.c_ulong)]
        user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
        user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                                          ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        found = []

        @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        def cb(hwnd, _lparam):
            try:
                pid = ctypes.c_ulong(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                exe = (_pid_image_name(pid.value) or "").lower()
                if exe not in self.WINDOW_EXES:
                    return 1
                from media.title_source import _window_text
                if self.QUEUE_TITLE in _window_text(hwnd):
                    found.append(int(hwnd))
                    return 0
            except Exception:
                pass
            return 1

        try:
            user32.EnumWindows(cb, None)
        except Exception:
            return None
        return found[0] if found else None

    def read_queue(self, timeout: float = 6.0) -> dict:
        """读取「播放队列」的可见行；在独立 STA 线程里跑，超时就放弃。"""
        cls = type(self)
        with cls._gate_lock:
            if (cls._gate_owner is not None
                    and time.monotonic() - cls._gate_ts < cls.GATE_STALE):
                return {"ok": False, "reason": "busy", "rows": []}
            cls._gate_seq += 1
            token = cls._gate_seq
            cls._gate_owner = token
            cls._gate_ts = time.monotonic()
        box = {}

        def runner():
            try:
                box.update(self._queue_run())
            except Exception:
                log("QQ 队列读取异常:\n" + traceback.format_exc())
                box.update({"ok": False, "reason": "exception", "rows": []})
            finally:
                with cls._gate_lock:
                    if cls._gate_owner == token:
                        cls._gate_owner = None

        th = threading.Thread(target=runner, daemon=True, name="qq-queue")
        th.start()
        th.join(max(1.0, float(timeout)))
        if th.is_alive():
            return {"ok": False, "reason": "timeout", "rows": []}
        return box or {"ok": False, "reason": "no-result", "rows": []}

    def _queue_run(self) -> dict:
        ole = self._oleaut = ctypes.OleDLL("ole32")
        uia = root = cond = arr = None
        elements = []
        try:
            ole = ctypes.OleDLL("ole32")
            self._oleaut = ctypes.OleDLL("oleaut32")
            self._oleaut.SysFreeString.argtypes = [ctypes.c_void_p]
            self._oleaut.SysFreeString.restype = None
            if (ole.CoInitializeEx(None, 0x2) & 0xFFFFFFFF) not in (0, 1):
                return {"ok": False, "reason": "com-init", "rows": []}
            hwnd = self._queue_window()
            if not hwnd:
                return {"ok": False, "reason": "no-queue", "rows": []}
            uia = ctypes.c_void_p()
            if ole.CoCreateInstance(
                    ctypes.byref(_UIA_CLSID_CUIAUTOMATION8), None, 1,
                    ctypes.byref(_UIA_IID_IUIAUTOMATION),
                    ctypes.byref(uia)) != 0:
                return {"ok": False, "reason": "uia-create", "rows": []}
            root = ctypes.c_void_p()
            if _uia_call(uia, 6, ctypes.c_long, ctypes.c_void_p,
                         ctypes.POINTER(ctypes.c_void_p))(
                    uia, ctypes.c_void_p(hwnd), ctypes.byref(root)) != 0:
                return {"ok": False, "reason": "element", "rows": []}
            cond = ctypes.c_void_p()
            _uia_call(uia, 21, ctypes.c_long,
                      ctypes.POINTER(ctypes.c_void_p))(uia, ctypes.byref(cond))
            arr = ctypes.c_void_p()
            if _uia_call(root, 6, ctypes.c_long, ctypes.c_int, ctypes.c_void_p,
                         ctypes.POINTER(ctypes.c_void_p))(
                    root, _UIA_TREE_DESCENDANTS, cond,
                    ctypes.byref(arr)) != 0:
                return {"ok": False, "reason": "findall", "rows": []}
            count = ctypes.c_int()
            _uia_call(arr, 3, ctypes.c_long,
                      ctypes.POINTER(ctypes.c_int))(arr, ctypes.byref(count))
            for i in range(min(count.value, 4000)):
                elem = ctypes.c_void_p()
                if _uia_call(arr, 4, ctypes.c_long, ctypes.c_int,
                             ctypes.POINTER(ctypes.c_void_p))(
                        arr, i, ctypes.byref(elem)) != 0:
                    continue
                try:
                    name = self._prop(elem, _UIA_PROP_NAME) or ""
                    ctype = self._prop(elem, _UIA_PROP_CONTROLTYPE) or 0
                    elements.append((str(name), int(ctype), self._bounds(elem)))
                finally:
                    _uia_release(elem)
            rows = _queue_rows_from_elements(elements)
            return {"ok": bool(rows), "rows": rows, "hwnd": int(hwnd),
                    "reason": "" if rows else "empty"}
        finally:
            if arr:
                _uia_release(arr)
            if cond:
                _uia_release(cond)
            if root:
                _uia_release(root)
            if uia:
                _uia_release(uia)
            try:
                ole.CoUninitialize()
            except Exception:
                pass

    def play_queue_item(self, title: str, artist: str = "") -> dict:
        """点「播放队列」里某一行的播放按钮，让 QQ 音乐切到这首歌。"""
        info = self.read_queue(8.0)
        rows = info.get("rows") or []
        hwnd = info.get("hwnd")
        target = (title or "").strip()
        if not target or not rows or not hwnd:
            return {"ok": False, "reason": info.get("reason") or "no-queue"}
        match = next((row for row in rows if row["title"] == target), None)
        if match is None:
            match = next((row for row in rows
                          if target in row["title"] or row["title"] in target),
                         None)
        if match is None:
            return {"ok": False, "reason": "not-visible"}
        self._focus_window(hwnd)
        user32 = ctypes.windll.user32
        user32.SetCursorPos(100, int(match["y"]))
        time.sleep(0.4)
        hovered = self.read_queue(6.0)
        point = match.get("queue_play")
        for row in hovered.get("rows") or []:
            if row["title"] == match["title"] and row.get("queue_play"):
                point = row["queue_play"]
                break
        if not point:
            point = [100, int(match["y"])]
        self._click_point(point)
        return {"ok": True, "title": match["title"],
                "artist": match["artist"]}

    def _focus_window(self, hwnd):
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p,
                                                    ctypes.POINTER(ctypes.c_ulong)]
        user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
        user32.AttachThreadInput.argtypes = [ctypes.c_ulong, ctypes.c_ulong,
                                             ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        kernel32.GetCurrentThreadId.restype = ctypes.c_ulong
        user32.ShowWindow(ctypes.c_void_p(int(hwnd)), 9)
        fg = user32.GetForegroundWindow() or 0
        t_fg = user32.GetWindowThreadProcessId(ctypes.c_void_p(fg), None)
        t_me = kernel32.GetCurrentThreadId()
        if t_fg:
            user32.AttachThreadInput(t_me, t_fg, 1)
        user32.BringWindowToTop(ctypes.c_void_p(int(hwnd)))
        user32.SetForegroundWindow(ctypes.c_void_p(int(hwnd)))
        if t_fg:
            user32.AttachThreadInput(t_me, t_fg, 0)
        time.sleep(0.35)

    def _click_point(self, point):
        user32 = ctypes.windll.user32
        user32.SetCursorPos(int(point[0]), int(point[1]))
        time.sleep(0.12)
        user32.mouse_event(0x0002, 0, 0, 0, 0)
        user32.mouse_event(0x0004, 0, 0, 0, 0)

_MUSIC_AUMID_KEYS = ("qq", "cloudmusic", "netease", "spotify", "wmplayer",
                     "zune", "foobar", "kugou", "kuwo", "migu", "music")


def _is_music_aumid(aumid: str) -> bool:
    """AUMID 看起来像音乐播放器吗（用于评分排序 / 僵死桥接的白名单）。"""
    s = (aumid or "").lower()
    return any(k in s for k in _MUSIC_AUMID_KEYS)


def _is_ignored_media(title: str, artist: str, source: str) -> bool:
    """浏览器视频网页（抖音/B 站/YouTube 等）不是歌曲，不进入歌词界面。

    浏览器会把每个 HTML5 <video> 都挂成 SMTC 会话：标题是网页标题、
    artist 为空。听歌统计层早已用同一规则拦截，界面层此前漏掉了，
    于是「抖音精选电脑版 - 抖音旗下优质视频平台」会直接顶到舞台标题上。
    """
    return is_video_site_media({"title": title, "artist": artist,
                                "source": source})


def _smtc_zombie_bridge(status: str, audio_alive: bool, tracked: bool,
                        is_music: bool, streak: int) -> bool:
    """判断这次轮询该不该把「SMTC 说没在放」改判成「其实在放」。

    只在三个条件同时成立时才改判，宁可漏判也不误判（误判会让用户真暂停时
    歌词继续走）：
      · SMTC 此刻不是 PLAYING（僵死表现为 PAUSED/STOPPED 且位置停更）；
      · WASAPI 看到该进程仍在向默认输出设备送音频（连续 streak 次，防抖）；
      · 这个会话我们已经跟过（tracked）或它本来就是音乐播放器（is_music）。

    streak 由调用方累计，>=2 表示连续两次（约 1 秒）都探测到在出声。
    """
    if status == "PLAYING" or not audio_alive or streak < 2:
        return False
    return bool(tracked or is_music)


def _effective_tick_status(raw_status: str, bridged: bool) -> str:
    """返回本轮真正要发给 UI 的播放状态。

    SMTC 僵死时，WASAPI 已经证明进程仍在出声，本轮必须继续按 PLAYING 走字。
    旧实现虽然把局部变量改成了 PLAYING，但后面又重新读取了一次原始 SMTC
    状态，把桥接结果覆盖回 PAUSED/STOPPED——兜底等于没生效。这里把
    「桥接态优先」固定成一条可测试的规则。
    """
    if bridged and raw_status != "PLAYING":
        return "PLAYING"
    return raw_status


def _stuck_playing_bridge(raw_status: str, frozen_for: float, silent: bool,
                           streak: int) -> bool:
    """反向桥接：SMTC 报 PLAYING、但实际已经停了 —— 判定为真暂停。

    正向桥接（_smtc_zombie_bridge）解决「还在放、SMTC 却报暂停」；
    这里解决镜像情况：「已经暂停、SMTC 却还在报在放」。

    实测症状（2026-11-28）：用户按下暂停后，QQ 音乐仍持续上报
    `status=PLAYING raw_pos=216.2`（位置纹丝不动），上游把它当成
    「SMTC 僵死」继续外推，歌词一路往后跑。浏览器幽灵会话
    （Edge 报 PLAYING 而 pos 恒为 0）同源，而且它每 20~30s 会刷新一次
    时间线，于是「时间线陈旧度」这类判据对它时灵时不灵。

    三个条件同时成立才改判（宁可漏判也不误判）：
      · SMTC 此刻仍在报 PLAYING；
      · 上报的位置已经**连续 frozen_for 秒**纹丝不动（真在放时位置必然在涨）；
      · 音频侧确认此刻没有声音（唯一与播放器声明无关的证据）。

    frozen_for 用时间而不是「连续次数」：有些播放器每秒才推一次位置，
    用次数会把「两拍之间位置没变」误判成冻结。
    streak 只做防抖（>=2 表示这一判定连续成立了两拍）。
    """
    if raw_status != "PLAYING":
        return False
    if frozen_for < STUCK_PLAYING_SECONDS:
        return False
    if not silent:
        return False
    return streak >= 2


def _aumid_process(aumid: str) -> str:
    """从 AUMID 里扒出可执行文件名（小写、无 .exe），用于和 WASAPI 会话比对。

    两种形态：
      · 桌面应用：'QQMusic.exe' / 'C:\\...\\QQMusic.exe'
      · 打包应用：'SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify'
        —— '!' 后面那截才是进程名，前面是包族名 + 包哈希，拿去比对永远对不上
    """
    if not aumid:
        return ""
    s = aumid
    if "!" in s:
        s = s.rsplit("!", 1)[-1]
    else:
        s = s.replace("\\", "/").rsplit("/", 1)[-1]
    s = s.strip().lower()
    if s.endswith(".exe"):
        s = s[:-4]
    return s


def _pid_image_name(pid: int) -> str:
    """PID → 可执行文件名（如 'QQMusic.exe'）；失败返回空串。"""
    if not pid:
        return ""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h = kernel32.OpenProcess(0x1000, False, int(pid))     # QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_ulong(1024)
            if not kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return ""
            return os.path.basename(buf.value)
        finally:
            kernel32.CloseHandle(h)
    except Exception:
        return ""


# 会话切换防抖 / 陈旧判定（修复抖音网页版 SMTC 会话每秒闪烁导致跳到陈旧 QQ 音乐会话）
SESSION_HYSTERESIS = 8.0     # 秒：当前会话刚消失时，多久内拒绝切换到「非播放」候选
STALE_SESSION_AGE = 90.0     # 秒：未播放且时间线超过此陈旧度的会话视为「无有效播放」
# 「这一拍查不到会话」要连续多少拍才真的判为空。实测 2026-12-14 12:20：Electron
# 播放器换歌/起播瞬间，SMTC 会间歇性返回空会话列表；旧逻辑一拍空就清掉
# `_session_id` 并 emit(None)，下一拍再接回来 → 日志里出现连续
# 「SMTC 会话切换: '<none>' -> 'electron.exe' 复位歌词与基准」，歌词被反复重取、
# 时间轴反复重锚，看起来就是「播放和歌词对不上」。
EMPTY_RESET_POLLS = 6        # 连续 6 拍（无会话分支每拍 1s）才清空
_MULTI_SESSION_LOG_T = [0.0]  # 「同一 AUMID 多个会话」日志节流（10 分钟）
# 双方都在出声时的「换台冷却」（秒）。实测 2026-12-13：网易云（降级源 elog）与
# 另一个 Electron 播放器的 SMTC 会话同时 PLAYING，仲裁每拍都判「对方更新」，
# 4 秒内切了 3 次会话、歌词被复位 3 次并触发重复重取。两个源都活着时不存在
# 「必须立刻切过去」的理由，给它一个最小停留时间就能止住横跳；某一方真的停了
# （playing=False）或当前显示已空，则不受此限，避免拖慢真正的接力。
SESSION_SWITCH_MIN_DWELL = 3.0
# SMTC 短暂失联（实测 2026-12-13 23:31 RPC 报 E_FAIL，一两个轮询读不到媒体属性）
# 时，窗口标题源如果直接接管，会拿「另一个播放器窗口上残留的歌」顶掉正在听的那首：
# 当时醉里音乐在放，标题源却报 qqmusic 的《你的温度》，界面错了 18 秒直到 SMTC 恢复。
# 所以 SMTC 刚失联的这段时间里，标题源只有「报的就是当前这首歌」才允许接管；
# 报的是别的 App/别的歌，就保持当前画面不动，等 SMTC 恢复或宽限期过了再兜底。
TITLE_SWITCH_GRACE = 15.0
# 标题源被拦下后最多「保持上一拍画面」多久（秒）。实测 SMTC 短暂失败 18s 内
# 自己恢复，保持是有价值的；但真断供/用户暂停时不能永远挂着上一首歌词。
TITLE_HOLD_MAX = 25.0
# 反向桥接阈值（秒）：SMTC 仍报 PLAYING、但上报位置连续这么久纹丝不动
# ⇒ 判定为真暂停。正常播放时位置每 0.1~1s 就会推进，不会触发。
STUCK_PLAYING_SECONDS = 2.5

# 换歌抖动抑制（秒）。实测 2026-12-15 00:07 醉里音乐（electron）在 SMTC 里每 2 秒
# 换一首歌、位置永远 0~3s（稻香→夜曲→发如雪→东风破→菊花台→七里香…），真机日志
# 里就是「换歌风暴：0.5s 内再次换歌」刷屏。这种抖动如果原样落到界面，就是每秒
# 换一次标题、歌词反复重锚（用户眼里＝「播放和歌词对不上」）。
# 规则：上一首落地不足 CHURN_HOLD 秒又来新歌 ⇒ 视为抖动，等新歌自己也稳够
# CHURN_HOLD 秒再切；正常听歌时上一首都放了几十秒，立刻切换不受影响。
CHURN_HOLD = 2.5

# 歌词偏移上限（秒）。原来只有 ±5s：碰上播放器 SMTC 位置整体偏一截（如 QQ 音乐
# 拖过进度条后系统进度不跟着走），偏 10s+ 时用户顶到上限也校不回来。
OFFSET_LIMIT = 30.0


def should_adopt_title_fallback(current_source, current_key, info,
                                last_smtc_ts, now,
                                grace: float = TITLE_SWITCH_GRACE):
    """SMTC 失联后，窗口标题源这一拍能不能接管显示。

    返回 ``(能否接管, 原因)``。判定规则（全部有真机日志支撑，见
    ``TITLE_SWITCH_GRACE`` 的注释）：

    * 当前就是标题源在供数 → 继续用（否则标题换歌后界面会停在上一条）；
    * SMTC 从没读到过可用会话 → 这台机器大概率真没有 SMTC，允许兜底；
    * 距上次读到 SMTC 会话已超过 ``grace`` → 允许兜底（真断供了）；
    * 标题源报的曲目与当前显示的是同一首 → 允许（SMTC 只是抖了一下）；
    * 其余情况（SMTC 刚失联 + 报的是别的歌/别的 App）→ 拒绝，
      避免把「暂停中但音频会话仍 ACTIVE 的 QQ 音乐」顶到正在听的歌上。
    """
    if (current_source or "").startswith("title:"):
        return True, "already-title"
    if not info:
        return False, "no-info"
    if not last_smtc_ts:
        return True, "no-smtc-ever"
    if now - last_smtc_ts >= grace:
        return True, "grace-over"
    key = (info.get("title") or "", info.get("artist") or "")
    if current_key and key == (current_key[0] or "", current_key[1] or ""):
        return True, "same-track"
    return False, "foreign-track"


class MediaWatcher(QObject):
    mediaChanged = Signal(object)          # dict|None
    ticked = Signal(float, float, str)     # (position秒, duration秒, 状态)

    def __init__(self):
        super().__init__()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._key = None
        self._had_session = False
        self._last_source = ""
        self._session_id = ""          # 当前挂接的会话 AUMID，用于检测幽灵会话切换
        # 「这一拍没会话」的连续次数：SMTC 在换歌/起播瞬间会短暂查不到会话，
        # 立刻清空会话会连带清歌词、清基准，下一拍又接回来——界面就会反复闪、
        # 歌词重新加载、时间轴重新锚定。连空 EMPTY_RESET_POLLS 拍才真清。
        self._empty_streak = 0
        # 上一拍真正挂着的 SMTC 会话对象：同一 AUMID 多实例时靠它保持「跟同一个」
        self._session_obj = None
        # 同一播放器同时存在几条 SMTC 会话（>1 表示用户开了多个实例，声音会叠）。
        # 界面侧读它来提示，不再只写日志。
        self.multi_instance_count = 0
        self._last_switch_ts = 0.0     # 上次真正切换会话的时间戳（供迟滞判定）
        # 换歌抖动抑制用（见 CHURN_HOLD）
        self._pending_key = None       # 正在观察、还没落地的新曲目
        self._pending_since = 0.0
        self._key_ts = 0.0             # 当前曲目落地的时刻（monotonic）
        self._churn_log_t = 0.0
        self._churn_hits = 0           # 短时间连换几首（≥2 判定为「正在连换」）
        self._sess_log_t = 0.0         # 会话健康日志节流
        self._last_smtc_ts = 0.0       # 上次读到可用 SMTC 会话的时刻（time.time）
        self._title_hold_log_t = 0.0   # 「标题源被拦下」日志节流
        self._title_hold_key = None    # 上次记过的那条被拦曲目（同曲不刷屏）
        self._title_hold_since = 0.0   # 开始「保持画面等 SMTC」的时刻（monotonic）
        # 媒体属性读取失败时要沿用的上一拍标题，以及失败日志节流。
        # （缺了这两个初始化，第一条 RPC 失败就会抛 AttributeError。）
        self._props_cache = None       # (sid, title, artist)
        self._props_err_log_t = 0.0
        self._dwell_log_t = 0.0        # 「换台冷却」拦截日志节流
        self._last_status = ""
        self._stall_log_t = 0.0        # 停摆诊断日志节流（2026-11-14）
        # WASAPI 真相源：SMTC 僵死（播放器还在放、状态却报 PAUSED 并停更位置）时兜底
        self._audio = _AudioProbe()
        # SMTC 之外的退路，按精度从高到低排：
        #   ① 网易云 elog：原生播放事件，有真实时长/封面、seek 后立刻校正；
        #   ② 窗口标题 + 墙钟：连 elog 都读不到时的最后一道。
        # 两者都只用 user32/kernel32 与文件 IO，不碰 COM —— 采集线程绝不接触
        # 第二个 COM 公寓（2026-11-13 商店版挂死事故的教训）。
        self._netease_log = NeteaseLogSource()
        self._fallback = TitleProgressSource(self._audio)
        self._netease_rescue_t = 0.0   # 上次「elog 失联自愈重放」的时间戳（限频用）
        self._elog_state = "init"      # 降级源健康状态的上一拍（只在跳变时记日志）
        self._elog_dead_logged = False # 「网易云进程已退出，丢弃旧快照」只记一次
        self._zombie = False           # 当前是否处于「SMTC 僵死、按音频活跃桥接」状态
        self._alive_streak = 0         # 连续探测到「音频仍在输出」的次数（防抖）
        # 反向桥接状态（判「真暂停」）：位置纹丝不动的起点 + 连续成立拍数
        self._stuck_streak = 0
        self._last_raw_pos = None
        self._pos_frozen_since = 0.0
        self._stuck_logged = False
        # SMTC 的 position 是「快照那一刻」的值：由时间轴层换算成此刻位置。
        # 旧实现只补一个固定年龄窗口，长曲目/推送稀疏的播放器会冻死或偏快。
        self._timeline = TimelineTracker()
        # 本应用自己发起的 seek：先在采集线程记下来，下一拍再喂给时间轴层。
        # 不直接改 _timeline 是为了避免与本线程的 observe 竞争（跨线程写锚点）。
        self._seek_lock = threading.Lock()
        self._pending_seek = None
        # 「SMTC 会话没在播、降级源在播」要持续这么久才改判：切换歌曲/缓冲时
        # 音频会有短暂静音（实测 QQ 音乐换曲瞬间 WASAPI 直接报没出声、状态还是
        # CHANGING），不设保持期会在两首之间来回抖、并刷出一串重复日志。
        self._override_since = 0.0
        # 改判之后要「粘住」哪个 AUMID：只在它真的重新出声时才放手。
        # 不粘的话，每轮都要重新等保持期，期间 SMTC 会抢回显示 —— 实测表现为
        # 两首歌之间反复横跳，30 秒里触发了 4 次歌词重取。
        self._smtc_dead_sid = ""
        # 当前显示的降级源是否真的在播（_emit_external 每拍刷新）。用它挡住
        # 「暂停中的 SMTC 会话」抢回显示，见主循环里的会话切换判定。
        self._ext_playing = False
        # 谁最近「起播 / 换歌」：两个平台同时放时用它决定显示谁（用户刚点的那个）
        self._ext_change_ts = 0.0
        self._smtc_change_ts = 0.0
        self._ext_recent_logged = False
        # 「位置纹丝不动」的基准（让位判定用，与歌词时钟的僵死判定互不影响）
        self._hb_pos = None
        self._hb_since = 0.0
        # 上一拍真正采用的位置与时刻：给 _pick_session 算「本机外推到哪了」，
        # 用来压住另一条反复从 0 秒重开的会话（见 _pick_session 连续性一段）
        self._last_pos_val = None
        self._last_pos_mono = 0.0
        # 上一拍的 (sid, 是否在放)：用来识别「恢复播放」这一动作
        self._smtc_prev = None
        # 自动暂停上一个播放器（同播仲裁）：时间与去重键
        self._autopause_ts = 0.0
        self._autopause_key = None
        # 网易云可不可以被外部暂停：untried / sent / ok / dead（一次定性，别反复试）
        self._netease_ctrl = "untried"
        self._netease_ctrl_ts = 0.0
        # 采集线程心跳（monotonic）：轮询循环每转一圈就刷新。
        # 2026-11-13 商店版事故的最终保险：v2.0.4 已经把已知挂死模式全部堵死
        # （COM 全部隔离到 audio-probe 线程 + 所有 WinRT await 带 wait_for 超时），
        # 但万一将来又引入新的挂死模式，看门狗会自动重启采集线程，歌词永不永久失联。
        self._poll_alive_ts = time.monotonic()
        self._wd_timer = None          # 主线程 QTimer（start() 时创建）
        self._revive_count = 0         # 复活次数上限：超过说明环境有系统性问题，别无限重启

    def start(self):
        self._thread.start()
        # 看门狗定时器必须在 Qt 主线程事件循环里跑；start() 正是从那里调用的
        if self._wd_timer is None:
            self._wd_timer = QTimer(self)
            self._wd_timer.setInterval(20000)
            self._wd_timer.timeout.connect(self._watchdog_tick)
            self._wd_timer.start()

    def _watchdog_tick(self):
        """采集线程心跳看门狗：>90s 没有心跳就重启采集线程。

        正常节奏下轮询每 0.5~1.5s 一圈；首次 manager 请求有 20s 上限；
        90s 阈值远高于任何合法间隔，绝不会误伤。
        旧线程若真挂死就放弃它（daemon 线程，进程退出时自然回收），
        换一个新线程重新跑 _run——所有状态字段都在 self 上共享，无需迁移。
        """
        if self._revive_count >= 50:
            return
        idle = time.monotonic() - self._poll_alive_ts
        if idle < 90.0:
            return
        self._revive_count += 1
        log("看门狗：采集线程 %.0f 秒无心跳（第 %d 次复活），重启采集线程"
            % (idle, self._revive_count))
        self._poll_alive_ts = time.monotonic()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def activate(self):
        self._ready.set()

    @staticmethod
    def _poll_interval(status: str) -> float:
        """播放中 120ms、其余 500ms。单独抽出来便于烟测锁住回归。"""
        return _POLL_PLAYING if status == "PLAYING" else _POLL_IDLE

    def note_seek(self, position: float):
        """本应用刚把播放器跳到 position（可跨线程调用）。

        只记一个待处理值，真正的锚点更新放在采集线程下一拍做 —— 时间轴层的
        锚点由采集线程独占写，跨线程直接改会出现「读到一半被改」的锚点。
        """
        try:
            with self._seek_lock:
                self._pending_seek = max(0.0, float(position or 0.0))
        except Exception:
            pass

    def _apply_pending_seek(self, session_id: str, now: float, duration: float):
        """把待处理的 seek 目标交给时间轴层（只在采集线程调用）。"""
        with self._seek_lock:
            target, self._pending_seek = self._pending_seek, None
        if target is not None:
            self._timeline.seeked(session_id, target, now, duration)

    def _run(self):
        try:
            asyncio.run(self._main())
        except Exception:
            log("watcher died:\n" + traceback.format_exc())

    @staticmethod
    def _lut_age(props) -> float:
        """last_updated_time 距现在的秒数；异常返回 -1（视为脏数据）"""
        try:
            lut = props.last_updated_time
            ts = (lut.timestamp() if hasattr(lut, "timestamp")
                  else float(lut) / 10_000_000.0 - 11644473600.0)
            if not ts:
                return -1.0
            return time.time() - ts
        except Exception:
            return -1.0

    @staticmethod
    def _lut_epoch(props):
        """last_updated_time → epoch 秒；异常返回 None（时间轴层会当作不可信）。"""
        try:
            lut = props.last_updated_time
            ts = (lut.timestamp() if hasattr(lut, "timestamp")
                  else float(lut) / 10_000_000.0 - 11644473600.0)
            return float(ts) if ts else None
        except Exception:
            return None

    @staticmethod
    def _pick_session(manager, last_source: str = "", probe=None,
                      preferred=None, expect_pos=None, report=None):
        """选「活跃」会话，而非简单取第一个——规避幽灵会话（崩溃残留/重复启动）。

        优先级：正在播放 > 音乐类 App > 与上次同源（sticky）> 时间线更"新鲜"
        （last_updated_time 更近 = age 更小）。QQ音乐异常退出后 Windows 可能残留
        旧会话且永远不再更新，它的 position/status 都是死值；按新鲜度就能避开它。

        ``preferred`` 是上一拍真正挂着的会话对象（WinRT 包装器可用 ``==``
        比较底层对象）。同一 AUMID 可以有多个会话——实测 2026-12-14 12:23
        开着两个「醉里音乐」实例，SMTC 里两条会话都叫 ``electron.exe``，
        一首《七里香》123s、一首《我怀念的》47s。没有对象粘性时，每拍都按
        「新鲜度」重排，两条会话轮流当选，位置在 123s / 47s 之间来回跳，
        歌词于是每几秒重锚一次（用户看到的就是「播放和歌词对不上」）。
        只要上一拍的会话还在、还在播，就继续用它。
        """
        sessions = list(manager.get_sessions())
        if not sessions:
            return None

        def _playing(s) -> bool:
            try:
                return _status_name(s.get_playback_info().playback_status) == "PLAYING"
            except Exception:
                return False

        def _note_multi(best_sess):
            """同一 AUMID 多条会话时记账+提示（两条都在播＝用户侧会叠音）。

            ⚠️ 必须挂在**两条返回路径**上：2026-12-15 00:16 实测两个「醉里音乐」
            窗口同时在播，但下面的对象粘性分支是 early return，计数与提示全被跳过，
            `multi_instance_count` 一直是 0 —— 界面不提示「多个实例在出声」，
            回退保护也因此失效（那套逻辑看的就是这个计数）。
            ⚠️ 本方法是 staticmethod，拿不到 MediaWatcher 实例：计数与日志由调用方
            通过 `report(count, sid, same, playing)` 回调落账（2026-12-16 发版复核
            发现这里曾写 `self.multi_instance_count` → NameError 被 except 吞掉，
            计数从没生效）。
            """
            try:
                best_sid = (best_sess.source_app_user_model_id or "").lower()
                same = [t for t in sessions
                        if (t.source_app_user_model_id or "").lower() == best_sid]
                playing_same = [t for t in same if _playing(t)]
                # 只有「多条会话且不止一条在出声」才提示：一条在播、另一条挂着
                # 暂停的同名实例不会叠音，提示反而制造焦虑。
                cnt = (len(same) if (len(same) > 1 and len(playing_same) > 1) else 0)
                if report is not None:
                    report(cnt, best_sid, len(same), len(playing_same))
            except Exception:
                pass

        # ① 会话对象粘性：上一拍挂的那个会话还在，且没死 → 继续用它。
        #    只在「同一 AUMID 有多条会话」时启用：单会话时按原有打分逻辑，
        #    别的 App 起播该切过去还得切，不能被粘性拖住。
        if preferred is not None:
            try:
                pref_sid = (preferred.source_app_user_model_id or "").lower()
            except Exception:
                pref_sid = ""
            dup = [t for t in sessions
                   if (t.source_app_user_model_id or "").lower() == pref_sid]
            if pref_sid and len(dup) > 1:
                for s in dup:
                    try:
                        if s != preferred:
                            continue
                    except Exception:
                        break
                    try:
                        age = MediaWatcher._lut_age(s.get_timeline_properties())
                    except Exception:
                        age = -1.0
                    if _playing(s) or age <= STALE_SESSION_AGE:
                        if not _playing(s) and any(
                                t != s and _playing(t) for t in dup):
                            break
                        _note_multi(s)
                        return s
                    break

        def score(s):
            try:
                st = _status_name(s.get_playback_info().playback_status)
                src = (s.source_app_user_model_id or "").lower()
                age = MediaWatcher._lut_age(s.get_timeline_properties())
                # 这两条判据要摸 COM/进程，只能在这里测好再交给纯函数。
                # 原逻辑：不在播 → 问音频是否真在响；自称在播 → 查是不是幽灵。
                audible = False
                stuck = False
                if probe is not None:
                    try:
                        if st != "PLAYING":
                            audible = bool(probe.is_active(
                                s.source_app_user_model_id or ""))
                        else:
                            tl2 = s.get_timeline_properties()
                            stuck = (
                                MediaWatcher._lut_age(tl2) >= STUCK_PLAYING_SECONDS
                                and _to_seconds(tl2.position) <= 0.01
                                and probe.is_process_silent(
                                    s.source_app_user_model_id or ""))
                    except Exception:
                        audible, stuck = False, False
                prio, ignored = source_rank(src)
                return score_session(st, audible, age, _is_music_aumid(src),
                                     bool(last_source) and src == last_source,
                                     stuck, priority=prio, ignored=ignored)
            except Exception:
                return (True, False, 0, False, False, -1e9)

        sessions.sort(key=score, reverse=True)
        best = sessions[0]
        # 位置连续性：2026-12-14 22:51 实测「醉里音乐」两个窗口，一个在稳定
        # 放《晴天》（3.6→5.3→7.2…），另一个每秒换一首歌且位置永远是 0~3s
        # （搁浅 3.6 → 简单爱 1.0 → 富士山下 0.0 → 晴天 0.4 …）。后者的时间线
        # 永远最新鲜，按「新鲜度」打分每拍都赢，于是界面一秒换一首歌、位置
        # 反复回 0，用户看到的就是「播放和歌词对不上」+ 歌词乱跳。
        # 打分只看得到「新鲜度」，看不到「这首歌刚才已经放到哪了」——所以
        # 这里补一条：正在跟的那条如果位置还在往前走（与本机外推差 ≤6s），
        # 就别被其它会话顶掉。真要换歌时对方位置同样接近，或干脆找不到
        # 连续的候选，这条规则自动失效，不会挡住正常切换。
        if expect_pos is not None and expect_pos > 2.0:
            cand = []
            for s in sessions:
                try:
                    p = _to_seconds(s.get_timeline_properties().position)
                except Exception:
                    continue
                d = abs(p - expect_pos)
                if d <= 6.0 and _playing(s):
                    cand.append((d, s))
            if cand:
                # 距外推最近的那条才算「还在放刚才那首」；同分时保留打分结果
                cand.sort(key=lambda x: x[0])
                best = cand[0][1]
        # 全是陈旧会话（例如播放器已经关闭、SMTC 只留下幽灵记录）时，
        # 返回 None 让界面进入「已就绪」，而不是挂着一个永不前进的 0.0s。
        # 但**当前挂着的那个会话**例外：换歌/起播瞬间它的 last_updated_time
        # 可能还是上一首的旧值（>90s），据此刻判空就会把在播的会话清掉，
        # 下一拍再接回来——歌词与基准因此反复复位。交给主循环的迟滞分支处理。
        try:
            if MediaWatcher._lut_age(best.get_timeline_properties()) > STALE_SESSION_AGE:
                best_sid = (best.source_app_user_model_id or "").lower()
                if not (last_source and best_sid == last_source.lower()):
                    return None
        except Exception:
            pass
        # 同一 AUMID 多个会话（同一播放器开了两个实例/两个窗口）时说明一次。
        # 我们只能固定跟随其中一个；两个实例同时出声是用户侧的双轨叠音，
        # 不是本应用在发声（桌面歌词本身不出声）。
        _note_multi(best)
        return best

    def _record_multi_instance(self, count: int, sid: str = "",
                               same: int = 0, playing: int = 0):
        """同一 AUMID 多条 SMTC 会话的计数与提示（`_pick_session` 的 report 回调）。

        `multi_instance_count` 有两个消费方：正在播放页的「多个实例在出声」提示，
        以及位置回退保护（多实例同时出声时的回退是另一条会话在放别的歌，不能
        当成真 seek 对齐基准）。计数只在「多条会话且不止一条在出声」时非 0。
        """
        self.multi_instance_count = int(count or 0)
        if not self.multi_instance_count:
            return
        try:
            now_ts = time.time()
            if now_ts - _MULTI_SESSION_LOG_T[0] > 600.0:
                _MULTI_SESSION_LOG_T[0] = now_ts
                log("检测到同一播放器有 %d 个 SMTC 会话（%s），其中 %d 个在播；"
                    "已固定跟随一个，同时开多个实例会出现两条音轨叠放"
                    % (same, sid or "-", playing))
        except Exception:
            pass

    def _external_probe(self, smtc_alive: bool = False):
        """把两个降级源各轮询一次，返回 (网易云 info, 标题源 info)。

        「谁在播」的判断要基于当下数据，不能拿上一拍甚至更早的 engaged 当依据。
        轮询很便宜：无新字节时 elog 只是一次 stat，标题源受 SCAN_INTERVAL 限流。

        ⚠️ 标题源要 EnumWindows + 跨进程读标题：2026-12-14 15:10 实测它在
        EnumWindows 里被卡住 48 秒（播放器正狂换窗口），拿的是 user32 全局锁，
        连绘制都被拖住 43 秒。SMTC 只要还活着（哪怕当前是 PAUSED），标题源就
        没有用途 —— 此时直接跳过；只有 SMTC 彻底消失（播放器不支持/进程挂了）
        才真扫窗口。调用方的 smtc_alive 还要覆盖「会话刚断几秒」的窗口。
        """
        out = []
        for source in (self._netease_log, self._fallback):
            if (source is self._fallback and smtc_alive
                    and not self._fallback.engaged):
                out.append(None)
                continue
            try:
                out.append(source.poll())
            except Exception:
                # 以前这里静默吞异常：源一旦每条都抛，界面就永远停在上一首，
                # 日志里一个字都没有。限频记下来，至少能看出来是「源坏了」。
                name = type(source).__name__
                now_ts = time.time()
                if now_ts - getattr(self, "_ext_err_t", 0.0) > 60.0:
                    self._ext_err_t = now_ts
                    log("降级源 %s 轮询异常:\n%s"
                        % (name, traceback.format_exc()))
                out.append(None)
        self._note_elog_health()
        info_netease, info_title = out[0], out[1]
        # 客户端已退出时 elog 的旧快照不可信，见 _netease_snapshot_ok。
        if info_netease and not self._netease_snapshot_ok():
            info_netease = None
        return info_netease, info_title

    def _note_elog_health(self):
        """把 elog 源的不可用/过期/恢复告诉上层（只在状态跳变时记一条）。

        源自己已经按节流写诊断日志；这里补的是**产品语义**：界面接下来靠谁
        供数。重建失败后 `poll()` 不再返回旧快照，这一拍会落到窗口标题兜底或
        「已就绪」，日志必须能解释「为什么突然没有歌词了」。
        """
        try:
            h = self._netease_log.health
        except Exception:
            return
        state = h.get("state") or ""
        prev = self._elog_state
        if state == prev:
            return
        self._elog_state = state
        if state == "unavailable":
            log("降级源「网易云播放事件日志」不可用：连续读失败 %d 次、重建失败 "
                "%d 次，%.0fs 后再试（%s）；此后不再供旧快照，交给窗口标题兜底"
                % (h.get("fail_streak", 0), h.get("rebuild_fail", 0),
                   h.get("rebuild_gap", 0.0), h.get("last_error") or "-"))
        elif state == "stale":
            log("降级源「网易云播放事件日志」读不到新数据，旧快照已过期并停止供数"
                "（%s）" % (h.get("last_error") or "-"))
        elif state == "ok" and prev in ("unavailable", "stale", "error") \
                and h.get("serving"):
            # 读通 ≠ 有会话 ≠ 在供数：用源给的 serving 字段判定，避免
            # 「文件能读但没认出曲目」被记成恢复供数。
            log("降级源「网易云播放事件日志」恢复供数：%r - %r"
                % (h.get("song") or "", h.get("pid") or "-"))
        elif state in ("idle", "ok") and prev in ("unavailable", "stale", "error"):
            log("降级源「网易云播放事件日志」读取已恢复（read=%s），但当前没有"
                "可识别曲目（session=none，不算恢复供数）"
                % (h.get("read_state") or "?"))

    def _session_audible(self, session, stalled: float = 0.0) -> bool:
        """该 SMTC 会话是否「真的在放」：状态 PLAYING，或该进程仍在出声。

        后者覆盖僵死场景（SMTC 报 PAUSED 而音频还在输出）。只看状态会把这种
        真在放的会话误判成停着，转而信另一个源，结果切错播放器。

        但 WASAPI 的「会话状态 ACTIVE」不能当出声证据（2026-12-02 实测）：暂停
        中的播放器仍然开着音频流，会话一直是 ACTIVE；另一个平台还在放时设备电平
        也不为 0，`is_process_silent` 同样失灵。所以位置静止 ``stalled`` 超过阈值
        时直接判「没在放」—— 暂停的播放器位置必然不动，真在放的一定在推进。
        """
        if stalled >= 1.5:
            return False
        try:
            if _status_name(session.get_playback_info().playback_status) == "PLAYING":
                return True
        except Exception:
            pass
        try:
            return self._audio.is_active(session.source_app_user_model_id or "")
        except Exception:
            return False

    def _pause_process_by_name(self, name: str) -> bool:
        """给指定进程的主窗口发「播放/暂停」系统命令（网易云这类不走 SMTC 的）。

        投递成功 ≠ 真的停下来了（播放器可能压根不处理），调用方下一拍要靠
        状态回读确认；这里只负责把请求送到。
        """
        try:
            import ctypes

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            WM_APPCOMMAND = 0x0319
            APPCOMMAND_MEDIA_PLAY_PAUSE = 14
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            target = name.lower()

            def proc_name(pid):
                h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION,
                                         False, pid)
                if not h:
                    return ""
                try:
                    buf = ctypes.create_unicode_buffer(1024)
                    size = ctypes.c_ulong(1024)
                    if kernel32.QueryFullProcessImageNameW(
                            h, 0, buf, ctypes.byref(size)):
                        return buf.value.replace("/", "\\").rsplit("\\", 1)[-1].lower()
                    return ""
                finally:
                    kernel32.CloseHandle(h)

            hit = []
            alt = []      # 不可见窗口（托盘里/隐藏的迷你窗）作为退路

            @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            def _collect(hwnd, _l):
                pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd),
                                               ctypes.byref(pid))
                if target and target in proc_name(pid.value):
                    tlen = int(user32.GetWindowTextLengthW(
                        ctypes.c_void_p(hwnd)))
                    if user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
                        # 可见窗口里也有 0 标题的辅助窗（阴影/提示/宿主窗），
                        # 投给它们等于空放；按标题长度挑真正的主窗口。
                        hit.append((tlen, int(hwnd or 0)))
                    else:
                        # 隐藏窗口里混着大量消息窗/子窗，优先挑有标题的那个
                        alt.append((tlen, int(hwnd or 0)))
                return True

            user32.EnumWindows(_collect, 0)
            if hit:
                hit.sort(reverse=True)
                target_hwnd = hit[0][1]
            elif alt:
                # 实测 2026-12-13：网易云最小化到托盘后主窗口 IsWindowVisible
                # 为假，原来直接判「没找到窗口」就放弃，于是它一直在旁边出声、
                # 和醉里音乐叠在一起。隐藏窗口照样收得到 WM_APPCOMMAND。
                alt.sort(reverse=True)
                target_hwnd = alt[0][1]
                log("自动暂停：%s 没有可见窗口，改投隐藏主窗口（共 %d 个，标题长 %d）"
                    % (name, len(alt), alt[0][0]))
            else:
                log("自动暂停：没找到 %s 的窗口，跳过" % name)
                return False
            ok = bool(user32.PostMessageW(ctypes.c_void_p(target_hwnd),
                                          WM_APPCOMMAND, 0,
                                          (APPCOMMAND_MEDIA_PLAY_PAUSE << 16)))
            log("自动暂停：向 %s 发送播放/暂停（%s）"
                % (name, "已投递" if ok else "投递失败"))
            return ok
        except Exception:
            log("自动暂停失败（%s）:\n%s" % (name, traceback.format_exc()))
            return False

    async def _pause_smtc_session(self, session) -> bool:
        """暂停一个 SMTC 会话（QQ 音乐等）：这是唯一可靠的暂停通道。"""
        try:
            ok = await asyncio.wait_for(session.try_pause_async(), 4.0)
            log("自动暂停：已请求暂停 SMTC 会话 %r（%s）"
                % (session.source_app_user_model_id or "",
                   "成功" if ok else "未生效"))
            return bool(ok)
        except Exception:
            log("自动暂停失败（SMTC）:\n" + traceback.format_exc())
            return False

    async def _external_poll(self) -> str:
        """SMTC 没有可用会话时的降级供数：网易云 elog → 窗口标题。

        返回 ``"served"`` 表示本轮已由降级源供数，调用方**不得**再发 CLOSED/IDLE；
        ``"held"`` 表示标题源被拦下（SMTC 刚失联、它报的是另一首歌），调用方应保持
        当前画面几拍等 SMTC 恢复；``"none"`` 表示确实没有可用的降级源。
        这里刻意不复用 SMTC 那套僵死/反向桥接判定 —— 那些判据的输入本身就是
        SMTC 会话，降级源既没有 position 快照也没有 last_updated_time，
        它们的播放态已由各自内部（elog 事件 / WASAPI 活跃态）裁决过了。
        """
        now_ts = time.time()
        for source, prefix in ((self._netease_log, "neteaselog:"),
                               (self._fallback, "title:")):
            info = source.poll()
            if info and prefix == "neteaselog:" and not self._netease_snapshot_ok():
                # 网易云已经退出：这条快照不可能再更新，别拿它顶界面。
                info = None
            held = False
            if info and prefix == "title:":
                # 新接入的暂停曲目不许抢画面：窗口标题源只能证明「窗口还挂着」，
                # 证明不了它是用户在听的那一首。暂停的 QQ 音乐窗口照样有标题，
                # 而醉里音乐正在放（实测 2026-12-14 00:10 启动时就把《你的温度》
                # 顶了上去）。已经在用标题源供数时除外 —— 那是同一首的暂停。
                if (info.get("status") != "PLAYING"
                        and not (self._last_source or "").startswith("title:")):
                    held = True
                    # 同一首暂停曲目只记一次：QQ 音乐停着不动时这条路每 2s 走一遍，
                    # 按时间节流会变成「每分钟一条同样的日志，刷两小时」。
                    _hk = (info.get("proc"), info.get("title"), info.get("artist"))
                    if (_hk != self._title_hold_key
                            or now_ts - self._title_hold_log_t > 600.0):
                        self._title_hold_key = _hk
                        self._title_hold_log_t = now_ts
                        log("窗口标题源报「暂停」（%s：%r - %r）→ 不接管，"
                            "等真正在播的那个或 SMTC 恢复"
                            % (info["proc"], info["title"], info["artist"]))
                    info = None
                if info:
                    ok, why = should_adopt_title_fallback(
                        self._last_source, self._key, info,
                        self._last_smtc_ts, now_ts)
                    if not ok:
                        held = True
                        _hk = (info.get("proc"), info.get("title"),
                               info.get("artist"))
                        if (_hk != self._title_hold_key
                                or now_ts - self._title_hold_log_t > 600.0):
                            self._title_hold_key = _hk
                            self._title_hold_log_t = now_ts
                            log("SMTC 刚失联 %.1fs，窗口标题源报的是别的曲目"
                                "（%s：%r - %r）→ 暂不接管，保持当前画面等 SMTC 恢复"
                                % (now_ts - self._last_smtc_ts, info["proc"],
                                   info["title"], info["artist"]))
                        info = None
            if info:
                await self._emit_external(info, prefix)
                self._note_elog_health()
                return "served"
            if held:
                self._note_elog_health()
                return "held"
        self._note_elog_health()
        # 两个降级源都没数：可能是 elog 事件漏了（网易云重启换了 pid、或发的是
        # 本源不认识的播放事件）。音频侧才是「真的在放」的独立证据 —— 网易云在
        # 出声却报不出歌时，把 elog 源从尾部重放一次自愈（限频，避免刷日志）。
        if self._netease_audible() and now_ts - self._netease_rescue_t > 20.0:
            self._netease_rescue_t = now_ts
            log("网易云在出声但事件源没供数 → 从 elog 尾部重放一次（自愈）")
            self._netease_log.rescue()
            info = self._netease_log.poll()
            self._note_elog_health()
            if info:
                await self._emit_external(info, "neteaselog:")
                return "served"
        return "none"

    def _netease_snapshot_ok(self) -> bool:
        """elog 快照还能不能信：网易云这个客户端到底还在不在。

        没有暂停事件时 elog 的 ``playing`` 会永远是 True、位置被无限外推，
        界面就会一直贴一首早就不在放的歌（实测 2026-12-13 21:37：用户在听
        QQ 音乐/醉里音乐，歌词却是《睡前别想太多》）。判据按可靠性排序：
        WASAPI 里还在出声 > elog 记的 pid 还活着 > 按进程名还找得到。
        探测本身出错时一律当成「还在」，不做任何「已退出」判定。
        """
        if self._netease_audible():
            self._elog_dead_logged = False
            return True
        try:
            h = self._netease_log.health
        except Exception:
            return True         # 不是真的 elog 源（测试桩/替换实现），不插手
        pid = str((h or {}).get("pid") or "")
        if pid.isdigit():
            alive = bool(_pid_image(pid))
        else:
            alive = _process_exists_like("cloudmusic", "netesound", "netease")
        if alive:
            self._elog_dead_logged = False
            return True
        if not getattr(self, "_elog_dead_logged", False):
            self._elog_dead_logged = True
            log("网易云已退出（elog pid %s），丢弃旧快照，交回 SMTC / 窗口标题源"
                % (pid or "-"))
        return False

    def _netease_audible(self) -> bool:
        """WASAPI 里 cloudmusic 是否**真的在出声**（按进程电平）。拿不准一律 False。

        只查「会话 ACTIVE」会把「暂停但会话还挂着」的网易云当成在播（设备电平
        又被别的播放器撑着），于是它被选成「在播的那个」、界面切过去放一首
        早就不在放的歌。按进程电平判断才区分得开。
        """
        try:
            if self._audio.is_active("cloudmusic.exe"):
                return True
            table = self._audio.active_processes()
        except Exception:
            return False
        # 部分构建进程名是 netesound/neteasecloudmusic：退一步按名字命中再问电平
        for proc, active in (table or {}).items():
            name = str(proc).lower()
            if active and ("cloudmusic" in name or name.startswith("netease")):
                try:
                    return bool(self._audio.is_active(name))
                except Exception:
                    return False
        return False

    async def _emit_external(self, info, prefix):
        """把降级源的曲目/进度按 SMTC 同形态发出去。"""
        sid = prefix + info["proc"]
        if sid != self._session_id:
            kind = ("网易云播放事件日志" if prefix == "neteaselog:"
                    else "窗口标题兜底源")
            log("SMTC 无可用会话，改用%s：%s（%r - %r）"
                % (kind, info["proc"], info["title"], info["artist"]))
            if prefix == "title:":
                # 只有在真的采用这个源时才说明它的前提，避免常驻轮询时反复刷屏
                log("窗口标题源：进度按「观察到切歌起」计算；若本曲已放了一段时间，"
                    "整体偏差可用「歌词偏移」菜单校准，下次切歌自动归正")
            self._session_id = sid
            self._empty_streak = 0
            self._last_source = sid
            self._last_switch_ts = time.time()
            self._key = None
            self._had_session = True
            # 僵死/反向桥接与位置冻结基准全部作废（属于上一个会话）
            self._last_raw_pos = None
            self._pos_frozen_since = 0.0
            self._stuck_streak = 0
            self._stuck_logged = False
            self._zombie = False
            self._alive_streak = 0
            self._timeline.reset()
            self.mediaChanged.emit(None)
        self._last_source = sid
        key = (info["title"], info["artist"])
        playing_now = info.get("status") == "PLAYING"
        if playing_now and (key != self._key or not self._ext_playing):
            # 起播或换歌都算「用户刚点了这个源」——双平台同播时的排序依据
            self._ext_change_ts = time.time()
        self._ext_playing = playing_now
        if key != self._key:
            self._key = key
            self._key_ts = time.monotonic()   # 供 SMTC 侧的换歌抖动抑制对齐时间基准
            self._pending_key = None
            # 降级源换歌以前完全不打日志，出问题只能靠猜「到底有没有换」。
            log("降级源换歌：%r - %r（%s）"
                % (info["title"], info["artist"], sid))
            cache = getattr(type(self), "_cover_cache", None)
            if cache is None:
                cache = type(self)._cover_cache = {}
            cached = cache.get(key)
            payload = {
                "title": info["title"],
                "artist": info["artist"],
                "album": info.get("album") or "",
                "source": sid,
                "cover": cached,
                # 网易云日志里是真实时长；窗口标题源恒为 0（未知）
                "duration": float(info.get("duration") or 0.0),
                # elog 的原生播放事件带 songId：取词时用它直取，避免按歌名
                # 猜版本（同名不同录音时间轴会对不上）。窗口标题源没有这个。
                "netease_id": info.get("song_id"),
            }
            self.mediaChanged.emit(dict(payload))
            # 降级源没有 SMTC 缩略图，但网易云的 elog 带了 album.picUrl。
            # 抓成字节发出去，封面才和「实际在播的那一版」一致；不抓的话只能
            # 等歌词源按歌名匹配到的封面，同名不同版会张冠李戴。
            url = (info.get("cover_url") or "").strip()
            if not cached and url:
                data = await self._fetch_cover_url(url)
                if data:
                    cache[key] = data
                    while len(cache) > 24:
                        cache.pop(next(iter(cache)))
                    payload["cover"] = data
                    self.mediaChanged.emit(dict(payload))
        self.ticked.emit(float(info["pos"]), float(info.get("duration") or 0.0),
                         info["status"])
        await asyncio.sleep(self._poll_interval(info["status"]))

    async def _fetch_cover_url(self, url: str):
        """把封面 URL 抓成字节，供降级源使用（放到线程里，不阻塞采集循环）。

        复用 lyrics.fetch.fetch_cover_image：它自带内存 + 磁盘缓存和图片魔数校验，
        重复调用不会重复下载。
        """
        if not url:
            return None
        try:
            from lyrics.fetch import fetch_cover_image
            return await asyncio.wait_for(
                to_thread(fetch_cover_image, url, 5.0), 7.0)
        except Exception:
            log("cover fetch failed: %s\n%s" % (url[:90], traceback.format_exc()))
            return None

    async def _cover_bytes(self, props):
        for attempt in (0, 1):
            try:
                thumb = props.thumbnail
                if thumb is None:
                    return None
                stream = await asyncio.wait_for(thumb.open_read_async(), 6.0)
                size = int(stream.size)
                if size <= 0 or size > 12 * 1024 * 1024:
                    return None
                # DataReader 需要 IInputStream；直接传 IRandomAccessStream
                # 在 QQ 音乐上会卡住，导致封面读不出来、回落到歌词站错封面。
                reader = DataReader(stream.get_input_stream_at(0))
                await asyncio.wait_for(reader.load_async(size), 6.0)
                buf = bytearray(size)
                reader.read_bytes(buf)  # winsdk: 传入数组就地填充
                return bytes(buf)
            except Exception:
                if attempt == 0:
                    await asyncio.sleep(0.15)
                    continue
                log("cover read failed:\n" + traceback.format_exc())
        return None

    async def _main(self):
        while not self._ready.is_set():
            self._poll_alive_ts = time.monotonic()
            await asyncio.sleep(0.05)
        # 延迟导入 SMTC 绑定：这 ~155ms 花在采集线程里，主线程不用等（启动更快）
        # 绑定不可用时不再直接退出线程：网易云等客户端可能压根不注册 SMTC
        # 会话（实测商店版 3.1.23 被服务端灰度关掉），窗口标题兜底源仍能
        # 给出曲目与进度。见 media/title_source.py。
        smtc_ok = _load_smtc()
        manager = None
        if smtc_ok:
            # 任何 WinRT 操作都可能永不返回（QQ 音乐偶发）——一律带超时，
            # 卡死只损失一次轮询（走 poll error → 1.5s 后重试），绝不冻结采集线程
            try:
                manager = await asyncio.wait_for(MediaManager.request_async(), 20.0)
            except Exception:
                log("SMTC manager 不可用，本轮起只走窗口标题兜底源:\n"
                    + traceback.format_exc())
                smtc_ok = False
        while True:
            try:
                self._poll_alive_ts = time.monotonic()   # 看门狗心跳
                now = time.time()
                now_mono = time.monotonic()
                # 本机外推位置：上一拍采用值 + 已经过去的时间（暂停时按不前进算）
                expect_pos = None
                if self._last_pos_val is not None:
                    expect_pos = self._last_pos_val + max(
                        0.0, now_mono - self._last_pos_mono)
                session = (self._pick_session(manager, self._last_source,
                                              self._audio,
                                              preferred=self._session_obj,
                                              expect_pos=expect_pos,
                                              report=self._record_multi_instance)
                           if smtc_ok and manager is not None else None)
                self._session_obj = session
                # 「SMTC 里有会话」不等于「有东西在放」：播放器暂停/退出后会话
                # 往往还挂着，QQ 音乐甚至会继续刷新时间线，`_pick_session` 要等它
                # 陈旧 90 秒才丢。这期间若网易云正播（它不注册 SMTC，只在日志里），
                # 界面就一直是上一个播放器 —— 实测用户看到「放的是网易云，界面还是
                # QQ 音乐」，最长错 90 秒。这里让「真正在播的那个」优先。
                if session is not None:
                    # SMTC 刚断的几秒内也算「还活着」：标题源此刻去扫窗口最容易
                    # 撞上播放器换窗口，把整进程拖进 EnumWindows 等锁（见 _external_probe）。
                    try:
                        smtc_raw = _status_name(
                            session.get_playback_info().playback_status)
                    except Exception:
                        smtc_raw = ""
                    ext_a, ext_b = self._external_probe(
                        smtc_alive=bool(
                            session is not None
                            or (time.time() - self._last_smtc_ts) < 8.0))
                    ext_playing = any(
                        x and x.get("status") == "PLAYING"
                        for x in (ext_a, ext_b))
                    smtc_sid = session.source_app_user_model_id or ""
                    was_dead = (self._smtc_dead_sid == smtc_sid)
                    # 「位置不动 1.2 秒」也算已经暂停：QQ 音乐按了暂停仍报 PLAYING
                    try:
                        _pos_now = _to_seconds(session.get_timeline_properties().position)
                    except Exception:
                        _pos_now = None
                    self._hb_pos, self._hb_since, _stalled = _stall_track(
                        self._hb_pos, _pos_now, self._hb_since, now_mono)
                    if _pos_now is not None:
                        # 只记「往下走」的采样：回退值（另一条会话从 0 秒重开）
                        # 不该把外推基准一起拉回去，否则连续性判定自己先失灵。
                        if (self._last_pos_val is None
                                or _pos_now >= self._last_pos_val - 2.0):
                            self._last_pos_val = _pos_now
                        elif (_pos_now <= self._last_pos_val - 20.0
                                and not self.multi_instance_count):
                            # 只有一个来源时的回退是真 seek / 重播，认它；
                            # 多实例同时出声时的回退是另一条会话在放别的歌，
                            # 认了就等于把基准拽回 0（正是要防的那件事）。
                            self._last_pos_val = _pos_now
                        self._last_pos_mono = now_mono
                    audible = self._session_audible(session, _stalled)
                    other_playing = ext_playing or self._netease_audible()
                    handover = _should_handover(audible, smtc_raw,
                                                other_playing, _stalled)
                    override, since, dead = _decide_stale_session(
                        audible, ext_playing or handover,
                        self._override_since, now_mono,
                        self._smtc_dead_sid, smtc_sid,
                        hold=(0.0 if handover else OVERRIDE_HOLD_SECONDS))
                    # 两边都在放（双平台同播）：谁最近「起播 / 换歌」就显示谁 ——
                    # 那才是用户刚点的那个。1.5s 死区避免同一时刻互相抢。
                    # 定完谁赢，把另一个暂停掉（用户口径：以最后一次放为准）。
                    both_playing = (smtc_raw == "PLAYING" and ext_playing)
                    _ext_kind = ("netease" if (self._last_source or "").startswith(
                        "neteaselog:") else "other")
                    _ext_newer = self._ext_change_ts > self._smtc_change_ts + 1.5
                    _smtc_newer = self._smtc_change_ts > self._ext_change_ts + 1.5
                    if (both_playing and _AUTO_PAUSE_OTHER and not override
                            and now_mono - self._autopause_ts > 15.0):
                        target = _autopause_target(_ext_newer, _smtc_newer, _ext_kind)
                        stamp = (smtc_sid, round(max(self._ext_change_ts,
                                                     self._smtc_change_ts), 1))
                        if target and stamp != self._autopause_key:
                            self._autopause_key = stamp
                            self._autopause_ts = now_mono
                            if target == "smtc":
                                await self._pause_smtc_session(session)
                            elif self._netease_ctrl == "untried":
                                # 网易云不注册 SMTC，只能试系统命令；成不成要看回读
                                self._netease_ctrl = "sent"
                                self._netease_ctrl_ts = now_mono
                                self._pause_process_by_name("cloudmusic")
                    if self._netease_ctrl == "sent" and now_mono - self._netease_ctrl_ts > 2.5:
                        if ext_playing:
                            self._netease_ctrl = "dead"
                            log("自动暂停：网易云不响应系统暂停命令 → 此后只切换显示，"
                                "不再反复试（想让它也能被暂停，需在网易云里开启"
                                "「系统媒体控制」）")
                        else:
                            self._netease_ctrl = "ok"
                    if (not override and smtc_raw == "PLAYING" and ext_playing
                            and _ext_newer):
                        override = True
                        if not getattr(self, "_ext_recent_logged", False):
                            self._ext_recent_logged = True
                            log("两个播放器都在放，降级源 %r 更晚起播/换歌 → 以它为准"
                                % (self._last_source or "neteaselog:"))
                    elif not ext_playing:
                        self._ext_recent_logged = False
                    self._override_since, self._smtc_dead_sid = since, dead
                    if override:
                        if not was_dead:
                            log("SMTC 会话 %r %s" % (
                                smtc_sid,
                                "已暂停且另一个播放器在出声 → 立刻让位" if handover
                                else "持续没播也没出声，降级源在播 → 此后以在播的为准"))
                        session = None
                if session is None:
                    # 没有可用会话 ≠ 没在放歌：降级源供上数就不发 CLOSED
                    served = await self._external_poll()
                    if served == "served":
                        self._title_hold_since = 0.0
                        # 必须歇一拍再 continue：这条分支不经过循环末尾的 sleep，
                        # 直接重开一轮会变成忙转（实测 1 秒跑 12 轮、日志刷屏）。
                        await asyncio.sleep(_POLL_PLAYING)
                        continue
                    if served == "held":
                        # SMTC 刚失联、标题源报的是别的 App → 既别切过去，也别清空：
                        # 保持上一拍的画面等 SMTC 回来（实测 18 秒后自己恢复）。
                        # 但「保持」不能无限：真断供（或用户暂停了另一首）时，
                        # 一直挂着上一首的歌词同样是错，超过 TITLE_HOLD_MAX 落回就绪。
                        # 负值 = 这一轮「保持」已经判过超时，别再每秒重发 CLOSED。
                        if self._title_hold_since > 0:
                            if now_mono - self._title_hold_since > TITLE_HOLD_MAX:
                                self._title_hold_since = -1.0
                                log("SMTC/标题源持续无可用数据超过 %.0fs → 界面回到就绪"
                                    % TITLE_HOLD_MAX)
                                if self._had_session:
                                    self._had_session = False
                                    self._key = None
                                    self._last_source = ""
                                    self._session_id = ""
                                    self.mediaChanged.emit(None)
                                self.ticked.emit(0.0, 0.0, "CLOSED")
                        elif self._title_hold_since == 0:
                            self._title_hold_since = now_mono
                        await asyncio.sleep(1.0)
                        continue
                    self._title_hold_since = 0.0
                    # 换歌/起播瞬间 SMTC 会短暂查不到会话（实测 Electron 播放器）：
                    # 一拍空就清掉会连带清歌词、清基准，下一拍又接回来。连空
                    # EMPTY_RESET_POLLS 拍才判真断；这期间保持上一拍画面不动。
                    if self._had_session or self._session_id != "":
                        self._empty_streak += 1
                        if self._empty_streak < EMPTY_RESET_POLLS:
                            await asyncio.sleep(1.0)
                            continue
                    else:
                        self._empty_streak = 0
                    if self._had_session:
                        self._had_session = False
                        self._key = None
                        self._last_source = ""
                        self._session_id = ""
                        self.mediaChanged.emit(None)
                    self.ticked.emit(0.0, 0.0, "CLOSED")
                    await asyncio.sleep(1.0)
                    continue
                sid = session.source_app_user_model_id or ""
                # 记录「SMTC 还活着」的时刻：它短暂失败时窗口标题源要用这个时间
                # 判断「现在能不能接管」（见 should_adopt_title_fallback）。
                self._last_smtc_ts = time.time()
                status = _status_name(session.get_playback_info().playback_status)
                playing = status == "PLAYING"
                # 恢复播放也算「用户刚点了这个播放器」：不记的话，两个平台一起放时
                # 用户在 QQ 按了播放，界面还会赖在网易云上不动（2026-12-02 报障
                # 「点暂停就冲突」的另一半）。
                _prev = self._smtc_prev
                if _prev and _prev[0] == sid and playing and not _prev[1]:
                    self._smtc_change_ts = time.time()
                self._smtc_prev = (sid, playing)
                tl = session.get_timeline_properties()
                age = self._lut_age(tl)
                # ⓪ SMTC 僵死桥接（2026-11-12 实锤）：QQ 音乐在正常播放，SMTC 却把
                #   playback_status 报成 PAUSED、timeline.position 停在 104.7s 不再更新
                #   （last_updated_time 陈旧度一路涨到 134s）。只信 SMTC 的话歌词和进度条
                #   会一起冻死，用户看到「完全不同步，重新获取也没用」——重新抓词救不了
                #   停摆的时钟。这里用 WASAPI 音频会话状态做独立真相源：该进程仍在向
                #   默认输出设备送音频，就按 PLAYING 处理，让下游锚点外推继续走字；
                #   SMTC 一旦恢复上报，_apply_tick 的硬对齐会把这段时间的偏差吃掉。
                # 但「另一个平台正在放」时这条证据会失真：暂停中的 QQ 音乐照样开着
                # 音频流（会话 ACTIVE）、设备电平也被网易云撑着，看上去永远「在出声」。
                # 此时位置还冻着，就不是在放 → 不桥接，否则两个平台一起放时一暂停就
                # 互抢（2026-12-02 报障「点暂停就冲突」）。
                alive = ((not playing) and self._audio.is_active(sid)
                         and not (ext_playing and _stalled >= 1.2))
                self._alive_streak = (self._alive_streak + 1) if alive else 0
                bridged = _smtc_zombie_bridge(
                    status, alive, self._had_session, _is_music_aumid(sid),
                    self._alive_streak)
                if bridged:
                    if not self._zombie:
                        self._zombie = True
                        log("SMTC 僵死：AUMID=%s status=%s raw_pos=%.1f，但该进程音频仍在输出 "
                            "→ 改按 PLAYING 继续走字（WASAPI 兜底）"
                            % (sid, status, _to_seconds(tl.position)))
                    status = "PLAYING"
                    playing = True
                elif playing and self._zombie:
                    self._zombie = False
                    log("SMTC 恢复上报（僵死结束），重新按播放器进度对齐")
                # ① 陈旧且未播放（如 QQ 音乐异常残留、用户已切走的暂停会话）视作
                #   「无有效播放」。但我们正在跟踪一个真实播放源、且它刚消失不久时，
                #   先冻结（迟滞），不急着切到就绪态——避免抖音网页版 SMTC 每秒闪烁时
                #   歌词条反复闪「已就绪」或跳到陈旧歌词。
                if not playing and age > STALE_SESSION_AGE:
                    if self._session_id != "" and (now - self._last_switch_ts) < SESSION_HYSTERESIS:
                        await asyncio.sleep(0.5)
                        continue
                    if self._had_session or self._session_id != "":
                        self._had_session = False
                        self._key = None
                        self._last_source = ""
                        self._session_id = ""
                        self.mediaChanged.emit(None)
                    self.ticked.emit(0.0, 0.0, "IDLE")
                    await asyncio.sleep(1.0)
                    continue
                # ② 到此：候选要么是 PLAYING，要么是近期（未陈旧）的非播放（如刚暂停的歌）
                # 先读媒体元数据：浏览器里的视频页（抖音/B 站/YouTube 等）会作为
                # HTML5 视频挂进 SMTC，标题是网页标题、没有歌手。它们不是歌曲，
                # 不能进入歌词舞台——否则一开抖音，整个界面就变视频页面标题。
                # 这一次 WinRT 读属性在真机上会偶发失败（2026-12-13 23:31
                # OSError [WinError -2147023170] 远程过程调用失败）：失败本身不该
                # 把整轮打断、更不该因此清空界面，同一会话沿用上一拍的标题即可。
                try:
                    props = await asyncio.wait_for(
                        session.try_get_media_properties_async(), 10.0)
                    title = props.title or ""
                    artist = props.artist or ""
                except Exception:
                    cached = self._props_cache
                    if cached and cached[0] == sid:
                        title, artist = cached[1], cached[2]
                        if now - self._props_err_log_t > 10.0:
                            self._props_err_log_t = now
                            log("SMTC 媒体属性读取失败，沿用上一拍标题（%r - %r，%s）"
                                % (title, artist, sid))
                    else:
                        if now - self._props_err_log_t > 10.0:
                            self._props_err_log_t = now
                            log("SMTC 媒体属性读取失败且没有可沿用的标题（%s），等一拍重试"
                                % sid)
                        await asyncio.sleep(0.5)
                        continue
                self._props_cache = (sid, title, artist)
                if _is_ignored_media(title, artist, sid):
                    if self._had_session or self._session_id != "":
                        self._had_session = False
                        self._key = None
                        self._last_source = ""
                        self._session_id = ""
                        self._zombie = False
                        self._alive_streak = 0
                        log("忽略视频网页媒体（不是歌曲）: %r AUMID=%s"
                            % (title, sid))
                        self.mediaChanged.emit(None)
                    self.ticked.emit(0.0, 0.0, "IDLE")
                    await asyncio.sleep(1.0)
                    continue
                self._had_session = True
                # 会话切换（幽灵/重复启动/抖音闪烁）：强制复位歌词数据 + 重新锚定外推基准。
                # 加迟滞：当前会话刚消失、候选又没在播时，先冻结等待真源回来，
                # 避免抖音网页版 SMTC 每秒闪烁时跳到陈旧的 QQ 音乐会话。
                if sid != self._session_id:
                    switching_blocked = (
                        not playing
                        and self._session_id != ""
                        and (now - self._last_switch_ts) < SESSION_HYSTERESIS
                    )
                    # 追加（2026-12-02）：当前显示的是降级源（网易云在播），候选却
                    # 是「挂着但没在放」的 SMTC 会话（暂停的 QQ 音乐，位置冻在 48s）。
                    # 迟滞期一过就切过去，界面就在两个播放器之间每十几秒横跳一轮。
                    # 候选没在放 ⇒ 切过去只会更差，一律不切，并把死会话粘住。
                    if (not playing
                            and self._session_id.startswith(("neteaselog:", "title:"))):
                        switching_blocked = True
                    # 双方都在出声时不许「换台」：见 SESSION_SWITCH_MIN_DWELL。
                    # 只在候选也在播放、且上一拍显示的是 PLAYING 时才拦，避免拖慢
                    # 「停在 A、实际在 B 放」这种真接力。
                    if (playing and self._last_status == "PLAYING"
                            and (now - self._last_switch_ts) < SESSION_SWITCH_MIN_DWELL):
                        switching_blocked = True
                        if now - self._dwell_log_t > 2.0:
                            self._dwell_log_t = now
                            log("会话切换过快（%.1fs 内已切过），暂缓切到 %r"
                                % (now - self._last_switch_ts, sid))
                    if switching_blocked:
                        if not playing and self._smtc_dead_sid != sid:
                            self._smtc_dead_sid = sid
                            log("拒绝切到没在放的 SMTC 会话 %r（降级源在播：%s）"
                                % (sid, "是" if self._ext_playing else "否"))
                        # 维持当前显示（冻结），下一轮再判；等待真播放源恢复或超时
                        await asyncio.sleep(0.5)
                        continue
                    n = len(list(manager.get_sessions()))
                    log("SMTC 会话切换: %r -> %r（当前共 %d 个会话），复位歌词与基准"
                        % (self._session_id or "<none>", sid, n))
                    self._session_id = sid
                    self._empty_streak = 0
                    self._last_source = sid
                    self._last_switch_ts = now
                    self._key = None
                    # 换会话 ⇒ 反向桥接的「位置冻结」基准作废（上一会话的位置
                    # 与新会话无关，留着会误判成冻结）
                    self._last_raw_pos = None
                    self._pos_frozen_since = 0.0
                    self._stuck_streak = 0
                    self._stuck_logged = False
                    self._timeline.reset()
                    self.mediaChanged.emit(None)
                self._last_source = sid

                key = (title, artist)
                if key != self._key:
                    # 抖动抑制：上一首落地还不到 CHURN_HOLD 秒，新歌又来了 ⇒ 不落地，
                    # 等这首自己稳够 CHURN_HOLD 秒再说（见 CHURN_HOLD 注释）。
                    if self._key is not None and self._key_ts:
                        now_m = time.monotonic()
                        adopt, self._pending_key, self._pending_since, self._churn_hits = _churn_gate(
                            self._key, self._key_ts, self._pending_key,
                            self._pending_since, key, now_m, self._churn_hits)
                        if not adopt:
                            if now_m - self._churn_log_t > 5.0:
                                self._churn_log_t = now_m
                                log("换歌过快：%r 落地 %.1fs 后又报 %r，先不切显示，"
                                    "等它稳定 %.1fs"
                                    % (self._key[0] or "-", now_m - self._key_ts,
                                       title or "-", CHURN_HOLD))
                            await asyncio.sleep(0.25)
                            continue
                    self._key = key
                    self._key_ts = time.monotonic()
                    self._pending_key = None
                    self._smtc_change_ts = time.time()   # 起播/换歌时刻（同播仲裁用）
                    payload = {
                        "title": title,
                        "artist": artist,
                        "album": props.album_title or "",
                        "source": sid,
                        "cover": None,
                        # 歌曲总时长：歌词多源择优时用来判断"末行是否贴合全长"
                        # （同时喂给酷狗搜索做时长对齐，脏值会直接带歪匹配）
                        "duration": _sane_duration(tl),
                    }
                    cache = getattr(type(self), "_cover_cache", None)
                    if cache is None:
                        cache = type(self)._cover_cache = {}
                    cached = cache.get(key)
                    if cached:
                        payload["cover"] = cached
                    self.mediaChanged.emit(dict(payload))
                    if not payload["cover"]:
                        cover = await self._cover_bytes(props)
                        if cover:
                            cache[key] = cover
                            while len(cache) > 24:
                                cache.pop(next(iter(cache)))
                            payload["cover"] = cover
                            self.mediaChanged.emit(dict(payload))
                # 二次读取的原始 SMTC 状态只用来判断「僵死是否已恢复」，不能
                # 覆盖桥接结果；否则 WASAPI 兜底会在同一轮被立刻抹掉。
                raw_status = _status_name(
                    session.get_playback_info().playback_status)
                status = _effective_tick_status(raw_status, bridged)
                raw_pos = _to_seconds(tl.position)
                age = self._lut_age(tl)
                dur = _to_seconds(tl.end_time)
                # 反向桥接：SMTC 说在放、实际已停（用户按了暂停但播放器还报
                # PLAYING）⇒ 改判为 PAUSED，让歌词立刻冻结而不是继续外推。
                # 判据见 _stuck_playing_bridge：位置连续 frozen_for 秒不动 +
                # 音频侧确认此刻没有声音，两者同时成立才改判。
                if (self._last_raw_pos is None
                        or abs(raw_pos - self._last_raw_pos) > 0.05):
                    self._last_raw_pos = raw_pos
                    self._pos_frozen_since = 0.0
                    frozen_for = 0.0
                else:
                    if not self._pos_frozen_since:
                        self._pos_frozen_since = now_mono
                    frozen_for = now_mono - self._pos_frozen_since
                if raw_status == "PLAYING" and frozen_for >= STUCK_PLAYING_SECONDS:
                    self._stuck_streak += 1
                else:
                    self._stuck_streak = 0
                # 音频侧证据要查 COM 快照，只在便宜的条件都成立时才去问
                silent = False
                if (raw_status == "PLAYING"
                        and frozen_for >= STUCK_PLAYING_SECONDS
                        and self._stuck_streak >= 2):
                    silent = self._audio.is_process_silent(sid)
                if _stuck_playing_bridge(raw_status, frozen_for, silent,
                                         self._stuck_streak):
                    if not self._stuck_logged:
                        self._stuck_logged = True
                        log("反向桥接：SMTC 报 PLAYING 但位置停在 %.1f 已 %.1fs、"
                            "该进程无音频输出 → 判定为真暂停，冻结歌词"
                            % (raw_pos, frozen_for))
                    status = "PAUSED"
                elif raw_status != "PLAYING":
                    self._stuck_logged = False
                # 本应用自己刚发过 seek：先把锚点挪到目标，否则到播放器上报
                # 新样本之间，歌词会先弹回旧位置再跳过去。
                self._apply_pending_seek(sid, time.time(), _sane_duration(tl))
                # position 是 last_updated_time 那一刻的快照：交给时间轴层换算成
                # 此刻的位置（按曲目时长判戳可信度、夹取到曲目范围、
                # 「位置变了但戳没变」按此刻算）。时长用 _sane_duration：
                # 脏的 end_time 会让夹取把位置压回去（实测 QQ 音乐 30 分钟的
                # 曲子只报 34.5s）。
                # 倍速播放（QQ 音乐/网易云都支持 0.5~2x）时，位置推进速度不是 1.0。
                # SMTC 的 playback_rate 就报的这个值；不传给时间轴层的话，歌词
                # 会按 1x 外推，越放越偏（用户口径的「和歌词对不上」之一）。
                try:
                    _rate_val = float(getattr(tl, "playback_rate", 1.0) or 1.0)
                except Exception:
                    _rate_val = 1.0
                pos = self._timeline.observe(
                    sid, raw_pos, self._lut_epoch(tl), _sane_duration(tl),
                    status == "PLAYING", time.time(), rate=_rate_val)
                # 停摆诊断（2026-11-14）：「歌词看起来卡住」时用来分清真假停摆。
                # 设备电平是唯一与播放器声明无关的证据：有声音却报暂停 = 僵死；
                # 没声音 = 真停了（此时冻结才是对的）。只记日志，不改行为。
                if (status != "PLAYING" and age > 5.0
                        and time.time() - self._stall_log_t > 30.0):
                    self._stall_log_t = time.time()
                    try:
                        tbl = self._audio.active_processes()
                        proc = _aumid_process(sid)
                        if not tbl:
                            sess = "探针不可用"
                        elif proc in tbl:
                            sess = "出声中" if tbl[proc] else "未出声"
                        else:
                            sess = "无该进程会话"
                    except Exception:
                        sess = "未知"
                    log("停摆诊断: status=%s pos=%.1f age=%.0fs 本进程音频=%s "
                        "设备电平=%.3f（-1=取不到）"
                        % (status, raw_pos, max(age, 0.0), sess,
                           self._audio.device_peak()))
                self.ticked.emit(pos, dur if dur > 0 else 0.0, status)
                # 会话健康快照（~20s 一次）：用于事后区分"真 Paused" / "幽灵死会话"
                now = time.time()
                if status != self._last_status or now - self._sess_log_t > 20.0:
                    self._last_status = status
                    self._sess_log_t = now
                    if status != "PLAYING":
                        log("会话健康: AUMID=%s status=%s raw_pos=%.1f age=%.1fs "
                            "→ 外推值=%.1f（非 PLAYING，冻结属于系统正确行为）"
                            % (sid, status, raw_pos, max(age, 0.0), pos))
                    else:
                        log("会话健康: AUMID=%s status=PLAYING raw_pos=%.1f age=%.1fs "
                            "→ 外推值=%.1f" % (sid, raw_pos, max(age, 0.0), pos))
                await asyncio.sleep(self._poll_interval(status))
            except Exception:
                log("poll error:\n" + traceback.format_exc())
                await asyncio.sleep(1.5)

