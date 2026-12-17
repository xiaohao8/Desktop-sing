# -*- coding: utf-8 -*-
"""歌单网络栈：公开歌单抓取、平台解析与 M3U 解析（纯函数，不依赖 Qt/UI）。

从 lyrics_view.py 拆出：视图层只负责「拿到数据怎么画」。
"""
from __future__ import annotations

import hashlib
import http.client

import ipaddress
import json
import os
import re
import socket
import ssl
import time
import urllib.parse


def parse_playlist_url(url: str):
    """解析歌单 URL（视图层不再直接 import urllib）。"""
    return urllib.parse.urlparse((url or "").strip())


def _playlist_public_addresses(host: str) -> list[tuple[str, int]]:
    """Resolve every A/AAAA record and reject any non-public address."""
    host = (host or "").strip().strip("[]").lower()
    if not host or host in {"localhost", "ip6-localhost", "ip6-loopback"}:
        return []
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return []
    if not infos:
        return []
    addresses = []
    for info in infos:
        if info[0] not in (socket.AF_INET, socket.AF_INET6):
            continue
        try:
            address = ipaddress.ip_address(info[4][0])
        except ValueError:
            return []
        # 公网单播才放行：is_global 已排除 loopback/link-local/private/
        # CGNAT(100.64.0.0/10)/保留段；多播单独再拦一次。
        if not address.is_global or address.is_multicast:
            return []
        if (info[4][0], info[0]) not in addresses:
            addresses.append((info[4][0], info[0]))
    return addresses


def _playlist_host_is_public(host: str) -> bool:
    """Return whether all resolved records are public HTTP(S) targets."""
    return bool(_playlist_public_addresses(host))


def _safe_playlist_url(url: str) -> urllib.parse.ParseResult:
    parsed = urllib.parse.urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("unsupported-playlist-url")
    if _playlist_is_platform_url(parsed.hostname):
        raise ValueError("platform-playlist-url")
    if not _playlist_host_is_public(parsed.hostname):
        raise ValueError("private-playlist-host")
    return parsed


def _playlist_is_platform_url(host: str) -> bool:
    host = (host or "").strip().strip("[]").lower()
    platform_hosts = {
        "163cn.tv", "b23.tv", "bilibili.com", "deezer.com", "h5.nf.migu.cn",
        "joox.com", "kkbox.com", "kugou.com", "kuwo.cn", "music.163.com",
        "music.apple.com", "music.migu.cn", "music.youtube.com",
        "open.spotify.com", "soundcloud.com", "tidal.com", "y.qq.com",
    }
    return any(host == item or host.endswith("." + item)
               for item in platform_hosts)


_QQ_PLAYLIST_HOSTS = (
    "y.qq.com", "i.y.qq.com", "c.y.qq.com", "u.y.qq.com", "c6.y.qq.com",
)
# Public playlist protocol references (metadata endpoints only):
# - NetEase: api-enhanced (MIT), /api/v6/playlist/detail
# - Kugou: MakcRe/KuGouMusicApi (MIT), gateway signature + pubsongs v2
# - Kuwo: kuwoMusicApi (Apache-2.0), m.kuwo.cn newh5app wapi
# - Migu: MiguMusicApi (protocol reference), MIGUM3.0 playlist songs
_NETEASE_PLAYLIST_HOSTS = (
    "music.163.com", "y.music.163.com", "163cn.tv",
)
_KUGOU_PLAYLIST_HOSTS = ("kugou.com",)
_KUWO_PLAYLIST_HOSTS = ("kuwo.cn",)
_MIGU_PLAYLIST_HOSTS = ("music.migu.cn", "h5.nf.migu.cn")
_MIGU_API_HOSTS = ("app.c.nf.migu.cn",)
_KUGOU_MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
    "Mobile/15E148 Safari/604.1"
)
_KUGOU_APP_ID = 1005
_KUGOU_CLIENT_VERSION = 20489
_KUGOU_SIGN_SALT = "OIlwieks28dk2k092lksi2UIkp"
_KUGOU_MID = os.urandom(16).hex()
_KUGOU_ANDROID_UA = "Android15-1070-11083-46-0-DiscoveryDRADProtocol-wifi"
_PLAYLIST_URL_RE = re.compile(
    r"https?://[^\s<>\"'，。！？、；：（）【】《》]+", re.IGNORECASE)


def _host_matches(host: str, suffixes: tuple[str, ...]) -> bool:
    host = (host or "").strip().strip("[]").lower()
    return any(host == item or host.endswith("." + item)
               for item in suffixes)


def _qq_playlist_host(host: str) -> bool:
    """Only official QQ Music share/API hosts may be fetched."""
    return _host_matches(host, _QQ_PLAYLIST_HOSTS)


def _netease_playlist_host(host: str) -> bool:
    return _host_matches(host, _NETEASE_PLAYLIST_HOSTS)


def _kugou_playlist_host(host: str) -> bool:
    return _host_matches(host, _KUGOU_PLAYLIST_HOSTS)


