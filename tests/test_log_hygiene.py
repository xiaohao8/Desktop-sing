# -*- coding: utf-8 -*-
"""日志卫生：自检/冒烟不写用户日志，生产日志有大小上限（2026-12-02）

用户日志曾被自检噪声灌到 7.3MB / 七万多行（`测试歌曲 - 测试歌手`、
`字体镜像失败 t.ttf` 各上千次），真出问题时翻不到自己的记录。
"""
import os

from app import env


def test_log_path_honours_override(tmp_path, monkeypatch):
    target = tmp_path / "custom.log"
    monkeypatch.setenv("DS_LOG_FILE", str(target))
    env.log("hello")
    # 日志改成「入队即返回、写盘交给 log-writer 线程」后，断言前要先等落盘
    assert env.flush_log(2.0) is True
    assert target.exists()
    assert "hello" in target.read_text(encoding="utf-8")


def test_log_rotates_at_limit(tmp_path, monkeypatch):
    target = tmp_path / "prod.log"
    monkeypatch.setenv("DS_LOG_FILE", str(target))
    target.write_text("x" * 2048, encoding="utf-8")
    assert env._rotate_if_needed(str(target), limit=1024) is True
    assert not target.exists()
    assert (tmp_path / "prod.log.1").exists()
    # 没到上限就不动
    target.write_text("small", encoding="utf-8")
    assert env._rotate_if_needed(str(target), limit=1024) is False
    assert target.exists()


def test_log_path_default_is_user_log(monkeypatch):
    monkeypatch.delenv("DS_LOG_FILE", raising=False)
    assert env.log_path() == os.path.join(env.CFG_DIR, "desktop-lyrics.log")
