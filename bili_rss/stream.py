"""
BiliCast Zero-Storage Streaming Module

Provides:
  - /feed/bv/<bv_id>.xml     → single-video podcast RSS
  - /feed/up/<uid>.xml       → UP主 video podcast RSS
  - /feed/fav/<media_id>.xml → favorite-list podcast RSS
  - /feed/watchlater.xml     → watch-later podcast RSS
  - /stream/<bv_id>          → DASH audio stream (302→B站CDN if BILICAST_DIRECT=1, else Range-aware proxy)
  - /cover/<bv_id>           → cover image anti-referrer proxy

Architecture:
  All B站 API calls go through bili_api.py (pure stdlib).
  MySQL caching via qr_cookie._get_conn() for:
    - metadata (12h TTL)
    - playurl   (10min TTL)
    - feed XML  (30min TTL)
"""

import html
import json
import os
import re
import time
import struct
import urllib.request
import urllib.error
from datetime import datetime, timedelta
from flask import Response, request, redirect

# Deferred imports (to avoid circular)
_bili_api = None
_qr_cookie = None

# ── Direct-to-CDN streaming toggle ──────────────────────────────
# When True (default), /stream/<bvid> issues a 302 to B站's freshly-signed
# audio URL so clients stream straight from B站's edge node (server offloaded,
# native HTTP Range → true progressive playback). Set env BILICAST_DIRECT=0
# to fall back to the server-side proxy (only needed if a CDN node rejects
# third-party referers).
_DIRECT_CDN = os.environ.get('BILICAST_DIRECT', '1') != '0'


def set_direct_cdn(on: bool):
    """Toggle direct-to-CDN streaming at runtime."""
    global _DIRECT_CDN
    _DIRECT_CDN = bool(on)


def _get_bili_api():
    global _bili_api
    if _bili_api is None:
        from . import bili_api
        _bili_api = bili_api
    return _bili_api


def _get_qr_cookie():
    global _qr_cookie
    if _qr_cookie is None:
        from . import qr_cookie
        _qr_cookie = qr_cookie
    return _qr_cookie


# ── MySQL Cache ──────────────────────────────────────────────────

CACHE_TABLE = 'bilicast_cache'
CACHE_META_TTL = timedelta(hours=12)
CACHE_PLAYURL_TTL = timedelta(minutes=10)
CACHE_FEED_TTL = timedelta(minutes=30)
# Schema marker for NetEase (ncm) feed caches. Bumped to v2 when pagination
# was added so the previous single-page (60-item) caches are orphaned and
# rebuilt as full feeds. Only ncm uses a non-empty schema; other sources are
# unaffected.
NCM_CACHE_SCHEMA = "v2"

# Placeholder used inside cached feed XML for every self-referencing URL
# (enclosure / cover / channel image). It is substituted with the real base
# URL at serve time, which makes the cached feed host-independent: the same
# cache entry is valid no matter which hostname the listener uses, and we
# never bake 127.0.0.1 / localhost into a subscription that later gets
# fetched from a public address.
BASE_URL_PLACEHOLDER = '__BILI_RSS_BASE__'

# Background sweeper cadence (auto-renewal of expiring feed caches)
FEED_SWEEP_INTERVAL = int(os.environ.get('BILICAST_FEED_SWEEP_INTERVAL', '120'))
FEED_REFRESH_LEAD = int(os.environ.get('BILICAST_FEED_REFRESH_LEAD', '300'))


def _feed_cache_key(feed_type, feed_id, max_items, quality, custom_title, custom_cover, schema=''):
    """Deterministic, host-independent feed cache key.

    custom_title/custom_cover are part of the key so a different override
    value produces a distinct cache entry (and editing simply creates a new
    one). We additionally force-invalidate on edit via _invalidate_feed_cache
    so the change shows up even if the running build predates this logic.
    `schema` is an optional migration marker (used by ncm) so outdated cache
    entries can be orphaned without touching other feed types.
    """
    if feed_type == 'bv':
        return f'bv:{feed_id}:q{quality}:ct:{custom_title}:cc:{custom_cover}:{schema}'
    cache_suffix = f':max{max_items}' if max_items > 0 else ':all'
    seg = f'{feed_type}:{feed_id}' if feed_id else feed_type
    return f'{seg}{cache_suffix}:q{quality}:ct:{custom_title}:cc:{custom_cover}:{schema}'


def _init_cache_table():
    try:
        conn = _get_qr_cookie()._get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(f"""
                    CREATE TABLE IF NOT EXISTS {CACHE_TABLE} (
                        cache_name VARCHAR(64) NOT NULL,
                        cache_key VARCHAR(256) NOT NULL,
                        value MEDIUMTEXT NOT NULL,
                        expires_at DATETIME(3),
                        PRIMARY KEY (cache_name, cache_key),
                        INDEX idx_expires (expires_at)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """)
        finally:
            conn.close()
    except Exception as e:
        import sys
        sys.stderr.write(f'[BiliCast] _init_cache_table error: {e}\n')


def _cache_get(name, key):
    conn = _get_qr_cookie()._get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM {CACHE_TABLE} WHERE cache_name = %s AND expires_at <= NOW(3)",
                (name,)
            )
            cur.execute(
                f"SELECT value FROM {CACHE_TABLE} WHERE cache_name = %s AND cache_key = %s AND expires_at > NOW(3)",
                (name, key)
            )
            row = cur.fetchone()
            if row:
                return json.loads(row[0])
    except Exception as e:
        import sys
        sys.stderr.write(f'[BiliCast] cache_get({name}, {key}) error: {e}\n')
    finally:
        conn.close()
    return None


def _cache_set(name, key, value, ttl):
    conn = _get_qr_cookie()._get_conn()
    try:
        expires = datetime.now() + ttl
        with conn.cursor() as cur:
            cur.execute(
                f"""INSERT INTO {CACHE_TABLE} (cache_name, cache_key, value, expires_at)
                    VALUES (%s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE value = VALUES(value), expires_at = VALUES(expires_at)""",
                (name, key, json.dumps(value, ensure_ascii=False), expires)
            )
    except Exception as e:
        import sys
        sys.stderr.write(f'[BiliCast] cache_set({name}, {key}) error: {e}\n')
    finally:
        conn.close()


def _invalidate_feed_cache(link_id):
    """Delete every feed cache entry that belongs to a link.

    Called whenever a podcast's title/cover is edited so the new RSS is
    rebuilt on the very next request instead of serving a stale cached copy.
    link_id is like 'bv_BVxxx', 'up_123', 'fav_456', 'watchlater_'.
    """
    try:
        conn = _get_qr_cookie()._get_conn()
        try:
            t, _, i = link_id.partition('_')
            # bv_BVx -> 'bv:BVx:', up_123 -> 'up:123:', watchlater_ -> 'watchlater:'
            prefix = f'{t}:{i}:' if i else f'{t}:'
            with conn.cursor() as cur:
                cur.execute(
                    f"DELETE FROM {CACHE_TABLE} WHERE cache_name = %s AND cache_key LIKE %s",
                    ('feed', prefix + '%')
                )
        finally:
            conn.close()
    except Exception as e:
        import sys
        sys.stderr.write(f'[BiliCast] invalidate_feed_cache({link_id}) error: {e}\n')


def _link_feed_cache_key(link):
    """Compute the feed cache key for a stored bilicast_links row."""
    link_id = link.get('id') or ''
    t, _, i = link_id.partition('_')
    quality = link.get('quality') or '64'
    ct = link.get('custom_title') or ''
    cc = link.get('custom_cover') or ''
    return _feed_cache_key(t, i, 0, quality, ct, cc, schema=(NCM_CACHE_SCHEMA if t == 'ncm' else ''))


def _feed_cache_expires_soon(cache_key, lead_seconds):
    """True if the feed cache entry is missing or expires within lead_seconds."""
    try:
        conn = _get_qr_cookie()._get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT expires_at FROM {CACHE_TABLE} WHERE cache_name = %s AND cache_key = %s",
                    ('feed', cache_key)
                )
                row = cur.fetchone()
                if not row or row[0] is None:
                    return True
                remaining = (row[0] - datetime.now()).total_seconds()
                return remaining <= lead_seconds
        finally:
            conn.close()
    except Exception:
        # On any DB error, err on the side of renewal.
        return True


_feed_sweeper_started = False


def _start_feed_cache_sweeper():
    """Background daemon that proactively renews expiring feed caches.

    Without this, an expired feed cache is only rebuilt on the next RSS
    request, so the first listener after expiry pays the full B站 API
    round-trip. The sweeper refreshes each *subscribed* feed (a row in
    bilicast_links) shortly before its cache expires, keeping caches warm.

    Renewal reuses the normal RSS pipeline by issuing an in-process request
    through Flask's test client, so cached XML is rebuilt with the host
    independent placeholder and is correct for every future listener.
    """
    global _feed_sweeper_started
    if _feed_sweeper_started:
        return
    if os.environ.get('BILICAST_DISABLE_SWEEPER') == '1':
        return
    _feed_sweeper_started = True

    import threading

    def _loop():
        import time as _time
        while True:
            _time.sleep(FEED_SWEEP_INTERVAL)
            try:
                links = _get_qr_cookie().get_bilicast_links()
                if not links:
                    continue
                # Lazily import the Flask app (already fully loaded by now) so
                # we can reuse the real RSS routes to rebuild the cache.
                from .app import app
                client = app.test_client()
                for link in links:
                    try:
                        if not _feed_cache_expires_soon(_link_feed_cache_key(link), FEED_REFRESH_LEAD):
                            continue
                        path = link.get('feed_url') or link.get('feed_path')
                        if not path:
                            continue
                        # Cache miss / near-expiry -> rebuild -> re-cache.
                        client.get(path)
                    except Exception as e:
                        import sys
                        sys.stderr.write(f'[BiliCast] sweeper link {link.get("id")} error: {e}\n')
                    _time.sleep(0.2)  # be gentle on the B站 API
            except Exception as e:
                import sys
                sys.stderr.write(f'[BiliCast] feed sweeper error: {e}\n')

    threading.Thread(
        target=_loop, name='bilicast-feed-sweeper', daemon=True
    ).start()