def _kuwo_playlist_host(host: str) -> bool:
    return _host_matches(host, _KUWO_PLAYLIST_HOSTS)


def _migu_playlist_host(host: str) -> bool:
    return _host_matches(host, _MIGU_PLAYLIST_HOSTS)


def _migu_api_host(host: str) -> bool:
    return _host_matches(host, _MIGU_API_HOSTS)


def _playlist_platform_kind(host: str) -> str:
    """Return the supported platform id for a share host, else ''."""
    if _qq_playlist_host(host):
        return "qq"
    if _netease_playlist_host(host):
        return "netease"
    if _kugou_playlist_host(host):
        return "kugou"
    if _kuwo_playlist_host(host):
        return "kuwo"
    if _migu_playlist_host(host):
        return "migu"
    return ""


def _extract_playlist_url(text: str) -> str:
    """Return the first URL in a share message, preferring a platform link.

    QQ Music's mobile share sheet copies a sentence, not a bare URL.  M3U
    links may also arrive with surrounding text, so both paths use this.
    """
    urls = _PLAYLIST_URL_RE.findall(text or "")
    if not urls:
        return ""
    for candidate in urls:
        host = urllib.parse.urlparse(candidate).hostname or ""
        if _playlist_platform_kind(host):
            return candidate.rstrip(".,;:!?)]}>\"'，。！？、；：）】》")
    return urls[0].rstrip(".,;:!?)]}>\"'，。！？、；：）】》")


def _playlist_query(url: str) -> tuple[urllib.parse.ParseResult, dict]:
    parsed = urllib.parse.urlparse((url or "").strip())
    query = dict(urllib.parse.parse_qs(
        parsed.query, keep_blank_values=False))
    fragment = parsed.fragment or ""
    if "?" in fragment:
        query.update(urllib.parse.parse_qs(
            fragment.split("?", 1)[1], keep_blank_values=False))
    return parsed, query


def _playlist_numeric_query_id(query: dict,
                               keys: tuple[str, ...]) -> str:
    for key in keys:
        for value in query.get(key, []):
            value = str(value).strip()
            if value.isdigit() and len(value) >= 3:
                return value
    return ""


def _netease_playlist_id_in_url(url: str) -> str:
    parsed, query = _playlist_query(url)
    playlist_id = _playlist_numeric_query_id(
        query, ("id", "playlistId", "playlist_id"))
    if playlist_id:
        return playlist_id
    match = re.search(r"/playlist(?:/detail)?/(\d{3,})",
                      parsed.path, re.IGNORECASE)
    return match.group(1) if match else ""


def _kugou_playlist_id_in_url(url: str) -> str:
    parsed, query = _playlist_query(url)
    if re.search(r"(?:special|plist|playlist|share)|\d{3,}",
                 parsed.path, re.IGNORECASE):
        playlist_id = _playlist_numeric_query_id(
            query, ("id", "specialid", "specialId"))
        if playlist_id:
            return playlist_id
    playlist_id = _playlist_numeric_query_id(
        query, ("specialid", "specialId"))
    if playlist_id:
        return playlist_id
    match = re.search(
        r"/(?:special/single|plist/list)/(\d{3,})",
        parsed.path, re.IGNORECASE)
    return match.group(1) if match else ""


def _kugou_global_id_in_url(url: str) -> str:
    _parsed, query = _playlist_query(url)
    for key in ("global_collection_id", "global_specialid"):
        for value in query.get(key, []):
            value = str(value).strip()
            if value.startswith("collection_"):
                return value
    return ""


def _kuwo_playlist_id_in_url(url: str) -> str:
    parsed, query = _playlist_query(url)
    playlist_id = _playlist_numeric_query_id(
        query, ("pid", "id", "playlistId"))
    if playlist_id:
        return playlist_id
    match = re.search(r"/(?:playlist_detail|playlist)/(\d{3,})",
                      parsed.path, re.IGNORECASE)
    return match.group(1) if match else ""


def _migu_playlist_id_in_url(url: str) -> str:
    parsed, query = _playlist_query(url)
    playlist_id = _playlist_numeric_query_id(
        query, ("playlistId", "id", "pid"))
    if playlist_id:
        return playlist_id
    match = re.search(r"/playlist/(\d{3,})", parsed.path, re.IGNORECASE)
    if match:
        return match.group(1)
    segment = parsed.path.rstrip("/").split("/")[-1]
    if segment.isdigit() and len(segment) >= 3:
        return segment
    return ""


def _qq_playlist_id_in_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url or "")
    query = {key.lower(): values
             for key, values in urllib.parse.parse_qs(parsed.query).items()}
    id_keys = ("disstid", "playlistid", "playlist_id")
    if re.search(r"(?:taoge|playlist|share)", parsed.path, re.IGNORECASE):
        id_keys = ("id",) + id_keys
    for key in id_keys:
        for value in query.get(key, []):
            value = str(value).strip()
            if value.isdigit() and len(value) >= 5:
                return value
    match = re.search(
        r"/(?:playlist|playlistdetail|taoge)/(\d{5,})(?:/|$)",
        parsed.path, re.IGNORECASE)
    if match:
        return match.group(1)
    return ""


