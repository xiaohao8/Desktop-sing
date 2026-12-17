r"""播放位置的时间轴估计：把「某一刻的快照」折算成此刻的位置。

为什么需要单独一层
------------------
SMTC 给的 ``Position`` 不是「现在的位置」，而是 ``LastUpdatedTime`` **那一刻**
的位置。播放器想推才推：Spotify / 浏览器在 seek、暂停、恢复时都推，有些只在新
曲目开始时推一次。所以真正的位置 = 快照位置 + 快照年龄 × 播放倍率。

旧实现 ``_live_pos`` 只是「补一个很小的年龄窗口」，遇到两类情况会出错：

* 播放器推得很少（一首歌只推一次），年龄很快超出窗口 → 位置冻死；
* 时间戳陈旧但 ``position`` 其实是最新的 → 重复计数，歌词整体偏快；
* 快照里的 ``end_time`` 是脏值（实测 QQ 音乐 30 分钟的曲子报 34.5s）→
  按它夹取会把位置压回 34 秒。

思路移植自 fly-island 的 ``media_control/timeline.rs``（GPL-3.0），按其语义
重写为 Python，并补了一条「按曲目时长判断时间戳可信度」的规则。

对外只有一个方法
----------------
:meth:`TimelineTracker.observe` —— 喂一次快照，拿回此刻该显示的位置。
它自己记住上一次的样本与锚点，所以调用方只管每拍喂原始值。
"""
import math

# 时间戳比本机时钟超前这么多秒以内，仍当作有效（两边时钟有微小偏差）
FUTURE_TOLERANCE = 1.0
# 时间戳比「曲目时长 + 这个余量」还老，说明它不是这一刻的快照，不可信
STALE_SLACK = 60.0
# 速率学习：至少这么多可信样本、时间跨度至少这么多秒才拟合
RATE_MIN_SAMPLES = 6
RATE_MIN_SPAN = 10.0
# 学习速率与上报速率的相对偏差超过这个值才采用学习值（0.5%）
RATE_DEV = 0.005
# 学习速率的合理区间，超出视为噪声（变速播放极端值 / 拟合跑飞）
RATE_CLAMP = (0.5, 2.0)
# 回跳抑制：播放中位置小幅后退小于这个秒数，按取整抖动处理，不重锚
BACK_JITTER = 1.5


def _clamp(value, duration):
    """把位置夹进曲目范围；时长未知时只保证非负。"""
    if duration > 0:
        return max(0.0, min(float(value), duration))
    return max(0.0, float(value))


def believable(updated, now, duration):
    """这个时间戳能不能当作「快照是哪一刻取的」。"""
    if updated is None or updated <= 0:
        return False
    age = now - updated
    if age < -FUTURE_TOLERANCE:
        return False
    if duration > 0 and age > duration + STALE_SLACK:
        return False
    return True


def fit_rate(pairs):
    """对 (时刻, 位置) 样本做最小二乘，返回 dPosition/dTime（即实际倍率）。

    样本不足 RATE_MIN_SAMPLES、或时间跨度不足 RATE_MIN_SPAN、或时间全相同
    时返回 None（不猜）。
    """
    pts = [(float(t), float(p)) for t, p in pairs]
    if len(pts) < RATE_MIN_SAMPLES:
        return None
    ts = [p[0] for p in pts]
    if max(ts) - min(ts) < RATE_MIN_SPAN:
        return None
    n = len(pts)
    sx = sum(t for t, _ in pts)
    sy = sum(p for _, p in pts)
    sxx = sum(t * t for t, _ in pts)
    sxy = sum(t * p for t, p in pts)
    den = n * sxx - sx * sx
    if den == 0:
        return None
    return (n * sxy - sx * sy) / den


def rate_trusted(reported, learned):
    """该用上报速率还是学习速率。

    只有当学习值落在合理区间、且与上报值相对偏差超过 RATE_DEV 时才采用学习值；
    否则维持上报值。这样「播放器报的速率本来就准」时行为完全不变。
    """
    lo, hi = RATE_CLAMP
    if learned is None or not (lo <= learned <= hi):
        return reported
    if not (isinstance(reported, (int, float)) and reported > 0):
        return learned
    if abs(learned - reported) / reported >= RATE_DEV:
        return learned
    return reported