# ── Helpers ─────────────────────────────────────────────────────

def _get_client_ip():
    """Get the real client IP."""
    if request.headers.get('X-Forwarded-For'):
        return request.headers['X-Forwarded-For'].split(',')[0].strip()
    if request.headers.get('X-Real-IP'):
        return request.headers['X-Real-IP'].strip()
    return request.remote_addr or '127.0.0.1'


def _get_cookie():
    """Get verified B站 cookie for current request's client IP.

    Uses get_verified_cookie which periodically validates with B站 nav API.
    If cookie is detected as invalid, it's auto-cleaned from MySQL.
    Returns '' if no valid cookie exists.

    Cookie is OPTIONAL for public B站 data (it only improves data for some
    endpoints). A MySQL/network failure while looking up the cookie must never
    break the request — degrade gracefully to '' instead of raising a 500.
    """
    ip = _get_client_ip()
    qr = _get_qr_cookie()
    try:
        cookie, _ = qr.get_verified_cookie(ip)
    except Exception as e:
        import sys as _sys
        _sys.stderr.write(
            f'[BiliCast] get_verified_cookie failed (MySQL/cookie unavailable?): {e}\n'
        )
        return ''
    return cookie or ''


def _invalidate_cookie_on_auth_error(api_result):
    """Auto-invalidate MySQL cookie when B站 API returns auth-related error.
    
    Common B站 auth error codes: -101 (未登录), -403 (权限不足)
    """
    code = api_result.get('code', 0) if isinstance(api_result, dict) else 0
    # B站 auth-related error codes
    if code in (-101,):
        ip = _get_client_ip()
        import sys as _sys
        _sys.stderr.write(f'[BiliCast] Auto-invalidating cookie for IP {ip} (B站 code={code})\n')
        try:
            _get_qr_cookie().invalidate_cookie(ip)
        except Exception:
            pass


def _is_loopback_host(host):
    if not host:
        return False
    from urllib.parse import urlsplit
    if '://' not in host:
        host = 'http://' + host
    hostname = urlsplit(host).hostname
    return hostname in ('127.0.0.1', 'localhost', '::1', '0.0.0.0')


def _get_base_url():
    """Determine base URL for RSS / enclosure links.

    若部署时配置了公网 BILI_RSS_BASE_URL（且非回环），优先使用，
    避免经 127.0.0.1 / localhost 访问时把回环地址写进订阅链接。
    """
    env_url = os.environ.get('BILI_RSS_BASE_URL', '').strip()
    if env_url and not _is_loopback_host(env_url):
        return env_url.rstrip('/')
    scheme = request.headers.get('X-Forwarded-Proto', request.scheme)
    host = request.headers.get('X-Forwarded-Host', request.host)
    return f'{scheme}://{host}'.rstrip('/')


def _get_link_meta(link_id):
    """Read custom_title and custom_cover from the bilicast_links MySQL table.
    
    Returns dict with 'custom_title' and 'custom_cover', or None if not found.
    """
    try:
        return _get_qr_cookie().get_bilicast_link(link_id)
    except Exception:
        return None


def _parse_max(req):
    """Parse ?max=N query parameter. Returns 0 (all) if not specified or invalid."""
    try:
        v = int(req.args.get('max', '0'))
        return max(0, v)
    except (ValueError, TypeError):
        return 0


def _xml_escape(text):
    """Escape text for XML."""
    if not text:
        return ''
    return html.escape(str(text), quote=True)


def _rss_date(dt=None):
    """Format datetime as RFC 822 for RSS."""
    if dt is None:
        dt = datetime.now()
    return dt.strftime('%a, %d %b %Y %H:%M:%S +0800')


def _normalize_duration(value):
    """Normalize a B站 / 通用 duration value into an integer number of seconds.

    B站 视频列表接口（vlist）返回的是 ``length`` 字符串（"MM:SS" 或
    "HH:MM:SS"），而视频详情接口返回的是 ``duration`` 整数（秒）。iTunes 的
    ``<itunes:duration>`` 接受秒数或 HH:MM:SS，这里统一归一化为整数秒。
    无法解析时返回 ''，调用方据此跳过该字段（不再误写空值）。

    Accepts:
      - int / float           → 直接取整（秒）
      - "1234" / "1234.0"     → 解析为秒
      - "MM:SS" / "HH:MM:SS"  → 换算为秒
    """
    if value is None or isinstance(value, bool):
        return ''
    if isinstance(value, (int, float)):
        try:
            secs = int(value)
        except (ValueError, TypeError, OverflowError):
            return ''
        return secs if secs > 0 else ''
    s = str(value).strip()
    if not s:
        return ''
    # Clock format: MM:SS or HH:MM:SS (B站 vlist 的 length 字段就是这种)
    if ':' in s:
        parts = s.split(':')
        try:
            parts = [int(p) for p in parts]
        except ValueError:
            return ''
        if any(p < 0 for p in parts):
            return ''
        seconds = 0
        for i, p in enumerate(reversed(parts)):
            seconds += p * (60 ** i)
        return seconds if seconds > 0 else ''
    # Plain numeric string (seconds)
    try:
        secs = int(float(s))
    except (ValueError, TypeError):
        return ''
    return secs if secs > 0 else ''