def _qq_request_once(url: str, *, headers: dict,
                     timeout: float = 10.0,
                     max_bytes: int = 2 * 1024 * 1024
                     ) -> tuple[int, str | None, bytes]:
    """One pinned request to an official QQ Music host."""
    parsed = urllib.parse.urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("qq-playlist-host")
    if not _qq_playlist_host(parsed.hostname):
        raise ValueError("qq-playlist-host")
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    pinned_addresses = _playlist_public_addresses(host)
    if not pinned_addresses:
        raise ValueError("qq-playlist-host")
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    last_error = None
    for address, _family in pinned_addresses:
        try:
            return _playlist_request_once(
                parsed.scheme, host, port, path, timeout, address,
                max_bytes, headers=headers)
        except (OSError, http.client.HTTPException) as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    raise ValueError("qq-playlist-host")


def _qq_follow(url: str, *, headers: dict, max_bytes: int = 2 * 1024 * 1024,
               max_redirects: int = 5) -> tuple[str, bytes]:
    """Follow QQ-host-only redirects and return the final URL and body."""
    current = (url or "").strip()
    seen = set()
    for _ in range(max_redirects + 1):
        if current in seen:
            raise ValueError("qq-playlist-id")
        seen.add(current)
        status, location, data = _qq_request_once(
            current, headers=headers, max_bytes=max_bytes)
        if status in (301, 302, 303, 307, 308):
            if not location:
                raise ValueError("qq-playlist-id")
            current = urllib.parse.urljoin(current, location)
            continue
        if status != 200:
            raise ValueError("qq-playlist-api")
        if len(data) > max_bytes:
            raise ValueError("playlist-too-large")
        return current, data
    raise ValueError("qq-playlist-api")


def _qq_playlist_id_from_url(url: str) -> str:
    """Extract a playlist id, resolving c6.y.qq.com short shares if needed."""
    parsed = urllib.parse.urlparse((url or "").strip())
    if not _qq_playlist_host(parsed.hostname):
        raise ValueError("qq-playlist-host")
    playlist_id = _qq_playlist_id_in_url(url)
    if playlist_id:
        return playlist_id
    final_url, _ = _qq_follow(
        url,
        headers={"Accept": "text/html,application/xhtml+xml,*/*",
                 "Referer": "https://y.qq.com/"},
        max_bytes=256 * 1024)
    playlist_id = _qq_playlist_id_in_url(final_url)
    if playlist_id:
        return playlist_id
    raise ValueError("qq-playlist-id")


def _parse_qq_playlist_payload(payload) -> list[dict]:
    """Map QQ Music's public playlist JSON to the local track contract."""
    if not isinstance(payload, dict):
        raise ValueError("qq-playlist-api")
    code = payload.get("code")
    subcode = payload.get("subcode")
    if str(code) != "0" or (subcode is not None and str(subcode) != "0"):
        raise ValueError("qq-playlist-api")
    cdlist = payload.get("cdlist") or []
    if not cdlist or not isinstance(cdlist[0], dict):
        raise ValueError("qq-playlist-empty")
    playlist = cdlist[0]
    songs = playlist.get("songlist") or []
    if not isinstance(songs, list):
        raise ValueError("qq-playlist-api")
    try:
        total = int(playlist.get("total_song_num") or 0)
    except (TypeError, ValueError):
        total = 0
    if total > _MAX_PLAYLIST_TRACKS:
        raise ValueError("playlist-too-many-tracks")
    tracks = []
    seen = set()
    for index, song in enumerate(songs):
        if not isinstance(song, dict):
            continue
        title = str(song.get("songname") or song.get("title") or "").strip()
        if not title:
            continue
        artist = " / ".join(
            str(singer.get("name") or "").strip()
            for singer in (song.get("singer") or [])
            if isinstance(singer, dict) and str(singer.get("name") or "").strip())
        try:
            duration = max(0.0, float(song.get("interval") or 0.0))
        except (TypeError, ValueError):
            duration = 0.0
        key = (title.casefold(), artist.casefold())
        if key in seen:
            continue
        seen.add(key)
        songmid = str(song.get("songmid") or "").strip()
        tracks.append({
            "title": title,
            "artist": artist,
            "duration": duration,
            "album": str(song.get("albumname") or "").strip(),
            "source": "qqmusic:%s" % (songmid or "%s:%d" % (
                playlist.get("disstid") or "", index)),
        })
    if not tracks:
        raise ValueError("qq-playlist-empty")
    return tracks


