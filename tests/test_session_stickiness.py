# -*- coding: utf-8 -*-
"""「暂停中的 SMTC 会话」不许从在播的降级源手里抢回显示（2026-12-02 报障）

现场：网易云在放，QQ 音乐停在同一首的 0:48 挂着。降级源已经在供数，但迟滞期
一过 `sid != _session_id` 就切回 QQMusic.exe，界面在 <1 首里横跳 14 秒一轮
（log：19:44:54 让位 → 19:45:12 切回 → 19:45:18 让位 → 19:45:26 切回）。
另一头，降级源偶尔一拍问不到数据（elog 正在写）会把粘性清掉，等于把门又开给
那个暂停会话。这两个口子都用纯函数钉住。
"""
from media.watcher import _decide_stale_session as D
from media.watcher import _should_handover as H
from media.watcher import _stall_track as T
from media.watcher import _autopause_target as A

SID = "QQMusic.exe"


def test_sticky_yield_after_hold():
    # 第一次成立只记起点
    assert D(False, True, 0.0, 100.0, "", SID) == (False, 100.0, "")
    # 保持期内不动
    assert D(False, True, 100.0, 101.0, "", SID)[0] is False
    # 超过保持期：让位并粘住
    ov, since, dead = D(False, True, 100.0, 102.0, "", SID)
    assert ov is True and dead == SID


def test_sticky_survives_ext_source_hiccup():
    """降级源一拍没数据 ≠ 它没在播：粘性不能因此放开。"""
    _, since, dead = D(False, True, 100.0, 102.0, "", SID)
    ov, since2, dead2 = D(False, False, since, 103.0, dead, SID)
    assert ov is False, "降级源空一拍就放手，暂停的 QQ 会立刻抢回显示"
    assert since2 == since and dead2 == SID
    # 数据恢复后无需重新等保持期
    assert D(False, True, since2, 103.5, dead2, SID)[0] is True


def test_no_sticky_when_ext_also_silent():
    """两边都没在播：不覆盖，保持期从头算（历史行为，避免误判）。"""
    assert D(False, False, 5.0, 6.0, "", SID) == (False, 0.0, "")


def test_release_when_session_really_audible():
    assert D(True, True, 102.0, 103.0, SID, SID) == (False, 0.0, "")


def test_handover_is_immediate_when_paused_and_other_plays():
    """暂停 + 另一个平台在出声 ⇒ 不等 2 秒保持期，立刻让位。"""
    assert H(False, "PAUSED", True) is True
    assert H(False, "STOPPED", True) is True


def test_no_immediate_handover_without_real_evidence():
    # 另一个源没在出声：可能是换曲瞬间的空档，仍按保持期来
    assert H(False, "PAUSED", False) is False
    # 会话还在放（哪怕 WASAPI 一时没抓到）：不动
    assert H(False, "PLAYING", True) is False
    # 真的有声音：绝不抢
    assert H(True, "PAUSED", True) is False


def test_position_stall_beats_wasapi_session_state():
    """暂停的播放器仍开着音频流（会话 ACTIVE），不能当成「在出声」。

    两个平台一起放时设备电平也不为 0，`is_process_silent` 同样失灵 —— 只有
    「位置一步没动」是硬证据。
    """
    from media.watcher import MediaWatcher

    class _Audio:
        def is_active(self, sid):
            return True        # 暂停中但会话仍是 ACTIVE

    class _Sess:
        source_app_user_model_id = "QQMusic.exe"

        def get_playback_info(self):
            raise RuntimeError("拿不到状态，只测停滞判据")

    w = MediaWatcher.__new__(MediaWatcher)
    w._audio = _Audio()
    assert w._session_audible(_Sess(), stalled=2.0) is False
    assert w._session_audible(_Sess(), stalled=0.0) is True


def test_autopause_target_picks_the_other_one():
    """两个平台一起放：暂停「不是最后起播的那个」。"""
    assert A(True, False, "netease") == "smtc"      # 网易云更新 → 暂停 QQ
    assert A(False, True, "netease") == "netease"   # QQ 更新 → 暂停网易云
    # 浏览器/标题源没有可靠暂停入口，别乱按
    assert A(False, True, "other") == ""
    # 同时起播（死区内）：谁都不暂停，避免互相按来按去
    assert A(False, False, "netease") == ""


def test_lying_playing_handover_after_position_stalls():
    """QQ 音乐按了暂停仍报 PLAYING、位置冻住：1.2 秒后照样让位。"""
    prev, since, stalled = T(None, 48.3, 0.0, 100.0)
    assert (prev, since, stalled) == (48.3, 0.0, 0.0)
    prev, since, stalled = T(prev, 48.3, since, 100.2)
    assert since == 100.2 and stalled == 0.0
    prev, since, stalled = T(prev, 48.3, since, 101.4)
    assert stalled >= 1.2
    assert H(False, "PLAYING", True, stalled) is True
    # 位置一动就归零（在放的时候绝不误判）
    prev, since, stalled2 = T(prev, 49.9, since, 101.5)
    assert stalled2 == 0.0 and since == 0.0
    assert H(False, "PLAYING", True, stalled2) is False