# ── RSS Generation ──────────────────────────────────────────────

def _build_rss(title, link, description, items, base_url, quality='64', custom_title='', custom_cover='', author='BiliCast'):
    """Build a podcast RSS 2.0 XML string.
    
    Args:
        custom_title: If set, overrides the <channel><title>.
        custom_cover: If set, used as <itunes:image> and <image> at channel level.
        author: <itunes:author> / channel author (defaults to 'BiliCast').
    
    Items may carry explicit overrides used by non-Bilibili sources (NetEase):
        enclosure_url, cover_url, link, guid, enclosure_type, size.
    When absent, the Bilibili bvid-based defaults are used (backward compatible).
    """
    channel_title = custom_title if custom_title else title
    
    # Channel-level artwork. Apple Podcasts REQUIRES a valid <itunes:image>
    # at channel level, otherwise the show shows up with a blank cover.
    # Fall back to the first item's cover when no custom cover is set.
    channel_cover = custom_cover
    if not channel_cover and items:
        first = items[0]
        channel_cover = first.get('cover_url') or (
            f"{base_url}/cover/{first['bvid']}" if first.get('bvid') else ''
        )

    channel_image_xml = ''
    if channel_cover:
        channel_image_xml = f'''    <itunes:image href="{_xml_escape(channel_cover)}"/>
    <image>
      <url>{_xml_escape(channel_cover)}</url>
      <title>{_xml_escape(channel_title)}</title>
      <link>{_xml_escape(link)}</link>
    </image>
'''
    
    items_xml = []
    for item in items:
        bvid = item.get('bvid', '')
        enclosure_url = item.get('enclosure_url') or (
            f'{base_url}/stream/{bvid}?quality={quality}' if bvid else ''
        )
        cover_url = item.get('cover_url') or (
            f'{base_url}/cover/{bvid}' if bvid else ''
        )
        item_link = item.get('link') or (
            f'https://www.bilibili.com/video/{bvid}' if bvid else link
        )
        item_guid = item.get('guid') or bvid or item_link
        enclosure_type = item.get('enclosure_type') or 'audio/mp4'

        pub_date = _rss_date(datetime.fromtimestamp(item.get('pubdate', 0)) if item.get('pubdate') else None)
        # Normalize duration: supports B站 vlist "MM:SS" string, video-detail
        # integer seconds, and "HH:MM:SS". Returns '' when unparseable.
        duration = _normalize_duration(item.get('duration', ''))

        item_xml = f"""    <item>
      <title>{_xml_escape(item.get('title', 'Untitled'))}</title>
      <link>{_xml_escape(item_link)}</link>
      <guid isPermaLink="false">{_xml_escape(item_guid)}</guid>
      <pubDate>{pub_date}</pubDate>
      <description>{_xml_escape(item.get('description', ''))}</description>
      <enclosure url="{_xml_escape(enclosure_url)}" length="{item.get('size', 0)}" type="{enclosure_type}"/>
      <itunes:image href="{_xml_escape(cover_url)}"/>
      <itunes:duration>{duration}</itunes:duration>
      <itunes:author>{_xml_escape(item.get('author', ''))}</itunes:author>
    </item>
"""
        items_xml.append(item_xml)

    return f'''<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
     xmlns:content="http://purl.org/rss/1.0/modules/content/">
  <channel>
    <title>{_xml_escape(channel_title)}</title>
    <link>{_xml_escape(link)}</link>
    <description>{_xml_escape(description)}</description>
    <language>zh-cn</language>
    <lastBuildDate>{_rss_date()}</lastBuildDate>
    <itunes:author>{_xml_escape(author)}</itunes:author>
    <itunes:summary>{_xml_escape(description)}</itunes:summary>
    <itunes:explicit>no</itunes:explicit>
    <itunes:type>episodic</itunes:type>
{channel_image_xml}{''.join(items_xml)}
  </channel>
</rss>'''