def _fetch_qq_playlist_tracks(url: str) -> list[dict]:
    """Read a public QQ Music playlist's metadata; never fetch audio."""
    playlist_id = _qq_playlist_id_from_url(url)
    api = (
        "https://c.y.qq.com/qzone/fcg-bin/fcg_ucc_getcdinfo_byids_cp.fcg?"
        "type=1&json=1&utf8=1&onlysong=0&disstid=%s&format=json&g_tk=5381&"
        "loginUin=0&hostUin=0&inCharset=utf8&outCharset=utf-8&notice=0&"
        "platform=yqq.json&needNewCode=0"
    ) % urllib.parse.quote(playlist_id, safe="")
    _, data = _qq_follow(
        api,
        headers={"Accept": "application/json,text/plain,*/*",
                 "Referer": "https://y.qq.com/"},
    )
    try:
        payload = json.loads(_decode_playlist(data))
    except (TypeError, ValueError):
        raise ValueError("qq-playlist-api") from None
    return _parse_qq_playlist_payload(payload)


def _platform_request_once(url: str, *, host_check, headers: dict,
                           timeout: float = 10.0,
                           max_bytes: int = 2 * 1024 * 1024
                           ) -> tuple[int, str | None, bytes]:
    """One pinned request to an allowlisted music-platform host."""
    parsed = urllib.parse.urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("platform-playlist-host")
    if not host_check(parsed.hostname):
        raise ValueError("platform-playlist-host")
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    pinned_addresses = _playlist_public_addresses(host)
    if not pinned_addresses:
        raise ValueError("platform-playlist-host")
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    last_error = None
    for address, _family in pinned_addresses:
        try:
            return _playlist_request_once(
                parsed.scheme, host, port, path, timeout, address,
                max_bytes, headers=headers)
        except (OSError, http.client.HTTPException) as exc:
            last_error = exc
    if last_error is not None:
        raise ValueError("platform-playlist-api") from last_error
    raise ValueError("platform-playlist-host")


def _platform_follow(url: str, *, host_check, headers: dict,
                     max_bytes: int = 2 * 1024 * 1024,
                     max_redirects: int = 5) -> tuple[str, bytes]:
    """Follow redirects only inside one platform's host allowlist."""
    current = (url or "").strip()
    seen = set()
    for _ in range(max_redirects + 1):
        if current in seen:
            raise ValueError("platform-playlist-api")
        seen.add(current)
        status, location, data = _platform_request_once(
            current, host_check=host_check, headers=headers,
            max_bytes=max_bytes)
        if status in (301, 302, 303, 307, 308):
            if not location:
                raise ValueError("platform-playlist-api")
            current = urllib.parse.urljoin(current, location)
            continue
        if status != 200:
            raise ValueError("platform-playlist-api")
        if len(data) > max_bytes:
            raise ValueError("playlist-too-large")
        return current, data
    raise ValueError("platform-playlist-api")


def _platform_playlist_id_from_url(
        url: str, *, host_check, id_func, headers: dict,
        patterns: tuple[str, ...] = (),
        max_bytes: int = 512 * 1024) -> str:
    """Extract an id, following share redirects inside the platform."""
    parsed = urllib.parse.urlparse((url or "").strip())
    if not host_check(parsed.hostname):
        raise ValueError("platform-playlist-host")
    playlist_id = id_func(url)
    if playlist_id:
        return playlist_id
    final_url, data = _platform_follow(
        url, host_check=host_check, headers=headers, max_bytes=max_bytes)
    playlist_id = id_func(final_url)
    if playlist_id:
        return playlist_id
    text = _decode_playlist(data)
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group(1)
    raise ValueError("platform-playlist-id")


def _parse_netease_playlist_payload(payload) -> list[dict]:
    """Map NetEase Cloud Music's public playlist JSON to local tracks."""
    if not isinstance(payload, dict) or str(payload.get("code")) != "200":
        raise ValueError("platform-playlist-api")
    playlist = payload.get("playlist")
    if not isinstance(playlist, dict):
        raise ValueError("platform-playlist-api")
    try:
        total = int(playlist.get("trackCount") or 0)
    except (TypeError, ValueError):
        total = 0
    if total > _MAX_PLAYLIST_TRACKS:
        raise ValueError("playlist-too-many-tracks")
    songs = playlist.get("tracks") or []
    if not isinstance(songs, list):
        raise ValueError("platform-playlist-api")
    tracks = []
    seen = set()
    for song in songs:
        if not isinstance(song, dict):
            continue
        title = str(song.get("name") or "").strip()
        if not title:
            continue
        artists = song.get("ar") or song.get("artists") or []
        artist = " / ".join(
            str(item.get("name") or "").strip()
            for item in artists
            if isinstance(item, dict) and str(item.get("name") or "").strip())
        album = song.get("al") or song.get("album") or {}
        album_name = str(
            album.get("name") if isinstance(album, dict) else "").strip()
        raw_duration = song.get("dt")
        if raw_duration is None:
            raw_duration = song.get("duration") or 0
        try:
            duration = max(0.0, float(raw_duration) / 1000.0)
        except (TypeError, ValueError):
            duration = 0.0
        key = (title.casefold(), artist.casefold())
        if key in seen:
            continue
        seen.add(key)
        tracks.append({
            "title": title,
            "artist": artist,
            "duration": duration,
            "album": album_name,
            "source": "netease:%s" % (song.get("id") or ""),
        })
    if not tracks:
        raise ValueError("platform-playlist-empty")
    return tracks


