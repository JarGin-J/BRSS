# -*- coding: utf-8 -*-
"""NetEase Cloud Music (网易云音乐) podcast RSS generator.

Added as a third-party music-platform source for BRSS. Given a djradio
(播客/电台) id, it builds a podcast RSS feed just like BiliCast does for
Bilibili, reusing the same bilicast_cache table, edit/cover invalidation
and the background feed-cache sweeper (so caching/auto-renewal behave
identically across all sources).

NetEase's web API requires the weapi request encryption (AES-128-CBC x2 +
RSA with the well-known public key, no padding). The constants below were
verified against the official NeteaseCloudMusicApi crypto and against the
live API for radio id 975707144.
"""
import os
import json
import base64
import random
import time
import urllib.request
import urllib.parse
from datetime import timedelta
from Crypto.Cipher import AES
from Crypto.PublicKey import RSA

from . import stream

NCM_BASE = "https://music.163.com"
_WEAPI = NCM_BASE + "/weapi"

# ── weapi crypto constants (verified) ───────────────────────────
_PEM = """-----BEGIN PUBLIC KEY-----
MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDgtQn2JZ34ZC28NWYpAUd98iZ37BUrX/aKzmFbt7clFSs6sXqHauqKWqdtLkF2KexO40H1YTX8z2lSgBBOAxLsvaklV8k4cBFK9snQXE9/DDaFt6Rr7iVZMldczhC0JNgTz+SHXT6CBHuX3e9SdB1Ua44oncaTWz7OBGLbCiK45wIDAQAB
-----END PUBLIC KEY-----"""
_IV = "0102030405060708"
_PRESET_KEY = "0CoJUm6Qyw8W8jud"
_BASE62 = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
_RSA_KEY = RSA.import_key(_PEM)

# Feed cache TTL mirrors BiliCast (30 min); reused by the sweeper.
CACHE_TTL = stream.CACHE_FEED_TTL
# A radio can have hundreds of programs; we paginate to fetch them all.
# NCM_PAGE_SIZE = programs fetched per weapi page (env override; the old
# NCM_FEED_LIMIT name is still honoured for backward compatibility).
_PAGE_SIZE_ENV = os.environ.get("NCM_PAGE_SIZE") or os.environ.get("NCM_FEED_LIMIT", "100")
NCM_PAGE_SIZE = max(1, min(int(_PAGE_SIZE_ENV), 500))
# Pause between paginated weapi requests to avoid NetEase throttling
# (rapid sequential /dj/program/byradio calls frequently return empty pages).
NCM_PAGE_DELAY = float(os.environ.get("NCM_PAGE_DELAY", "1.0"))


# ── weapi encryption (port of NeteaseCloudMusicApi crypto) ──────
def _aes_cbc_base64(text: str, key: str) -> str:
    data = text.encode("utf-8")
    pad = 16 - len(data) % 16
    data += bytes([pad]) * pad
    cipher = AES.new(key.encode("utf-8"), AES.MODE_CBC, _IV.encode("utf-8"))
    return base64.b64encode(cipher.encrypt(data)).decode("ascii")


def _rsa_no_padding(sec_key_reversed: str) -> str:
    # forge encrypt(str, 'NONE') -> zero-pad to key size, raw RSA, hex output
    m = sec_key_reversed.encode("utf-8")
    m = (b"\x00" * (_RSA_KEY.size_in_bytes() - len(m))) + m
    c = pow(int.from_bytes(m, "big"), _RSA_KEY.e, _RSA_KEY.n)
    return c.to_bytes(_RSA_KEY.size_in_bytes(), "big").hex()


def _encrypt(payload: dict) -> dict:
    text = json.dumps(payload, separators=(",", ":"))
    secret = "".join(random.choice(_BASE62) for _ in range(16))
    params = _aes_cbc_base64(_aes_cbc_base64(text, _PRESET_KEY), secret)
    enc_sec = _rsa_no_padding(secret[::-1])
    return {"params": params, "encSecKey": enc_sec}