def _build_bv_feed(bvid, cookie, base_url, quality='64'):
    """Build RSS feed for a single BV video."""
    api = _get_bili_api()
    
    # Read custom title/cover from the stored link
    custom_title, custom_cover = '', ''
    try:
        link = _get_link_meta(f'bv_{bvid}')
        if link:
            custom_title = link.get('custom_title', '') or ''
            custom_cover = link.get('custom_cover', '') or ''
            # Resolve relative cover paths with the host-independent placeholder
            if custom_cover and custom_cover.startswith('/'):
                custom_cover = BASE_URL_PLACEHOLDER + custom_cover
    except Exception:
        pass

    # Check cache (key includes custom fields to auto-invalidate on update)
    cache_key = _feed_cache_key('bv', bvid, 0, quality, custom_title, custom_cover)
    cached = _cache_get('feed', cache_key)
    if cached:
        return cached

    info = api.get_video_info(bvid, cookie=cookie)
    if not info['ok']:
        return None

    data = info['data']
    pic = data.get('pic', '')
    cover = pic if pic else ''

    items = [{
        'bvid': bvid,
        'title': data.get('title', 'Untitled'),
        'description': data.get('desc', ''),
        'pubdate': data.get('pubdate', 0),
        'duration': data.get('duration', ''),
        'author': data['owner']['name'] if data.get('owner') else '',
        'cover': cover,
        'size': 0,
    }]

    xml = _build_rss(
        title=f"{data.get('title', 'Untitled')} — BiliCast Podcast",
        link=f'https://www.bilibili.com/video/{bvid}',
        description=data.get('desc', ''),
        items=items,
        base_url=BASE_URL_PLACEHOLDER,
        quality=quality,
        custom_title=custom_title,
        custom_cover=custom_cover,
    )

    _cache_set('feed', cache_key, xml, CACHE_FEED_TTL)
    return xml


def _build_playlist_feed(feed_type, feed_id, cookie, base_url, max_items=0, quality='64'):
    """Build RSS feed for a playlist (UP主 / 收藏夹 / 稍后再看).
    
    feed_type: 'up', 'fav', 'watchlater'
    feed_id: UID or media_id or ''
    max_items: 0 = all, N = limit to N items
    quality: '64'/'128'/'320'
    """
    import sys as _sys
    api = _get_bili_api()
    
    # Read custom title/cover from the stored link
    custom_title, custom_cover = '', ''
    link_key = f'{feed_type}_{feed_id}'
    try:
        link = _get_link_meta(link_key)
        if link:
            custom_title = link.get('custom_title', '') or ''
            custom_cover = link.get('custom_cover', '') or ''
            if custom_cover and custom_cover.startswith('/'):
                custom_cover = BASE_URL_PLACEHOLDER + custom_cover
    except Exception:
        pass

    cache_key = _feed_cache_key(feed_type, feed_id, max_items, quality, custom_title, custom_cover)

    cached = _cache_get('feed', cache_key)
    if cached:
        return cached

    videos = []
    title = 'BiliCast Podcast'
    link = 'https://www.bilibili.com/'
    description = ''

    if feed_type == 'up':
        result = api.get_up_videos_all(feed_id, cookie=cookie, max_items=max_items)
        if result['ok']:
            videos = result['data'].get('videos', [])
            title = f'UP主 {feed_id} — BiliCast Podcast'
            link = f'https://space.bilibili.com/{feed_id}'
            total = result['data'].get('total', 0)
            description = f'B站 UP主 {feed_id} 的视频播客（共 {total} 个）'
        else:
            _sys.stderr.write(f'[BiliCast] get_up_videos_all failed: {result}\n')
            # Auto-invalidate cookie on auth errors
            _invalidate_cookie_on_auth_error(result)
    elif feed_type == 'fav':
        result = api.get_fav_videos_all(feed_id, cookie=cookie, max_items=max_items)
        if result['ok']:
            videos = result['data'].get('videos', [])
            info_res = api.get_fav_videos(feed_id, cookie=cookie, page=1, page_size=1)
            fav_title = ''
            if info_res['ok']:
                fav_title = info_res['data'].get('info', {}).get('title', '')
            title = f'{fav_title} — BiliCast Podcast' if fav_title else f'收藏夹 {feed_id} — BiliCast Podcast'
            link = f'https://www.bilibili.com/opensearch/favlist?keyword=&order=fav_time&fid={feed_id}'
            total = result['data'].get('total', 0)
            description = f'B站收藏夹 {feed_id} 的播客（共 {total} 个）'
        else:
            _sys.stderr.write(f'[BiliCast] get_fav_videos_all failed: {result}\n')
            _invalidate_cookie_on_auth_error(result)
    elif feed_type == 'watchlater':
        result = api.get_watch_later_all(cookie=cookie, max_items=max_items)
        if result['ok']:
            videos = result['data'].get('videos', [])
            title = '稍后再看 — BiliCast Podcast'
            link = 'https://www.bilibili.com/'
            total = result['data'].get('total', 0)
            description = f'B站稍后再看列表播客（共 {total} 个）'
        else:
            _sys.stderr.write(f'[BiliCast] get_watch_later_all failed: {result}\n')
            _invalidate_cookie_on_auth_error(result)
    else:
        return None

    if not videos:
        return None

    items = []
    for v in videos:
        bvid = v.get('bvid', '')
        items.append({
            'bvid': bvid,
            'title': v.get('title', 'Untitled'),
            'description': v.get('description') or v.get('desc', ''),
            'pubdate': v.get('pubdate', 0) or v.get('created', 0),
            'duration': v.get('duration', '') or v.get('length', ''),
            'author': v.get('author', '') or v.get('owner', {}).get('name', ''),
            'cover': v.get('pic', ''),
            'size': 0,
        })

    xml = _build_rss(
        title=title,
        link=link,
        description=description,
        items=items,
        base_url=BASE_URL_PLACEHOLDER,
        quality=quality,
        custom_title=custom_title,
        custom_cover=custom_cover,
    )

    _cache_set('feed', cache_key, xml, CACHE_FEED_TTL)
    return xml


