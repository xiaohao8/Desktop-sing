# -*- coding: utf-8 -*-
"""截屏/录屏隐藏窗口的 Win32 封装。"""
import sys

from media import capture


def test_invalid_handle_never_pretends_success():
    assert capture.set_capture_hidden(0, True) is False
    assert capture.set_capture_hidden(0, False) is False
    assert capture.capture_hidden(0) == -1


def test_supported_flag_matches_platform_and_build():
    if sys.platform != "win32":
        assert capture.supported() is False
    else:
        assert capture.supported() == (sys.getwindowsversion().build >= 19041)


def test_supported_never_claims_non_windows(monkeypatch):
    monkeypatch.setattr(capture.sys, "platform", "linux")
    assert capture.supported() is False


def test_affinity_constants():
    assert capture.WDA_NONE == 0x0
    assert capture.WDA_EXCLUDEFROMCAPTURE == 0x11
