# -*- coding: utf-8 -*-
"""配置读写：损坏文件抢救 + 原子写。"""
import json
import os
import platform

from app.env import CONFIG_PATH, log


def default_profile_nickname() -> str:
    """「我的」默认昵称：优先设备名，取不到时用「本机」。"""
    try:
        name = platform.node().strip()
    except Exception:
        name = ""
    return name or "本机"


def get_profile_nickname(cfg: dict) -> str:
    """读取昵称；旧配置没有该键时返回设备名（不写回、不重置其它键）。"""
    value = str((cfg or {}).get("profile_nickname") or "").strip()
    return value or default_profile_nickname()


def _salvage_json(text: str) -> dict:
    """从半截 JSON 里尽力救回完整的键值对。

    典型损坏形态是**尾部被截断**（写一半被杀），前面的键往往完整合法。
    逐个扫描 `"key":` 片段，用 json.JSONDecoder().raw_decode 解析紧随其后的值，
    解析成功就收下；到坏掉的地方自然停下。比直接返回 {} 强得多。
    """
    out = {}
    dec = json.JSONDecoder()
    # save_config 固定 indent=2，每个键必然独占一行；按行走最省心。
    # 不能用 find('":') 在整篇里裸搜：截断点落在键名引号内部时会先匹配到
    # 键名开头的假引号（实测 15% 截断就属于这种），后面全是噪声。
    for line in text.splitlines():
        line = line.strip().rstrip(",")
        # 必须是**行内成对的**引号：键名完整才谈得上解析
        if len(line) < 4:
            continue
        q = line.find('"', 1)
        if q <= 0:
            continue
        key = line[1:q]
        rest = line[q + 1:].lstrip()
        if not rest.startswith(":"):
            continue
        rest = rest[1:].strip()
        if not rest:
            continue
        try:
            val, _end = dec.raw_decode(rest)
        except ValueError:
            continue          # 这个值被截断了，跳过；后面的行还能救
        out[key] = val
    return out



def load_config():
    """读配置。损坏不静默吞掉：留一份 .corrupt 并尽力抢救可读的键。"""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except Exception as ex:
        # 走到这里说明文件存在但解析失败（多半是上次写入中途被杀）。
        # 保留现场供排查，并尝试抢救 —— 至少别让用户白丢设置。
        salvaged = {}
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                raw = f.read()
            try:
                with open(CONFIG_PATH + ".corrupt", "w", encoding="utf-8") as cf:
                    cf.write(raw)
            except OSError:
                pass
            salvaged = _salvage_json(raw)
        except Exception:
            pass
        if salvaged:
            log("config corrupted (%s), salvaged %d keys from %s"
                % (ex, len(salvaged), CONFIG_PATH))
        else:
            log("config corrupted (%s) and nothing salvageable: %s"
                % (ex, CONFIG_PATH))
        return salvaged



def save_config(cfg: dict):
    """原子写：临时文件落盘后 os.replace 覆盖，避免半截配置毁掉用户设置。

    os.replace 在同卷内是原子操作（Windows 上走 MoveFileEx 替换语义），
    因此配置文件只会是「旧的完整内容」或「新的完整内容」，没有中间态。
    """
    tmp = "%s.tmp" % CONFIG_PATH
    try:
        d = os.path.dirname(CONFIG_PATH)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())      # 真正落盘，别只留在系统缓冲里
        os.replace(tmp, CONFIG_PATH)  # 原子替换
    except OSError:
        # 替换失败就把临时文件清掉，别留垃圾（.corrupt 保留给用户看）
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass

