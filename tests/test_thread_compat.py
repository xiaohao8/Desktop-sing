# -*- coding: utf-8 -*-
"""app.env.to_thread：低于 3.9 的解释器/打包环境里没有 asyncio.to_thread。

回归用：2026-12-02 用 python 3.8.6 打的包里 `_fetch_cover_url` 每次都抛
AttributeError，封面静默抓不到。这里锁住退化路径行为一致。
"""
import asyncio

from app import env


def test_to_thread_runs_callable():
    async def main():
        return await env.to_thread(lambda a, b: a + b, 3, 4)

    assert asyncio.run(main()) == 7


def test_to_thread_falls_back_when_missing(monkeypatch):
    monkeypatch.delattr(asyncio, "to_thread", raising=False)

    async def main():
        return await env.to_thread(lambda x: x * 2, 21)

    assert asyncio.run(main()) == 42


def test_to_thread_propagates_exception(monkeypatch):
    monkeypatch.delattr(asyncio, "to_thread", raising=False)

    def boom():
        raise ValueError("boom")

    async def main():
        try:
            await env.to_thread(boom)
        except ValueError as exc:
            return str(exc)
        return "no-raise"

    assert asyncio.run(main()) == "boom"