# ── Stream Proxy ────────────────────────────────────────────────

# Permissive SSL context for Akamai/B站 CDN (Python 3.13 strict defaults cause SSL errors)
_CDN_SSL_CTX = None

def _get_cdn_ssl_context():
    global _CDN_SSL_CTX
    if _CDN_SSL_CTX is None:
        import ssl
        _CDN_SSL_CTX = ssl.create_default_context()
        _CDN_SSL_CTX.check_hostname = False
        _CDN_SSL_CTX.verify_mode = ssl.CERT_NONE
        try:
            _CDN_SSL_CTX.set_ciphers('DEFAULT:@SECLEVEL=1')
        except Exception:
            pass
    return _CDN_SSL_CTX


def _open_cdn_stream(audio_url, range_header='', cookie='', timeout=60):
    """Open a connection to B站 CDN for audio streaming.
    
    Tries HTTP first (no TLS overhead), falls back to HTTPS with
    permissive SSL context (Python 3.13 strict SSL breaks Akamai CDN).
    """
    import urllib.request, urllib.error
    api = _get_bili_api()
    
    # Try HTTP first (simpler, faster, avoids TLS issues)
    http_url = audio_url.replace('https://', 'http://')
    req = urllib.request.Request(http_url)
    req.add_header('User-Agent', api.DEFAULT_HEADERS['User-Agent'])
    req.add_header('Referer', 'https://www.bilibili.com/')
    if range_header:
        req.add_header('Range', range_header)
    if cookie:
        req.add_header('Cookie', cookie)
    
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.URLError:
        pass  # HTTP might not work, try HTTPS
    
    # Fallback: HTTPS with permissive SSL
    req = urllib.request.Request(audio_url)
    req.add_header('User-Agent', api.DEFAULT_HEADERS['User-Agent'])
    req.add_header('Referer', 'https://www.bilibili.com/')
    if range_header:
        req.add_header('Range', range_header)
    if cookie:
        req.add_header('Cookie', cookie)
    
    return urllib.request.urlopen(req, timeout=timeout, context=_get_cdn_ssl_context())


def serve_audio_stream(bvid):
    """Proxy DASH audio stream from B站 with Range support.
    
    Opens the B站 CDN connection inside the generator for fresh
    connectivity (no timeout between open→read). Returns 404
    synchronously if video/metadata not found.
    
    Query params: ?quality=64|128|320 (default: 64kbps)
    """
    api = _get_bili_api()
    cookie = _get_cookie()
    
    # Parse quality from query string
    quality = request.args.get('quality', '64')

    # Get video info + cid (sync, cached — fast)
    cached_meta = _cache_get('meta', f'info:{bvid}')
    if cached_meta:
        cid = cached_meta.get('cid', 0)
    else:
        info = api.get_video_info(bvid, cookie=cookie)
        if not info['ok']:
            return Response(
                f"Video not found: {info.get('message', 'unknown error')}",
                status=404, content_type='text/plain'
            )
        cid = info['data'].get('cid', 0)
        _cache_set('meta', f'info:{bvid}', {'cid': cid}, CACHE_META_TTL)

    # Get playurl (sync, cached — fast, cache key includes quality)
    cache_pu_key = f'playurl:{bvid}:{cid}:q{quality}'
    cached_pu = _cache_get('meta', cache_pu_key)
    if cached_pu:
        audio_url = cached_pu.get('url', '')
    else:
        audio_url = api.get_best_audio_url(bvid, cid, cookie=cookie, quality=quality)
        if not audio_url:
            return Response('Audio stream not available', status=404, content_type='text/plain')
        _cache_set('meta', cache_pu_key, {'url': audio_url, 'size': 0}, CACHE_PLAYURL_TTL)

    # ── Direct-to-CDN mode ──────────────────────────────────────
    # Hand the client a 302 to B站's freshly-signed audio URL; it then
    # fetches straight from B站's CDN, which natively supports HTTP Range →
    # progressive ("边下边播") playback with zero load on our server.
    # Fallback (BILICAST_DIRECT=0) keeps the Range-aware proxy below.
    if _DIRECT_CDN:
        resp = redirect(audio_url, code=302)
        resp.headers['Accept-Ranges'] = 'bytes'
        resp.headers['Cache-Control'] = 'no-store'
        return resp

    # Parse client Range header (proxy mode)
    range_header = request.headers.get('Range', '')

    # Open upstream eagerly so we can capture status + headers and correctly
    # pass through 206 (Content-Range / Content-Length) for client seeking.
    try:
        cdn_resp = _open_cdn_stream(audio_url, range_header=range_header, cookie=cookie)
    except urllib.error.URLError as e:
        return Response(f'Upstream error: {e}', status=502, content_type='text/plain')
    except Exception:
        return Response('Upstream error', status=502, content_type='text/plain')

    status = cdn_resp.status  # 206 if upstream honored Range, else 200
    resp_headers = {
        'Accept-Ranges': 'bytes',
        'Cache-Control': 'public, max-age=600',
    }
    content_range = cdn_resp.headers.get('Content-Range')
    content_length = cdn_resp.headers.get('Content-Length')
    if status == 206 and content_range:
        resp_headers['Content-Range'] = content_range
        if content_length:
            resp_headers['Content-Length'] = content_length
    else:
        # Upstream returned a full body (Range ignored / unsupported)
        status = 200

    # Stream from the already-open upstream connection
    def generate():
        try:
            with cdn_resp:
                while True:
                    chunk = cdn_resp.read(256 * 1024)
                    if not chunk:
                        break
                    yield chunk
        except Exception:
            # Client disconnected / upstream error — silently stop
            pass

    return Response(
        generate(),
        status=status,
        content_type='audio/mp4',
        headers=resp_headers,
    )


