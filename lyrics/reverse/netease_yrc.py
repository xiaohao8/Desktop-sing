"""网易云 eapi 逐字/行级歌词（YRC）取词。

⚠️ 构建门控：这是**逆向私有接口**（游客登录 + eapi 签名 + AES 自解密）。
**商店版（MSIX）必须禁用**——`is_enabled()` 在非商店版且 config 打开 `reverse_yrc`
时才返回 True；商店版构建里 `STORE_BUILD=True`，本模块整体不生效。

只实现公开的协议事实（AES-ECB 密钥、签名拼接格式、字段名），不复制 GPL 源码。
真机已验证：游客登录 code=200、`/eapi/song/lyric/v1` 返回 yrc/tlyric（2026-12-01）。
"""
import base64
import binascii
import hashlib
import json
import os
import random
import secrets
import string
import sys
import time
import urllib.request

from app.env import log

APPVER = "3.1.3.203419"
_AES_KEY = b"e82ckenh8dichen8"
_UA = ("Mozilla/5.0 (Windows NT 10.0; WOW64) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Safari/537.36 Chrome/91.0.4472.164 NeteaseMusicDesktop/" + APPVER)

STORE_BUILD = False      # 打包商店版时构建脚本置 True，本模块随之禁用


def is_enabled(cfg) -> bool:
    """逆向取词默认关：它给主取词链路加网络往返与新失败面，必须显式开启。
    非商店版在 config 里写 "reverse_yrc": 1 才启用；商店版恒 False。
    """
    if STORE_BUILD:
        return False
    try:
        return bool(int(cfg.get("reverse_yrc", 0)))
    except (TypeError, ValueError):
        return False


# --------------------------- eapi 加解密（纯函数，可单测） -------------------

def _pad(b: bytes) -> bytes:
    n = 16 - len(b) % 16
    return b + bytes([n]) * n


def _unpad(b: bytes) -> bytes:
    return b[:-b[-1]] if b else b


def eapi_encrypt(path: bytes, params: dict) -> str:
    """返回请求 body 字符串 `params=HEX`。path 用 `/api/...` 形式（eapi→api）。"""
    from Crypto.Cipher import AES
    pb = json.dumps(params, separators=(",", ":")).encode("utf-8")
    sign = hashlib.md5(b"nobody" + path + b"use" + pb + b"md5forencrypt").hexdigest()
    src = path + b"-36cd479b6b5-" + pb + b"-36cd479b6b5-" + sign.encode("ascii")
    enc = AES.new(_AES_KEY, AES.MODE_ECB).encrypt(_pad(src))
    return "params=" + binascii.hexlify(enc).upper().decode("ascii")


def eapi_decrypt(raw: bytes) -> dict:
    from Crypto.Cipher import AES
    out = _unpad(AES.new(_AES_KEY, AES.MODE_ECB).decrypt(raw))
    return json.loads(out.decode("utf-8", "ignore"))


def anonimous_username(device_id: str) -> str:
    k = "3go8&$8*3*3h0k(2)2"
    x = "".join(chr(ord(c) ^ ord(k[i % len(k)])) for i, c in enumerate(device_id))
    d = base64.b64encode(hashlib.md5(x.encode("utf-8")).digest()).decode("ascii")
    return base64.b64encode(("%s %s" % (device_id, d)).encode("utf-8")).decode("ascii")


def params_header(cookies: dict) -> str:
    return json.dumps({"clientSign": cookies.get("clientSign", ""),
                       "os": "pc", "appver": APPVER,
                       "deviceId": cookies.get("deviceId", ""),
                       "requestId": 0, "osver": cookies.get("osver", "")},
                      ensure_ascii=False, separators=(",", ":"))


# ------------------------------ YRC 解析（纯函数） ----------------------------

def parse_yrc(yrc: str):
    """YRC 文本 → (lines=[[秒,文本]], words={行号:[[起秒,时长秒,词]]}, trans 无)。

    行：`{"t":ms,"c":[{"tx":"..","cw":[{"t":[起,长],"w":"字"}]}]}`。
    有 cw 才产出逐字；只有 tx 时退化为行级（words 空）。
    """
    lines, words = [], {}
    for ln in (yrc or "").splitlines():
        ln = ln.strip()
        if not ln.startswith("{"):
            continue
        try:
            obj = json.loads(ln)
        except ValueError:
            continue
        t = float(obj.get("t", 0)) / 1000.0
        chunks = obj.get("c") or []
        text = "".join(str(ch.get("tx", "")) for ch in chunks)
        if not text.strip():
            continue
        idx = len(lines)
        lines.append([t, text])
        wlist = []
        for ch in chunks:
            for cw in (ch.get("cw") or []):
                tw = cw.get("t") or [0, 0]
                try:
                    start = float(tw[0]) / 1000.0
                    dur = float(tw[1]) / 1000.0 if len(tw) > 1 else 0.0
                except (TypeError, ValueError, IndexError):
                    continue
                wlist.append([round(t + start, 3), round(dur, 3), str(cw.get("w", ""))])
        if wlist:
            words[idx] = wlist
    return lines, words


# ------------------------------ 网络（仅非商店启用） --------------------------

def _cookie_path() -> str:
    base = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Desktop-sing")
    return os.path.join(base, "ne_guest.json")


def _post(path: str, params: dict, cookies: dict):
    enc = eapi_encrypt(path.replace("eapi", "api").encode("ascii"), params).encode("ascii")
    cookie_str = "; ".join("%s=%s" % (k, v) for k, v in cookies.items() if v)
    req = urllib.request.Request("https://interface.music.163.com" + path, data=enc,
                                 method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded", "Cookie": cookie_str,
        "Origin": "orpheus://orpheus", "Referer": "https://music.163.com/",
        "User-Agent": _UA})
    resp = urllib.request.urlopen(req, timeout=12)
    body = resp.read()
    got = {}
    for c in (resp.headers.get_all("Set-Cookie") or []):
        kv = c.split(";")[0]
        if "=" in kv:
            k, v = kv.split("=", 1)
            got[k] = v
    return eapi_decrypt(body), got


def _guest_login() -> dict:
    """游客登录拿 cookies，落盘缓存（约 10 天）。失败返回 {}。"""
    cp = _cookie_path()
    try:
        d = json.load(open(cp, encoding="utf-8"))
        if d.get("expire", 0) > time.time() and d.get("cookies"):
            return d["cookies"]
    except (OSError, ValueError):
        pass
    device_id = secrets.token_hex(16).upper()
    mac = ":".join("%02X" % secrets.randbelow(255) for _ in range(6))
    rstr = "".join(secrets.choice(string.ascii_uppercase) for _ in range(8))
    pre = {"os": "pc", "deviceId": device_id,
           "osver": "Microsoft-Windows-10--build-%d00-64bit" % random.randint(200, 300),
           "clientSign": "%s@@@%s@@@@@@%s" % (mac, rstr, secrets.token_hex(32)),
           "channel": "netease", "mode": "MS-iCraft B760M WIFI", "appver": APPVER}
    p = {"username": anonimous_username(device_id), "e_r": True, "header": params_header(pre)}
    try:
        data, got = _post("/eapi/register/anonimous", p, pre)
    except Exception:
        log("网易游客登录失败:\n" + __import__("traceback").format_exc())
        return {}
    if data.get("code") != 200:
        return {}
    cookies = dict(pre)
    cookies.update({k: v for k, v in got.items() if v})
    cookies.setdefault("WEVNSM", "1.0.0")
    try:
        os.makedirs(os.path.dirname(cp), exist_ok=True)
        json.dump({"cookies": cookies, "expire": time.time() + 864000},
                  open(cp, "w", encoding="utf-8"))
    except OSError:
        pass
    return cookies


def fetch(song_id) -> dict:
    """返回 {yrc,lrc,tlyric,romalrc}（字符串）；失败返回 {}。仅非商店调用。"""
    cookies = _guest_login()
    if not cookies:
        return {}
    p = {"id": int(song_id), "lv": "-1", "tv": "-1", "rv": "-1", "yv": "-1",
         "e_r": True, "header": params_header(cookies)}
    try:
        data, _ = _post("/eapi/song/lyric/v1", p, cookies)
    except Exception:
        return {}
    if data.get("code") != 200:
        return {}
    return {k: ((data.get(v) or {}).get("lyric") or "")
            for k, v in (("yrc", "yrc"), ("lrc", "lrc"),
                         ("tlyric", "tlyric"), ("romalrc", "romalrc"))}
