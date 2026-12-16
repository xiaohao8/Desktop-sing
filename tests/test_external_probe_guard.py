# -*- coding: utf-8 -*-
"""标题源扫描的硬闸门（2026-12-14 15:26 实测）

现场：播放器换歌时 SMTC 短暂 PAUSED，`_external_probe` 仍去 EnumWindows 扫窗口，
撞上播放器正在创建/销毁窗口，EnumWindows 拿住 user32 全局锁 40+ 秒，主窗口
paintEvent 一起被拖死（Responding=False、日志停写）。

规则：只要 SMTC 会话还活着（含 PAUSED、含刚断 8 秒内），标题源一律不扫；
只有它真的正在供数（engaged）时才继续轮询。
"""
from media.watcher import MediaWatcher


class _Src:
    def __init__(self, engaged=False):
        self.engaged = engaged
        self.calls = 0

    def poll(self):
        self.calls += 1
        return None


class _FakeWatcher:
    """只为跑这一个方法：不碰 QObject，也不建 SMTC。"""

    def __init__(self, smtc_alive):
        self._netease_log = _Src()
        self._fallback = _Src()
        self._ext_err_t = 0.0
        self.out = MediaWatcher._external_probe(self, smtc_alive=smtc_alive)

    def _note_elog_health(self):
        pass


def test_title_source_skipped_while_smtc_alive():
    fw = _FakeWatcher(True)
    assert fw._netease_log.calls == 1, "网易云日志源与窗口无关，仍要轮询"
    assert fw._fallback.calls == 0, "SMTC 活着时绝不能扫窗口标题"
    assert fw.out == (None, None)


def test_title_source_scanned_only_when_smtc_gone():
    fw = _FakeWatcher(False)
    assert fw._fallback.calls == 1


def test_engaged_title_source_keeps_polling():
    fw = _FakeWatcher.__new__(_FakeWatcher)
    fw._netease_log = _Src()
    fw._fallback = _Src(engaged=True)
    fw._ext_err_t = 0.0
    fw._note_elog_health = lambda: None
    MediaWatcher._external_probe(fw, smtc_alive=True)
    assert fw._fallback.calls == 1, "它正在供数，跳过会让歌词冻在上一条"