def _fetch_netease_playlist_tracks(url: str) -> list[dict]:
    """Read a public NetEase playlist's metadata; never fetch audio."""
    headers = {"Accept": "application/json,text/html,*/*",
               "Referer": "https://music.163.com/"}
    playlist_id = _platform_playlist_id_from_url(
        url, host_check=_netease_playlist_host,
        id_func=_netease_playlist_id_in_url, headers=headers,
        patterns=(r"[?&]id=(\d{3,})",
                  r"playlistId[\"']?\s*[:=]\s*[\"']?(\d{3,})"))
    api = (
        "https://music.163.com/api/v6/playlist/detail?id=%s&n=1000"
        % urllib.parse.quote(playlist_id, safe="")
    )
    _, data = _platform_follow(
        api, host_check=_netease_playlist_host,
        headers={"Accept": "application/json,text/plain,*/*",
                 "Referer": "https://music.163.com/"},
        max_bytes=6 * 1024 * 1024)
    try:
        payload = json.loads(_decode_playlist(data))
    except (TypeError, ValueError):
        raise ValueError("platform-playlist-api") from None
    return _parse_netease_playlist_payload(payload)


def _kugou_signature(params: dict) -> str:
    """Kugou Android query signature.

    Scheme documented by MakcRe/KuGouMusicApi (MIT):
    MD5(salt + sorted key=value pairs + body + salt).
    """
    parts = []
    for key in sorted(params):
        value = params[key]
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False,
                               separators=(",", ":"))
        parts.append("%s=%s" % (key, value))
    body = "".join(parts)
    return hashlib.md5(
        (_KUGOU_SIGN_SALT + body + _KUGOU_SIGN_SALT).encode("utf-8")
    ).hexdigest()


def _kugou_api_payload(params: dict) -> dict:
    query = {
        "area_code": 1,
        "plat": 1,
        "type": 1,
        "mode": 1,
        "personal_switch": 1,
        "extend_fields": "abtags,hot_cmt,popularization",
        "pagesize": 100,
        "dfid": "-",
        "uuid": "-",
        "appid": _KUGOU_APP_ID,
        "clientver": _KUGOU_CLIENT_VERSION,
        "clienttime": int(time.time()),
        "mid": _KUGOU_MID,
    }
    query.update(params)
    query["signature"] = _kugou_signature(query)
    api = (
        "https://gateway.kugou.com/pubsongs/v2/"
        "get_other_list_file_nofilt?"
        + urllib.parse.urlencode(query)
    )
    _, data = _platform_follow(
        api, host_check=_kugou_playlist_host,
        headers={
            "Accept": "application/json",
            "User-Agent": _KUGOU_ANDROID_UA,
            "dfid": "-",
            "clienttime": str(query["clienttime"]),
            "mid": _KUGOU_MID,
            "kg-rc": "1",
            "kg-thash": "5d816a0",
            "kg-rec": "1",
            "kg-rf": "B9EDA08A64250DEFFBCADDEE00F8F25F",
        },
        max_bytes=6 * 1024 * 1024)
    try:
        payload = json.loads(_decode_playlist(data))
    except (TypeError, ValueError):
        raise ValueError("platform-playlist-api") from None
    if int(payload.get("error_code") or 0) != 0:
        raise ValueError("platform-playlist-api")
    return payload


def _kugou_playlist_global_id(url: str) -> str:
    global_id = _kugou_global_id_in_url(url)
    if global_id:
        return global_id
    headers = {"Accept": "application/json,text/html,*/*",
               "Referer": "https://m.kugou.com/",
               "User-Agent": _KUGOU_MOBILE_UA}
    special_id = _platform_playlist_id_from_url(
        url, host_check=_kugou_playlist_host,
        id_func=_kugou_playlist_id_in_url, headers=headers,
        patterns=(r'"specialid"\s*:\s*"?(\d{3,})',
                  r"specialid\s*[:=]\s*['\"]?(\d{3,})"),
        max_bytes=1024 * 1024)
    api = ("https://m.kugou.com/plist/list/%s?json=true"
           % urllib.parse.quote(special_id, safe=""))
    _, data = _platform_follow(
        api, host_check=_kugou_playlist_host, headers=headers,
        max_bytes=1024 * 1024)
    try:
        payload = json.loads(_decode_playlist(data))
        info = (payload.get("info") or {}).get("list") or {}
        global_id = (info.get("global_specialid")
                     or info.get("global_collection_id"))
    except (AttributeError, TypeError, ValueError):
        global_id = ""
    if not global_id:
        raise ValueError("platform-playlist-id")
    return str(global_id)