def _opener():
    # Bypass any local proxy so we reach music.163.com directly.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _weapi(url: str, payload: dict) -> dict:
    data = urllib.parse.urlencode(_encrypt(payload)).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Referer", NCM_BASE + "/")
    req.add_header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    with _opener().open(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


# ── Data access ─────────────────────────────────────────────────
def get_radio_raw(radio_id, limit=NCM_PAGE_SIZE, offset=0):
    """Return {'radio': {...}, 'programs': [...], 'count': int} for a djradio."""
    r = _weapi(
        _WEAPI + "/dj/program/byradio",
        {"radioId": int(radio_id), "limit": int(limit), "offset": int(offset), "csrf_token": ""},
    )
    programs = r.get("programs") or []
    radio = programs[0].get("radio", {}) if programs else {}
    return {"radio": radio, "programs": programs, "count": r.get("count", len(programs))}


def get_radio_info(radio_id):
    """Lightweight metadata for discovery: name / pic / desc / count."""
    raw = get_radio_raw(radio_id, limit=1, offset=0)
    radio = raw["radio"] or {}
    return {
        "name": radio.get("name", ""),
        "picUrl": radio.get("picUrl", ""),
        "desc": radio.get("desc", ""),
        "count": raw["count"],
    }


def _fetch_radio_page(radio_id, page_size, offset, retries=3):
    """Fetch a single page of /weapi/dj/program/byradio, retrying on an
    empty/error response so a transient network blip does not silently drop
    a whole batch of episodes."""
    last = {"programs": [], "count": 0}
    for _ in range(retries):
        try:
            r = get_radio_raw(radio_id, limit=page_size, offset=offset)
            if r.get("programs"):
                return r
            last = r
        except Exception:
            continue
    return last


def get_all_programs(radio_id, max_items=0, page_size=None):
    """Fetch all (or up to max_items) programs of a djradio by paginating
    /weapi/dj/program/byradio. Returns (programs_list, total_count).

    NetEase returns at most `page_size` programs per request, so radios with
    hundreds of episodes require paging through offsets 0, page_size, ...
    until we have collected `total_count` items (or `max_items` if set).
    Each page is retried on transient failure so episodes are not dropped.
    """
    if page_size is None:
        page_size = NCM_PAGE_SIZE
    page_size = max(1, min(page_size, 500))
    collected = []
    offset = 0
    total = None
    max_pages = 200  # hard safety stop (~200 * 500 = 100k, beyond any radio)
    pages = 0
    while pages < max_pages:
        pages += 1
        if pages > 1 and NCM_PAGE_DELAY > 0:
            time.sleep(NCM_PAGE_DELAY)
        raw = _fetch_radio_page(radio_id, page_size, offset)
        if total is None:
            total = raw.get("count") or 0
        programs = raw.get("programs") or []
        if not programs:
            # Empty after retries: stop only if we already have everything.
            if not total or len(collected) >= total:
                break
            # Expected more but this page is empty → give up on this radio.
            break
        collected.extend(programs)
        if max_items and len(collected) >= max_items:
            collected = collected[:max_items]
            break
        if total and len(collected) >= total:
            break
        if len(programs) < page_size:
            break  # server returned a short page → no more data
        offset += page_size
    return collected, total


def get_program_audio_url(song_id):
    """Direct (302) playable URL for a NetEase mainSong id."""
    return f"{NCM_BASE}/song/media/outer/url?id={song_id}.mp3"


# ── RSS building (reuses stream._build_rss + cache) ─────────────
def build_ncm_rss(radio_id, base_url, max_items=0, quality="64"):
    radio_id = str(radio_id)
    # Custom title/cover override from the stored link (ncm_<id>).
    custom_title, custom_cover = "", ""
    try:
        link = stream._get_link_meta(f"ncm_{radio_id}")
        if link:
            custom_title = link.get("custom_title", "") or ""
            custom_cover = link.get("custom_cover", "") or ""
            if custom_cover and custom_cover.startswith("/"):
                custom_cover = stream.BASE_URL_PLACEHOLDER + custom_cover
    except Exception:
        pass

    cache_key = stream._feed_cache_key("ncm", radio_id, max_items, quality, custom_title, custom_cover, schema=stream.NCM_CACHE_SCHEMA)
    cached = stream._cache_get("feed", cache_key)
    if cached:
        return cached

    programs, count = get_all_programs(radio_id, max_items=max_items)
    radio = programs[0].get("radio", {}) if programs else {}
    if not radio:
        # No programs returned (e.g. private/removed radio): still try metadata.
        try:
            info = get_radio_info(radio_id)
            radio = {"name": info["name"], "picUrl": info["picUrl"], "desc": info["desc"]}
            count = info["count"]
        except Exception:
            pass
    radio_name = radio.get("name", "") or custom_title or f"网易云电台 {radio_id}"
    radio_pic = radio.get("picUrl", "")
    radio_desc = radio.get("desc", "")
    count = count or len(programs)

    items = []
    for p in programs:
        ms = p.get("mainSong", {}) or {}
        song_id = ms.get("id")
        if not song_id:
            continue
        title = p.get("name") or ms.get("name") or "未命名单集"
        desc = p.get("description") or ms.get("name") or ""
        create_time = p.get("createTime") or 0
        duration_ms = p.get("duration") or ms.get("duration") or 0
        cover = p.get("coverUrl") or radio_pic
        items.append({
            "title": title,
            "description": desc,
            "pubdate": (int(create_time) // 1000) if create_time else 0,
            "duration": (int(duration_ms) // 1000) if duration_ms else 0,
            "enclosure_url": stream.BASE_URL_PLACEHOLDER + f"/ncm/audio/{song_id}",
            "enclosure_type": "audio/mpeg",
            "cover_url": cover,
            "link": f"{NCM_BASE}/#/djradio?id={radio_id}",
            "guid": f"ncm_{radio_id}_{p.get('id')}",
            "author": radio_name,
        })

    xml = stream._build_rss(
        title=f"{radio_name} — BiliCast Podcast",
        link=f"{NCM_BASE}/#/djradio?id={radio_id}",
        description=radio_desc or radio_name,
        items=items,
        base_url=stream.BASE_URL_PLACEHOLDER,
        quality=quality,
        custom_title=custom_title,
        custom_cover=custom_cover,
        author="网易云音乐",
    )
    # Only cache a feed that is actually complete. If NetEase throttled a
    # mid-stream page and we ended up with fewer programs than the known
    # total, we still return what we have but skip caching, so the next
    # request (or the sweeper) retries and fills the gap instead of pinning
    # a partial feed for the full TTL.
    complete = (max_items > 0) or (not count) or (len(programs) >= count)
    if complete:
        stream._cache_set("feed", cache_key, xml, CACHE_TTL)
    return xml
