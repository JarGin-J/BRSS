"""
Bilibili API Client — pure stdlib (urllib), no external dependencies.

Covers:
  - WBI signature (w_rid + wts)
  - Video info, DASH playurl, UP video list, favorites, watch-later
  - Automatic buvid3 / cookie handling
"""

import hashlib
import json
import os
import time
import urllib.parse
import urllib.request
from functools import lru_cache

# ── Constants ───────────────────────────────────────────────────

DEFAULT_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
    'Referer': 'https://www.bilibili.com/',
    'Accept': 'application/json, text/plain, */*',
    'Accept-Language': 'zh-CN,zh;q=0.9',
    'Origin': 'https://www.bilibili.com',
}

SPACE_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
    'Referer': 'https://space.bilibili.com/',
    'Accept': 'application/json, text/plain, */*',
}

API_NAV = 'https://api.bilibili.com/x/web-interface/nav'
API_VIDEO_INFO = 'https://api.bilibili.com/x/web-interface/view'
API_PLAYURL = 'https://api.bilibili.com/x/player/playurl'
API_SPACE_ARC = 'https://api.bilibili.com/x/space/arc/search'
API_SPACE_WBI_ARC = 'https://api.bilibili.com/x/space/wbi/arc/search'
API_FAV_LIST = 'https://api.bilibili.com/x/v3/fav/resource/list'
API_WATCH_LATER = 'https://api.bilibili.com/x/v2/history/toview/web'

_mixinkey = None
_mixinkey_ts = 0
MIXINKEY_TTL = 3600  # 1 hour


# ── HTTP helpers ─────────────────────────────────────────────────

def _build_url(base, params=None):
    if params:
        return base + '?' + urllib.parse.urlencode(params)
    return base