class TimelineTracker:
    """一条会话的时间轴跟踪器；换会话/换曲目时自动重来。"""

    def __init__(self):
        self._session = None
        self._sample = None      # (position, updated, duration)
        self._anchor = None      # (position, at, playing, rate)
        self._zero_hold = 0      # 「突然归零」的连续次数（占位采样防护）
        self._fit = []           # 近期 (本机时刻, 上报位置) 样本，用于拟合真实倍率
        self._learned = None     # 学习到的倍率；None = 沿用上报值

    def reset(self):
        self._session = None
        self._sample = None
        self._anchor = None
        self._zero_hold = 0
        self._fit = []
        self._learned = None

    @staticmethod
    def _anchor_position(anchor, now, duration):
        position, at, playing, rate = anchor
        moved = 0.0
        if playing:
            moved = max(0.0, now - at) * rate
        return _clamp(position + moved, duration)

    def observe(self, session, position, updated, duration, playing, now,
                rate=1.0):
        """喂一次快照，返回此刻的位置。

        session  —— 会话标识（AUMID）；变了就当新会话重新锚定
        position —— 快照里的位置（秒）
        updated  —— 快照时间（epoch 秒，可 None）
        duration —— 曲目总时长（秒），0 表示未知
        playing  —— 此刻是否在播放
        now      —— 本机时钟（epoch 秒），与 updated 同一时基
        rate     —— 播放倍率，非法值按 1.0
        """
        duration = max(0.0, float(duration or 0.0))
        position = max(0.0, float(position or 0.0))
        if not (isinstance(rate, (int, float)) and math.isfinite(rate) and rate > 0):
            rate = 1.0

        # 「同一首曲子」用时长当身份（SMTC 的 start=0、end=时长，等价于看 start/end）。
        same_track = (self._session == session and self._sample is not None
                      and self._sample[2] == duration)
        if not same_track:
            # 换会话 / 换曲：拟合与学习速率全部作废，重新观察。
            self._fit = []
            self._learned = None
        # 本拍用「上一拍学到的速率」外推；学习值不可信时退回上报值。
        eff_rate = rate_trusted(rate, self._learned)

        # 占位采样防护：部分播放器在状态切换时会把 position 短暂报成 0
        # （taskbar-lyrics-displayer 也踩过，选择直接丢弃这类样本）。照抄硬锚点
        # 会把歌词一下甩回第一句。
        # 判据必须收窄：**位置归零但时间戳没跟着更新**才是占位采样。用户真的
        # 把进度条拖回开头时，播放器一定会带一个新时间戳，那种不能挡。
        # 连续两拍都是这种「无新戳的 0」才认定是真的从头开始。
        if (position <= 0.01 and same_track and self._sample[0] > 5.0
                and self._zero_hold < 1
                and (updated is None or updated == self._sample[1])):
            self._zero_hold += 1
            position = self._sample[0]
        elif position > 0.01:
            self._zero_hold = 0

        # 回跳抑制：播放中位置**小幅**后退（< BACK_JITTER）且带了新时间戳，
        # 多半是播放器取整抖动，不是真 seek —— 真把进度条往后拖是秒级以上的跳。
        # 不挡的话，歌词会在相邻两行之间反复跳字。挡了之后位置单调，观感稳定。
        if (same_track and playing and self._sample is not None
                and updated is not None and updated != self._sample[1]
                and 0.0 < (self._sample[0] - position) < BACK_JITTER):
            position = self._sample[0]

        sample = (position, updated, duration)

        # 必须把「同一首」和「这一拍完全没变」分开：位置变了但戳没变，说明播放器
        # 改了位置却没更新时间戳，那个位置就是此刻的，不能倒扣一个年龄。
        unchanged = (same_track and self._sample[0] == position
                     and self._sample[1] == updated)

        if unchanged and self._anchor is not None:
            _, _, anchor_playing, anchor_rate = self._anchor
            if anchor_playing == playing and anchor_rate == eff_rate:
                anchor = self._anchor
            else:
                # 播放态或倍率变了：用本机时钟把当前位置固定下来再重锚，
                # 否则「暂停一小时后恢复」会让位置一下跳过这一小时。
                anchor = (self._anchor_position(self._anchor, now, duration),
                          now, playing, eff_rate)
        else:
            # 「位置变了、时间戳没变」= 播放器改了位置却没更新戳，
            # 这个位置就是此刻的，不能倒着扣掉一个年龄。
            restamped = same_track and self._sample[1] == updated
            if (updated is not None and not restamped
                    and believable(updated, now, duration)):
                at = min(float(updated), now)
            else:
                at = now
            anchor = (_clamp(position, duration), at, playing, eff_rate)

        self._session = session
        self._sample = sample
        self._anchor = anchor

        # 速率学习：只在播放中、时间戳可信、同一首时累积样本。拟合出的斜率
        # 与上报倍率明显不符且落在合理区间，才作为下一拍的 eff_rate。
        if (playing and same_track and updated is not None
                and believable(updated, now, duration)):
            self._fit.append((now, position))
            if len(self._fit) > 40:
                self._fit = self._fit[-40:]
            slope = fit_rate(self._fit)
            if slope is not None:
                self._learned = slope

        return self._anchor_position(anchor, now, duration)

    def seeked(self, session, position, now, duration=0.0):
        """本应用自己让播放器跳到了 position：先锚住目标值，等播放器推新样本。

        不做这一步的话，跳转后到播放器上报之间，位置会先弹回旧值再跳过去。

        ⚠️ 刻意**不动** ``_sample``：播放器推来的旧样本要原样留着，下一拍才会
        被判成「这一拍没推、沿用锚点」，从而继续按跳转目标往前走。若在这里把
        样本改成新位置，就会命中「位置变了但戳没变」分支，位置反而弹回 0。
        """
        if self._session != session or self._anchor is None:
            return
        _, _, playing, rate = self._anchor
        self._anchor = (_clamp(position, duration), now, playing, rate)
        # 跳转是位置突变，之前累积的 (时刻,位置) 样本再拟合只会算出假速率。
        self._fit = []
        self._learned = None