def _fetch_kugou_playlist_tracks(url: str) -> list[dict]:
    """Read a public Kugou playlist's metadata; never fetch audio."""
    global_id = _kugou_playlist_global_id(url)
    tracks = []
    seen = set()
    begin = 0
    while begin < _MAX_PLAYLIST_TRACKS:
        payload = _kugou_api_payload({
            "begin_idx": begin,
            "global_collection_id": global_id,
        })
        block = payload.get("data") or {}
        try:
            total = int(block.get("count") or 0)
        except (TypeError, ValueError):
            total = 0
        if total > _MAX_PLAYLIST_TRACKS:
            raise ValueError("playlist-too-many-tracks")
        songs = block.get("songs") or []
        if not isinstance(songs, list) or not songs:
            break
        for song in songs:
            if not isinstance(song, dict):
                continue
            name = str(song.get("name") or "").strip()
            title = name
            if " - " in name:
                title = name.split(" - ", 1)[1].strip()
            if not title:
                title = str(song.get("filename") or "").strip()
            if not title:
                continue
            artist = " / ".join(
                str(item.get("name") or "").strip()
                for item in (song.get("singerinfo") or [])
                if isinstance(item, dict)
                and str(item.get("name") or "").strip())
            if not artist and " - " in name:
                artist = name.split(" - ", 1)[0].strip()
            album = song.get("albuminfo") or {}
            album_name = str(
                album.get("name") if isinstance(album, dict) else "").strip()
            raw_duration = (song.get("timelen")
                            or song.get("timelength") or 0)
            try:
                duration = max(0.0, float(raw_duration) / 1000.0)
            except (TypeError, ValueError):
                duration = 0.0
            key = (title.casefold(), artist.casefold())
            if key in seen:
                continue
            seen.add(key)
            tracks.append({
                "title": title,
                "artist": artist,
                "duration": duration,
                "album": album_name,
                "source": "kugou:%s" % (
                    song.get("hash") or song.get("audio_id") or ""),
            })
        begin += len(songs)
        if total and len(tracks) >= total:
            break
        if len(songs) < 100:
            break
    if not tracks:
        raise ValueError("platform-playlist-empty")
    return tracks


def _fetch_kuwo_playlist_tracks(url: str) -> list[dict]:
    """Read a public Kuwo playlist's metadata; never fetch audio."""
    headers = {"Accept": "application/json,text/html,*/*",
               "Referer": "https://www.kuwo.cn/"}
    playlist_id = _platform_playlist_id_from_url(
        url, host_check=_kuwo_playlist_host,
        id_func=_kuwo_playlist_id_in_url, headers=headers,
        patterns=(r"playlist_detail/(\d{3,})",
                  r"[\"']id[\"']\s*:\s*(\d{3,})"))
    tracks = []
    seen = set()
    total = 0
    page = 1
    while page <= 10:
        api = (
            "https://m.kuwo.cn/newh5app/wapi/api/www/playlist/"
            "playListInfo?pid=%s&pn=%d&rn=100"
            % (urllib.parse.quote(playlist_id, safe=""), page)
        )
        _, data = _platform_follow(
            api, host_check=_kuwo_playlist_host,
            headers={"Accept": "application/json",
                     "Referer": "https://m.kuwo.cn/newh5app/"
                                "playlist_detail/%s" % playlist_id},
            max_bytes=4 * 1024 * 1024)
        try:
            payload = json.loads(_decode_playlist(data))
        except (TypeError, ValueError):
            raise ValueError("platform-playlist-api") from None
        if str(payload.get("code")) != "200":
            raise ValueError("platform-playlist-api")
        block = payload.get("data") or {}
        try:
            total = int(block.get("total") or 0)
        except (TypeError, ValueError):
            total = 0
        if total > _MAX_PLAYLIST_TRACKS:
            raise ValueError("playlist-too-many-tracks")
        songs = block.get("musicList") or []
        if not isinstance(songs, list) or not songs:
            break
        for song in songs:
            if not isinstance(song, dict):
                continue
            title = str(song.get("name") or "").strip()
            if not title:
                continue
            artist = str(song.get("artist") or "").strip()
            try:
                duration = max(0.0, float(song.get("duration") or 0.0))
            except (TypeError, ValueError):
                duration = 0.0
            key = (title.casefold(), artist.casefold())
            if key in seen:
                continue
            seen.add(key)
            tracks.append({
                "title": title,
                "artist": artist,
                "duration": duration,
                "album": str(song.get("album") or "").strip(),
                "source": "kuwo:%s" % (song.get("musicrid") or ""),
            })
        if total and len(tracks) >= total:
            break
        page += 1
    if not tracks:
        raise ValueError("platform-playlist-empty")
    return tracks