def _api_get(url, params=None, cookie='', extra_headers=None, timeout=15):
    """GET B站 API, return parsed JSON dict.

    Handles Python 3.13 SSL compatibility with B站 Akamai CDN by retrying
    with a permissive SSL context when the default context fails.
    """
    full_url = _build_url(url, params)
    req = urllib.request.Request(full_url)
    headers = dict(DEFAULT_HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    for k, v in headers.items():
        req.add_header(k, v)
    if cookie:
        req.add_header('Cookie', cookie.strip())

    # Two-stage SSL: first try default, then fall back to permissive
    for attempt in range(2):
        try:
            if attempt == 0:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    body = resp.read().decode('utf-8')
                    return json.loads(body)
            else:
                # Python 3.13 strict SSL + Akamai CDN compatibility
                import ssl as _ssl
                ssl_ctx = _ssl.create_default_context()
                ssl_ctx.check_hostname = False
                ssl_ctx.verify_mode = _ssl.CERT_NONE
                ssl_ctx.set_ciphers('DEFAULT:@SECLEVEL=1')
                with urllib.request.urlopen(req, timeout=timeout, context=ssl_ctx) as resp:
                    body = resp.read().decode('utf-8')
                    return json.loads(body)
        except urllib.error.HTTPError as e:
            try:
                body = e.read().decode('utf-8')
                return json.loads(body)
            except Exception:
                return {'code': -e.code, 'message': str(e)}
        except (ssl.SSLError, ConnectionError, OSError) as e:
            if attempt == 0:
                continue  # Retry with permissive SSL
            return {'code': -1, 'message': str(e)}
        except Exception as e:
            if attempt == 0 and _is_ssl_error(str(e)):
                continue  # Retry with permissive SSL
            return {'code': -1, 'message': str(e)}


def _api_get_stream(url, cookie='', extra_headers=None, timeout=30):
    """GET streaming response from B站, return raw bytes + headers."""
    req = urllib.request.Request(url)
    headers = dict(DEFAULT_HEADERS)
    headers['Referer'] = 'https://www.bilibili.com/'
    if extra_headers:
        headers.update(extra_headers)
    for k, v in headers.items():
        req.add_header(k, v)
    if cookie:
        req.add_header('Cookie', cookie.strip())
    resp = urllib.request.urlopen(req, timeout=timeout)
    return resp


# ── WBI Signature ────────────────────────────────────────────────

def _get_mixin_key():
    global _mixinkey, _mixinkey_ts
    now = time.time()
    if _mixinkey and (now - _mixinkey_ts) < MIXINKEY_TTL:
        return _mixinkey

    try:
        resp = _api_get(API_NAV)
        wbi_img = resp.get('data', {}).get('wbi_img', {})
        img_url = wbi_img.get('img_url', '') or wbi_img.get('img_key', '') or ''
        sub_url = wbi_img.get('sub_url', '') or wbi_img.get('sub_key', '') or ''

        if not img_url or not sub_url:
            return None

        img_key = img_url.rsplit('/', 1)[-1].split('.')[0]
        sub_key = sub_url.rsplit('/', 1)[-1].split('.')[0]
        mixin = img_key + sub_key
        # B站 official WBI mixin key scramble table (64-element → 32-char key)
        _MIXIN_TABLE = [
            46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
            27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
            37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
            22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
        ]
        mixin_key = ''.join(mixin[i] for i in _MIXIN_TABLE if i < len(mixin))[:32]

        _mixinkey = mixin_key
        _mixinkey_ts = now
        return mixin_key
    except Exception:
        return None


def _sign_params(params_dict, use_wbi=False):
    """Append wts and w_rid if WBI signing is requested."""
    if not use_wbi:
        return params_dict

    mixin_key = _get_mixin_key()
    if not mixin_key:
        return params_dict  # can't sign, send anyway

    params_dict = dict(params_dict)
    params_dict['wts'] = int(time.time())
    # Filter special chars from values (B站 strips !'()* before signing)
    params_dict = {
        k: ''.join(c for c in str(v) if c not in "!'()*")
        for k, v in params_dict.items()
    }
    keys = sorted(params_dict.keys())
    query = '&'.join(f'{k}={params_dict[k]}' for k in keys)
    sign_str = query + mixin_key
    params_dict['w_rid'] = hashlib.md5(sign_str.encode()).hexdigest()
    return params_dict


# ── Public APIs ──────────────────────────────────────────────────

def get_video_info(bvid, cookie=''):
    """Get video info by BV号. Returns {'ok':True, data:{...}} or {'ok':False}."""
    data = _api_get(API_VIDEO_INFO, {'bvid': bvid}, cookie=cookie)
    if data.get('code') == 0:
        return {'ok': True, 'data': data['data']}
    return {'ok': False, 'code': data.get('code', -1), 'message': data.get('message', '')}


# ── Quality mapping ──
# kbps string → B站 qn code
QUALITY_MAP = {
    '64': 30216,
    '128': 30232,
    '320': 30280,
}
DEFAULT_QUALITY = '64'

def _resolve_quality(quality):
    """Resolve quality to B站 qn code. Accepts '64'/'128'/'320' or raw qn code."""
    if isinstance(quality, int):
        return quality
    return QUALITY_MAP.get(str(quality), 30216)

def get_playurl(bvid, cid, cookie='', quality='64'):
    """Get DASH audio playurl for a video cid.
    
    quality: '64' (64kbps, default) / '128' (128kbps) / '320' (320kbps)
    fnval=4048 → DASH + dolby audio
    """
    qn = _resolve_quality(quality)
    params = {
        'bvid': bvid,
        'cid': cid,
        'qn': qn,
        'fnval': 4048,
        'fnver': 0,
        'fourk': 1,
    }
    data = _api_get(API_PLAYURL, params, cookie=cookie)
    if data.get('code') == 0:
        return {'ok': True, 'data': data['data']}
    return {'ok': False, 'code': data.get('code', -1), 'message': data.get('message', '')}


def _extract_audio_from_dash(dash_data, prefer_id=None):
    """Extract best audio stream from DASH playurl response.

    If *prefer_id* (a B站 audio qn, e.g. 30216 for 64k) is given, return
    the stream whose ``id`` matches it so the requested quality is honoured
    instead of always grabbing the highest bitrate. Falls back to the
    highest-bandwidth stream when the preferred id is unavailable.
    """
    dash = dash_data.get('dash', {})
    audios = dash.get('audio', [])
    if not audios:
        return None
    if prefer_id is not None:
        for a in audios:
            if a.get('id') == prefer_id:
                return a
    # Return highest bitrate audio
    audios.sort(key=lambda x: x.get('bandwidth', 0), reverse=True)
    return audios[0]


def get_best_audio_url(bvid, cid, cookie='', quality='64'):
    """Get the best DASH audio URL for a video. Returns URL string or None."""
    qn = _resolve_quality(quality)
    result = get_playurl(bvid, cid, cookie=cookie, quality=quality)
    if not result['ok'] and quality != '64':
        # Retry with lowest quality if preferred quality fails
        result = get_playurl(bvid, cid, cookie=cookie, quality='64')
    if not result['ok']:
        return None
    audio = _extract_audio_from_dash(result['data'], prefer_id=qn)
    if not audio:
        return None
    return audio.get('base_url') or audio.get('baseUrl') or audio.get('url', '')


def get_up_videos(mid, cookie='', page=1, page_size=30):
    """Get UP主 videos by mid (UID).
    
    Tries non-WBI endpoint first (works better in practice), falls back to WBI.
    Returns {'ok': True, 'data': {'videos': [...], 'total': int}} or {'ok': False}
    """
    params = {
        'mid': mid,
        'ps': page_size,
        'pn': page,
        'order': 'pubdate',
        'tid': 0,
        'keyword': '',
        'platform': 'web',
        'web_location': '1550101',
    }
    
    data = None
    last_error = None
    for attempt, (url, use_wbi) in enumerate([
        (API_SPACE_ARC, False),
        (API_SPACE_WBI_ARC, True),
    ]):
        signed = _sign_params(params, use_wbi=use_wbi)
        headers = dict(SPACE_HEADERS)
        # Add sec-ch-ua for browser fingerprint
        headers.update({
            'sec-ch-ua': '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
            'sec-ch-ua-mobile': '?0',
            'sec-ch-ua-platform': '"Windows"',
            'sec-fetch-dest': 'empty',
            'sec-fetch-mode': 'cors',
            'sec-fetch-site': 'same-site',
        })
        resp_data = _api_get(url, signed, cookie=cookie, extra_headers=headers)
        if resp_data.get('code') == 0:
            data = resp_data
            break
        elif resp_data.get('code') == -799:
            last_error = resp_data
            time.sleep(2)  # Rate limited, wait and retry
        else:
            last_error = resp_data  # track last non-799 error
    
    if data and data.get('code') == 0:
        payload = data.get('data', {})
        return {
            'ok': True,
            'data': {
                'videos': payload.get('list', {}).get('vlist', []),
                'total': payload.get('page', {}).get('count', 0),
            }
        }
    # Use the last recorded error, or fall back to generic message
    if last_error:
        code = last_error.get('code', -1)
        message = last_error.get('message', '未知错误')
    elif data:
        code = data.get('code', -1)
        message = data.get('message', '')
    else:
        code = -1
        message = '网络请求失败（可能需要扫码登录获取 Cookie）'
    return {'ok': False, 'code': code, 'message': message}


def get_fav_videos(media_id, cookie='', page=1, page_size=20):
    """Get videos from a favorite list by media_id."""
    params = {
        'media_id': media_id,
        'ps': page_size,
        'pn': page,
        'platform': 'web',
    }
    data = _api_get(API_FAV_LIST, params, cookie=cookie)
    if data.get('code') == 0:
        payload = data.get('data', {})
        medias = payload.get('medias', [])
        return {
            'ok': True,
            'data': {
                'videos': medias,
                'has_more': payload.get('has_more', False),
                'info': payload.get('info', {}),
            }
        }
    return {'ok': False, 'code': data.get('code', -1), 'message': data.get('message', '')}


def get_watch_later(cookie='', page=1, page_size=30):
    """Get 稍后再看 list."""
    params = {
        'ps': page_size,
        'pn': page,
    }
    data = _api_get(API_WATCH_LATER, params, cookie=cookie)
    if data.get('code') == 0:
        payload = data.get('data', {})
        return {
            'ok': True,
            'data': {
                'videos': payload.get('list', []),
                'total': payload.get('count', 0),
            }
        }
    return {'ok': False, 'code': data.get('code', -1), 'message': data.get('message', '')}


# ── Paginated All-Video Fetchers ────────────────────────────────

def get_up_videos_all(mid, cookie='', max_items=0):
    """Fetch ALL videos from an UP主 (paginated).
    
    max_items=0 means unlimited (fetch everything).
    """
    # First page to get total count
    first = get_up_videos(mid, cookie=cookie, page=1, page_size=30)
    if not first['ok']:
        return first  # forward error
    
    videos = list(first['data'].get('videos') or [])
    total = first['data'].get('total', 0)
    
    limit = max_items if max_items > 0 else total
    per_page = 30
    total_pages = min((total + per_page - 1) // per_page, (limit + per_page - 1) // per_page)
    
    for pn in range(2, total_pages + 1):
        if len(videos) >= limit:
            break
        result = get_up_videos(mid, cookie=cookie, page=pn, page_size=per_page)
        if result['ok']:
            videos.extend(result['data'].get('videos') or [])
        else:
            break  # stop on error, return what we have
        time.sleep(0.3)  # rate limit
    
    if len(videos) > limit > 0:
        videos = videos[:limit]
    
    return {'ok': True, 'data': {'videos': videos, 'total': len(videos)}}


def get_fav_videos_all(media_id, cookie='', max_items=0):
    """Fetch ALL videos from a favorite folder (paginated).
    
    max_items=0 means unlimited.
    """
    videos = []
    page = 1
    limit = max_items if max_items > 0 else float('inf')
    
    while len(videos) < limit:
        result = get_fav_videos(media_id, cookie=cookie, page=page, page_size=20)
        if not result['ok']:
            if page == 1:
                return result  # forward first-page error
            break  # mid-pagination error: return what we have
        batch = result['data'].get('videos') or []
        videos.extend(batch)
        if not result['data'].get('has_more', False):
            break
        page += 1
        time.sleep(0.3)
    
    if len(videos) > limit > 0:
        videos = videos[:limit]
    
    return {'ok': True, 'data': {'videos': videos, 'total': len(videos)}}


def get_watch_later_all(cookie='', max_items=0):
    """Fetch ALL 稍后再看 videos (paginated).
    
    max_items=0 means unlimited.
    """
    first = get_watch_later(cookie=cookie, page=1, page_size=30)
    if not first['ok']:
        return first
    
    videos = list(first['data'].get('videos') or [])
    total = first['data'].get('total', 0)
    
    limit = max_items if max_items > 0 else total
    per_page = 30
    total_pages = min((total + per_page - 1) // per_page, (limit + per_page - 1) // per_page)
    
    for pn in range(2, total_pages + 1):
        if len(videos) >= limit:
            break
        result = get_watch_later(cookie=cookie, page=pn, page_size=per_page)
        if result['ok']:
            videos.extend(result['data'].get('videos') or [])
        else:
            break
        time.sleep(0.3)
    
    if len(videos) > limit > 0:
        videos = videos[:limit]
    
    return {'ok': True, 'data': {'videos': videos, 'total': len(videos)}}


def resolve_url(url, cookie=''):
    """Parse a B站 URL and return {'type':'bv'|'uid'|'fav'|'watchlater', 'id':...}
    Also validates the resource exists.
    """
    import re
    
    url_clean = url.strip().rstrip('/')
    
    # BV号: bilibili.com/video/BVxxxxx
    m = re.search(r'BV[a-zA-Z0-9]{10}', url_clean)
    if m:
        bv = m.group(0)
        info = get_video_info(bv, cookie=cookie)
        if info['ok']:
            return {'type': 'bv', 'id': bv, 'title': info['data']['title'], 'ok': True}
        return {'type': 'bv', 'id': bv, 'ok': False,
                'message': info.get('message', '获取视频信息失败'),
                'code': info.get('code', -1)}
    
    # 收藏夹: bilibili.com/.../favlist?fid=xxx or ...collectiondetail?sid=xxx
    m = re.search(r'(?:fid|sid|media_id)=(\d+)', url_clean)
    if m and ('fav' in url_clean.lower() or 'collection' in url_clean.lower()):
        mid = m.group(1)
        result = get_fav_videos(mid, cookie=cookie, page_size=1)
        if result['ok']:
            info = result['data'].get('info', {})
            title = info.get('title', '') or f'收藏夹 {mid}'
            return {'type': 'fav', 'id': mid, 'title': title, 'ok': True}
        return {'type': 'fav', 'id': mid, 'ok': False,
                'message': result.get('message', '获取收藏夹失败'),
                'code': result.get('code', -1)}
    
    # UP主空间: bilibili.com/space/UID or UID in path
    m = re.search(r'space/(\d+)', url_clean)
    if m:
        uid = m.group(1)
        result = get_up_videos(uid, cookie=cookie, page_size=1)
        if result['ok']:
            return {'type': 'uid', 'id': uid, 'title': f'UP主 {uid}', 'ok': True}
        return {'type': 'uid', 'id': uid, 'ok': False,
                'message': result.get('message', '获取UP主视频失败（可能需要扫码登录）'),
                'code': result.get('code', -1)}
    
    # 纯数字 UID
    m = re.search(r'^(\d{5,})$', url_clean.strip())
    if m:
        uid = m.group(1)
        result = get_up_videos(uid, cookie=cookie, page_size=1)
        if result['ok']:
            return {'type': 'uid', 'id': uid, 'title': f'UP主 {uid}', 'ok': True}
        return {'type': 'uid', 'id': uid, 'ok': False,
                'message': result.get('message', '获取UP主视频失败（可能需要扫码登录）'),
                'code': result.get('code', -1)}
    
    # 稍后再看
    if 'watchlater' in url_clean.lower() or '稍后再看' in url_clean:
        return {'type': 'watchlater', 'id': 'watchlater', 'title': '稍后再看', 'ok': True}
    
    return {'ok': False, 'message': '无法识别的链接，支持：BV号、UP主空间、收藏夹、稍后再看'}