def serve_cover(bvid):
    """Proxy cover image, bypassing B站 referrer check.

    B站 'pic' is often a protocol-relative URL ('//i0.hdslb.com/...') which
    urllib cannot open directly — that used to make this endpoint return 502
    and broke all episode artwork. We normalize it to https and, when Pillow
    is available, re-encode to a square >=1400px JPEG so it satisfies Apple
    Podcasts artwork requirements (square, >=1400x1400, JPEG/PNG).
    """
    api = _get_bili_api()
    cookie = _get_cookie()

    # Get video info for cover URL
    cached = _cache_get('meta', f'cover:{bvid}')
    if cached:
        cover_url = cached.get('url', '')
    else:
        info = api.get_video_info(bvid, cookie=cookie)
        if not info['ok']:
            # Return a placeholder
            return Response(status=404)
        cover_url = info['data'].get('pic', '')
        if cover_url:
            _cache_set('meta', f'cover:{bvid}', {'url': cover_url}, CACHE_META_TTL)

    if not cover_url:
        return Response(status=404)

    # Normalize protocol-relative / insecure URLs — B站 pic is '//host/...'
    if cover_url.startswith('//'):
        cover_url = 'https:' + cover_url
    elif cover_url.startswith('http://'):
        cover_url = 'https://' + cover_url[7:]

    try:
        req = urllib.request.Request(cover_url)
        req.add_header('User-Agent', api.DEFAULT_HEADERS['User-Agent'])
        req.add_header('Referer', 'https://www.bilibili.com/')
        if cookie:
            req.add_header('Cookie', cookie)
        with urllib.request.urlopen(req, timeout=15) as resp:
            img_data = resp.read()
            content_type = resp.headers.get('Content-Type', 'image/jpeg')
    except Exception:
        return Response(status=502)

    # Re-encode to a square >=1400px JPEG for Apple Podcasts compliance.
    try:
        from io import BytesIO
        from PIL import Image
        im = Image.open(BytesIO(img_data)).convert('RGB')
        w, h = im.size
        side = min(w, h)
        left = (w - side) // 2
        top = (h - side) // 2
        im = im.crop((left, top, left + side, top + side))
        im = im.resize((1400, 1400), Image.LANCZOS)
        out = BytesIO()
        im.save(out, format='JPEG', quality=88)
        img_data = out.getvalue()
        content_type = 'image/jpeg'
    except Exception:
        # Pillow missing or decode failed — serve the raw bytes as-is
        pass

    return Response(
        img_data,
        status=200,
        content_type=content_type,
        headers={'Cache-Control': 'public, max-age=86400'},
    )


# ── Flask Route Handlers ────────────────────────────────────────

def handle_feed_bv(bvid):
    """GET /feed/bv/<bvid>.xml?quality=64|128|320"""
    cookie = _get_cookie()
    base_url = _get_base_url()
    quality = request.args.get('quality', '64')
    xml = _build_bv_feed(bvid, cookie, base_url, quality=quality)
    if xml is None:
        return Response('Video not found or requires login', status=404, content_type='text/plain')
    return Response(xml.replace(BASE_URL_PLACEHOLDER, base_url), status=200, content_type='application/rss+xml; charset=utf-8')