def _fetch_migu_playlist_tracks(url: str) -> list[dict]:
    """Read a public Migu playlist's metadata; never fetch audio."""
    headers = {"Accept": "application/json,text/html,*/*",
               "Referer": "https://music.migu.cn/"}
    playlist_id = _platform_playlist_id_from_url(
        url, host_check=_migu_playlist_host,
        id_func=_migu_playlist_id_in_url, headers=headers,
        patterns=(r"playlist/(\d{3,})",
                  r"playlistId[\"']?\s*[:=]\s*[\"']?(\d{3,})"))
    tracks = []
    seen = set()
    total = 0
    page = 1
    while page <= 20:
        api = (
            "https://app.c.nf.migu.cn/MIGUM3.0/resource/playlist/"
            "song/v2.0?pageNo=%d&pageSize=50&playlistId=%s"
            % (page, urllib.parse.quote(playlist_id, safe=""))
        )
        _, data = _platform_follow(
            api, host_check=_migu_api_host,
            headers={
                "Accept": "application/json, text/plain, */*",
                "Origin": "https://h5.nf.migu.cn",
                "Referer": "https://h5.nf.migu.cn/",
                "ua": "Android_migu",
                "version": "6.8.8",
                "channel": "014021I",
                "subchannel": "014021I",
            },
            max_bytes=4 * 1024 * 1024)
        try:
            payload = json.loads(_decode_playlist(data))
        except (TypeError, ValueError):
            raise ValueError("platform-playlist-api") from None
        if str(payload.get("code")) != "000000":
            raise ValueError("platform-playlist-api")
        block = payload.get("data") or {}
        try:
            total = int(block.get("totalCount") or 0)
        except (TypeError, ValueError):
            total = 0
        if total > _MAX_PLAYLIST_TRACKS:
            raise ValueError("playlist-too-many-tracks")
        songs = block.get("songList") or []
        if not isinstance(songs, list) or not songs:
            break
        for song in songs:
            if not isinstance(song, dict):
                continue
            title = str(song.get("songName") or "").strip()
            if not title:
                continue
            artist = " / ".join(
                str(item.get("name") or "").strip()
                for item in (song.get("singerList") or [])
                if isinstance(item, dict)
                and str(item.get("name") or "").strip())
            try:
                duration = max(0.0, float(song.get("duration") or 0.0))
            except (TypeError, ValueError):
                duration = 0.0
            key = (title.casefold(), artist.casefold())
            if key in seen:
                continue
            seen.add(key)
            tracks.append({
                "title": title,
                "artist": artist,
                "duration": duration,
                "album": str(song.get("album") or "").strip(),
                "source": "migu:%s" % (song.get("contentId") or ""),
            })
        if total and len(tracks) >= total:
            break
        page += 1
    if not tracks:
        raise ValueError("platform-playlist-empty")
    return tracks


def _load_playlist_tracks(url: str) -> list[dict]:
    """Dispatch a URL to a supported platform adapter or the M3U parser."""
    host = urllib.parse.urlparse((url or "").strip()).hostname or ""
    kind = _playlist_platform_kind(host)
    if kind == "qq":
        return _fetch_qq_playlist_tracks(url)
    if kind == "netease":
        return _fetch_netease_playlist_tracks(url)
    if kind == "kugou":
        return _fetch_kugou_playlist_tracks(url)
    if kind == "kuwo":
        return _fetch_kuwo_playlist_tracks(url)
    if kind == "migu":
        return _fetch_migu_playlist_tracks(url)
    data = _fetch_playlist_bytes(url)
    return _parse_m3u(_decode_playlist(data))


def _fetch_playlist_bytes(url: str, *, timeout: float = 10.0,
                          max_bytes: int = 2 * 1024 * 1024,
                          max_redirects: int = 5) -> bytes:
    """Fetch a playlist document with public-host and size constraints."""
    current = (url or "").strip()
    seen = set()
    for _ in range(max_redirects + 1):
        parsed = _safe_playlist_url(current)
        if current in seen:
            raise ValueError("playlist-redirect-loop")
        seen.add(current)
        host = parsed.hostname
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        pinned_addresses = _playlist_public_addresses(host)
        if not pinned_addresses:
            raise ValueError("private-playlist-host")
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        result = None
        last_error = None
        for address, _family in pinned_addresses:
            try:
                result = _playlist_request_once(
                    parsed.scheme, host, port, path, timeout, address, max_bytes)
                break
            except (OSError, http.client.HTTPException) as exc:
                last_error = exc
        if result is None:
            if last_error is not None:
                raise last_error
            raise ValueError("private-playlist-host")
        status, location, data = result
        if status in (301, 302, 303, 307, 308):
            if not location:
                raise ValueError("playlist-redirect-missing")
            current = urllib.parse.urljoin(current, location)
            continue
        if status != 200:
            raise ValueError("playlist-http-error")
        if len(data) > max_bytes:
            raise ValueError("playlist-too-large")
        return data
    raise ValueError("playlist-too-many-redirects")


