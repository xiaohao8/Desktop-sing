# -*- coding: utf-8 -*-
"""既有离线测试脚本的 pytest 收编。

脚本本身保持独立可执行；这里用子进程统一入口、统一离屏环境，
避免 pytest 进程被 Qt 全局状态污染。耗时脚本标记 slow。
"""
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYTHON = sys.executable

FAST_SCRIPTS = [
    "_test_is_info_line.py",
    "_test_wheel_guard.py",
    "_test_i18n.py",
    "_test_theme.py",
    "_test_app_framework.py",
    # 两个审计脚本已归到 attic/audit/（根目录清场），脚本内部按 __file__ 反推
    # 仓库根，挪进子目录会把 BASE 算错 —— 所以只在确需复核时手工跑。
    # "attic/audit/_audit_redos.py",
    # "attic/audit/_audit_settings_panel.py",
]
SLOW_SCRIPTS = [
    "_test_player_ui.py",
    "smoke_test.py",
    "_test_audio_bridge.py",
]


def _run(script):
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    proc = subprocess.run(
        [PYTHON, script], cwd=ROOT, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        timeout=900,
    )
    output = proc.stdout.decode("utf-8", errors="replace")
    assert proc.returncode == 0, "%s 失败:\n%s" % (script, output[-4000:])
    return output


@pytest.mark.parametrize("script", FAST_SCRIPTS)
def test_fast_script(script):
    _run(script)


@pytest.mark.slow
@pytest.mark.parametrize("script", SLOW_SCRIPTS)
def test_slow_script(script):
    _run(script)