def handle_feed_up(uid):
    """GET /feed/up/<uid>.xml?max=N&quality=64|128|320 (0=all, default=0)"""
    cookie = _get_cookie()
    base_url = _get_base_url()
    max_items = _parse_max(request)
    quality = request.args.get('quality', '64')
    xml = _build_playlist_feed('up', uid, cookie, base_url, max_items=max_items, quality=quality)
    if xml is None:
        return Response('UP主视频列表获取失败，可能需要登录', status=404, content_type='text/plain')
    return Response(xml.replace(BASE_URL_PLACEHOLDER, base_url), status=200, content_type='application/rss+xml; charset=utf-8')


def handle_feed_fav(media_id):
    """GET /feed/fav/<media_id>.xml?max=N&quality=64|128|320 (0=all, default=0)"""
    cookie = _get_cookie()
    base_url = _get_base_url()
    max_items = _parse_max(request)
    quality = request.args.get('quality', '64')
    xml = _build_playlist_feed('fav', media_id, cookie, base_url, max_items=max_items, quality=quality)
    if xml is None:
        return Response('收藏夹获取失败，可能需要登录', status=404, content_type='text/plain')
    return Response(xml.replace(BASE_URL_PLACEHOLDER, base_url), status=200, content_type='application/rss+xml; charset=utf-8')


def handle_feed_watchlater():
    """GET /feed/watchlater.xml?max=N&quality=64|128|320 (0=all, default=0)"""
    cookie = _get_cookie()
    base_url = _get_base_url()
    max_items = _parse_max(request)
    quality = request.args.get('quality', '64')
    xml = _build_playlist_feed('watchlater', '', cookie, base_url, max_items=max_items, quality=quality)
    if xml is None:
        return Response('稍后再看获取失败，可能需要登录', status=404, content_type='text/plain')
    return Response(xml.replace(BASE_URL_PLACEHOLDER, base_url), status=200, content_type='application/rss+xml; charset=utf-8')


def _parse_ncm_url(url):
    """Return a NetEase djradio (podcast) id if `url` is a music.163.com
    djradio link, else None. Accepts hash (#/djradio?id=) and path forms."""
    if not url or 'music.163.com' not in url:
        return None
    if 'djradio' not in url and '/radio/' not in url:
        return None
    m = re.search(r'[?&]id=(\d+)', url)
    if m:
        return int(m.group(1))
    m = re.search(r'/djradio/(\d+)', url)
    if m:
        return int(m.group(1))
    return None


def handle_discover(url, quality='64'):
    """Parse a URL and return feed metadata.
    Used by /api/bilicast/generate in app.py.
    Supports Bilibili sources and NetEase Cloud Music djradio links.
    Returns dict with type, id, title, feed_url.
    """
    # ── NetEase Cloud Music (third-party source) ──
    ncm_id = _parse_ncm_url(url)
    if ncm_id is not None:
        from . import netease
        try:
            info = netease.get_radio_info(ncm_id)
        except Exception as e:
            import sys
            sys.stderr.write(f'[BiliCast] NetEase discover error: {e}\n')
            return {'ok': False, 'message': f'网易云电台解析失败：{e}', 'code': -1}
        base_url = _get_base_url()
        return {
            'ok': True,
            'type': 'ncm',
            'id': str(ncm_id),
            'title': info.get('name') or f'网易云电台 {ncm_id}',
            'feed_url': f'{base_url}/feed/ncm/{ncm_id}.xml?quality={quality}',
            'item_count': info.get('count', 0),
            'quality': quality,
        }

    api = _get_bili_api()
    cookie = _get_cookie()
    base_url = _get_base_url()

    info = api.resolve_url(url, cookie=cookie)
    if not info.get('ok'):
        # Forward the full error info including code for debugging
        return {
            'ok': False,
            'message': info.get('message', '无法识别该链接'),
            'code': info.get('code', -1),
        }

    rtype = info['type']
    rid = info['id']
    title = info.get('title', '')

    feed_url = ''
    item_count = 0
    
    if rtype == 'bv':
        feed_url = f'{base_url}/feed/bv/{rid}.xml?quality={quality}'
        item_count = 1
    elif rtype == 'uid':
        feed_url = f'{base_url}/feed/up/{rid}.xml?quality={quality}'
        # Get count
        result = api.get_up_videos(rid, cookie=cookie, page_size=1)
        if result['ok']:
            item_count = result['data'].get('total', 0)
    elif rtype == 'fav':
        feed_url = f'{base_url}/feed/fav/{rid}.xml?quality={quality}'
    elif rtype == 'watchlater':
        feed_url = f'{base_url}/feed/watchlater.xml?quality={quality}'

    return {
        'ok': True,
        'type': rtype,
        'id': rid,
        'title': title,
        'feed_url': feed_url,
        'item_count': item_count,
        'quality': quality,
    }


# ── Init ────────────────────────────────────────────────────────

_init_cache_table()
_start_feed_cache_sweeper()