def _playlist_request_once(scheme: str, host: str, port: int, path: str,
                           timeout: float, pinned_ip: str,
                           max_bytes: int,
                           headers: dict | None = None
                           ) -> tuple[int, str | None, bytes]:
    """Open one pinned connection and return (status, location, body)."""
    if scheme == "https":
        connection = _PinnedHTTPSConnection(
            host, port, timeout=timeout, context=ssl.create_default_context())
    else:
        connection = _PinnedHTTPConnection(host, port, timeout=timeout)
    connection.pinned_ip = pinned_ip
    try:
        request_headers = {
            "User-Agent": "Desktop-sing-playlist/1.0",
            "Accept": "audio/x-mpegurl,application/x-mpegurl,text/plain,*/*",
        }
        if headers:
            request_headers.update(headers)
        connection.request("GET", path, headers=request_headers)
        response = connection.getresponse()
        status = response.status
        if status in (301, 302, 303, 307, 308):
            return status, response.getheader("Location"), b""
        if status != 200:
            return status, None, b""
        return status, None, response.read(max_bytes + 1)
    finally:
        connection.close()


class _PinnedHTTPConnection(http.client.HTTPConnection):
    pinned_ip = ""

    def connect(self):
        address = self.pinned_ip or self.host
        self.sock = self._create_connection(
            (address, self.port), self.timeout, self.source_address)
        try:
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass


class _PinnedHTTPSConnection(_PinnedHTTPConnection, http.client.HTTPSConnection):
    def connect(self):
        _PinnedHTTPConnection.connect(self)
        server_hostname = self._tunnel_host or self.host
        self.sock = self._context.wrap_socket(
            self.sock, server_hostname=server_hostname)


def _decode_playlist(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _is_playlist_source_line(line: str) -> bool:
    parsed = urllib.parse.urlparse(line)
    if parsed.scheme in ("http", "https", "file"):
        return bool(parsed.netloc or parsed.path)
    if len(line) >= 3 and line[1] == ":" and line[2] in ("/", "\\"):
        return True
    return (line.startswith(("/", "\\", ".")) or os.path.isabs(line))


def _parse_m3u(text: str) -> list[dict]:
    tracks = []
    seen = set()
    pending = None
    lines = text.splitlines()
    has_m3u_marker = any(
        line.upper().startswith("#EXTM3U") or
        line.upper().startswith("#EXTINF:") for line in lines)
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF:"):
            metadata = line.split(":", 1)[1]
            duration_text, _, title = metadata.partition(",")
            try:
                duration = max(0.0, float(duration_text))
            except ValueError:
                duration = 0.0
            artist = ""
            if " - " in title:
                artist, title = title.rsplit(" - ", 1)
            pending = {"title": title.strip() or "", "artist": artist.strip(),
                       "duration": duration}
            continue
        if line.startswith("#"):
            continue
        if not has_m3u_marker and not _is_playlist_source_line(line):
            return []
        source_name = os.path.basename(urllib.parse.urlparse(line).path) or line
        track = pending or {"title": "", "artist": "", "duration": 0.0}
        if not track.get("title"):
            track["title"] = source_name
        track["source"] = line
        track_key = ((track.get("title") or "").strip().casefold(),
                     (track.get("artist") or "").strip().casefold())
        if track_key in seen:
            pending = None
            continue
        seen.add(track_key)
        tracks.append(track)
        pending = None
    return tracks


def _playlist_error_message(message: str, tr) -> str:
    message = str(message or "")
    if "qq-playlist-host" in message:
        return tr("只支持 QQ 音乐官方分享链接。")
    if "qq-playlist-id" in message:
        return tr("没有从分享内容中找到 QQ 音乐歌单 ID，请粘贴完整分享文本。")
    if "qq-playlist-empty" in message:
        return tr("这个 QQ 音乐歌单不存在、未公开或没有曲目。")
    if "qq-playlist-api" in message:
        return tr("QQ 音乐歌单读取失败，请稍后重试。")
    if "platform-playlist-host" in message:
        return tr("歌单链接跳转到了不受支持的地址，已停止读取。")
    if "platform-playlist-id" in message:
        return tr("没有从链接中找到歌单 ID，请粘贴完整的分享链接或分享文本。")
    if "platform-playlist-api" in message:
        return tr("歌单读取失败。请确认歌单已公开且网络可用，然后重试。")
    if "platform-playlist-empty" in message:
        return tr("这个歌单不存在、未公开或没有曲目。")
    if "platform-playlist-url" in message:
        return tr("这个平台链接暂不支持，目前支持 QQ 音乐 / 网易云 / 酷狗 / 酷我 / 咪咕 的公开歌单；其他平台请导出 M3U/M3U8。")
    if "private-playlist-host" in message:
        return tr("这个地址指向内网或本机，已拒绝。请使用公网 M3U/M3U8 链接。")
    if "playlist-too-large" in message:
        return tr("歌单文件超过大小限制，请导入 2MB 以内的 M3U/M3U8。")
    if "playlist-too-many-tracks" in message:
        return tr("歌单曲目超过 1000 首，请精简后再导入。")
    if "unsupported-playlist-url" in message:
        return tr("无法读取这个歌单。请使用 M3U/M3U8 或支持平台的公开歌单链接。")
    return tr("无法读取歌单，请检查网络或链接后重试。")


_MAX_PLAYLIST_FILE_BYTES = 2 * 1024 * 1024
_MAX_PLAYLIST_TRACKS = 1000
