"""QR Code Cookie Management for BiliRSS
MySQL-backed B站 cookie storage with B站 official QR login + manual fallback.

Primary Flow (B站 Official QR Login):
  1. Desktop calls create_bili_qr_session(ip) → gets qrcode_key + bili_url
  2. QR code shows B站 official login URL (scannable by 哔哩哔哩 App)
  3. User scans with B站 App → confirms login on phone
  4. Desktop polls poll_bili_qr_session(qrcode_key) → B站 returns cookies
  5. Cookies auto-saved to MySQL with 30-day TTL
  6. Cookie expires → show QR again

Manual Fallback (paste cookie):
  1. Desktop calls create_session(ip) → gets token
  2. QR points to /qr/capture?token=xxx
  3. Phone opens capture page → user pastes cookie → submit_cookie()
"""
import os
import uuid
import hashlib
import time
import pymysql
import requests
from datetime import datetime, timedelta

# ── MySQL Config ──────────────────────────────────────────────
MYSQL_HOST = os.environ.get('BRSS_MYSQL_HOST', 'mysql.example.com')
MYSQL_PORT = int(os.environ.get('BRSS_MYSQL_PORT', '23946'))
MYSQL_USER = os.environ.get('BRSS_MYSQL_USER', 'root')
MYSQL_PASSWORD = os.environ.get('BRSS_MYSQL_PASSWORD', 'CHANGE_ME_BEFORE_DEPLOY')  # 默认值仅为占位符；部署请通过 BRSS_MYSQL_PASSWORD 注入真实密码
MYSQL_DB = os.environ.get('BRSS_MYSQL_DB', 'brss')

# Cookie TTL: 7 days default (B站 SESSDATA typically invalidates sooner)
# B站 session cookies are NOT purely time-based — IP changes, security policies,
# and device fingerprint mismatches can invalidate them much earlier.
COOKIE_TTL_DAYS = int(os.environ.get('BRSS_COOKIE_TTL_DAYS', '7'))
# QR session TTL: 5 minutes before QR expires
SESSION_TIMEOUT_MINUTES = int(os.environ.get('BRSS_QR_TIMEOUT_MINUTES', '5'))

TABLE_NAME = 'bili_cookies'


def _get_conn():
    """Thread-safe MySQL connection with auto-reconnect."""
    conn = pymysql.connect(
        host=MYSQL_HOST,
        port=MYSQL_PORT,
        user=MYSQL_USER,
        password=MYSQL_PASSWORD,
        database=MYSQL_DB,
        charset='utf8mb4',
        autocommit=True,
        connect_timeout=5,
    )
    return conn


def init_table():
    """Create the bili_cookies table if not exists. Idempotent."""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(f"""
                CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    session_token VARCHAR(64) UNIQUE NOT NULL,
                    client_ip VARCHAR(45) NOT NULL DEFAULT '',
                    cookie TEXT NOT NULL,
                    nickname VARCHAR(128) DEFAULT '',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    expires_at DATETIME,
                    INDEX idx_ip (client_ip),
                    INDEX idx_token (session_token),
                    INDEX idx_expires (expires_at)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)
    finally:
        conn.close()


# Auto-init on import (graceful degradation if MySQL is unreachable at boot)
try:
    init_table()
except Exception as e:
    import sys
    sys.stderr.write(f'[qr_cookie] init_table failed (MySQL unavailable?): {e}\n')


# ── Session Management ────────────────────────────────────────

def create_session(client_ip):
    """Create a new QR session for an IP. Returns session token (16-char hex).
    
    Cleans up expired pending sessions for this IP before creating new one.
    """
    token = hashlib.md5(
        f'{client_ip}:{uuid.uuid4()}:{datetime.now().isoformat()}'.encode()
    ).hexdigest()[:16]

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            # Purge expired pending sessions for this IP
            cur.execute(
                f"DELETE FROM {TABLE_NAME} WHERE client_ip = %s AND cookie = '' AND expires_at < NOW()",
                (client_ip,)
            )
            # Create pending session
            session_expires = datetime.now() + timedelta(minutes=SESSION_TIMEOUT_MINUTES)
            cur.execute(
                f"INSERT INTO {TABLE_NAME} (session_token, client_ip, cookie, expires_at) VALUES (%s, %s, '', %s)",
                (token, client_ip, session_expires)
            )
        return token
    finally:
        conn.close()


def check_session(token):
    """Check QR session status.
    
    Returns:
        {'status': 'pending'|'submitted'|'expired', 'nickname': str}
    """
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT cookie, nickname, expires_at FROM {TABLE_NAME} WHERE session_token = %s",
                (token,)
            )
            row = cur.fetchone()
            if not row:
                return {'status': 'expired', 'nickname': ''}

            cookie, nickname, expires_at = row
            if cookie:
                return {'status': 'submitted', 'nickname': nickname or ''}

            # Check if session is still pending (not timed out)
            if expires_at and expires_at > datetime.now():
                return {'status': 'pending', 'nickname': ''}

            return {'status': 'expired', 'nickname': ''}
    finally:
        conn.close()


# ── Cookie CRUD ───────────────────────────────────────────────

def submit_cookie(token, cookie_str, client_ip, nickname=''):
    """Submit a B站 cookie for a pending session token.
    
    Returns True if submission succeeded, False if session expired/invalid.
    """
    if not cookie_str or not cookie_str.strip():
        return False

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            # Verify session is pending and not expired
            cur.execute(
                f"SELECT id FROM {TABLE_NAME} WHERE session_token = %s AND cookie = '' AND expires_at > NOW()",
                (token,)
            )
            row = cur.fetchone()
            if not row:
                return False

            # Store cookie with 30-day TTL
            cookie_expires = datetime.now() + timedelta(days=COOKIE_TTL_DAYS)
            cur.execute(
                f"""UPDATE {TABLE_NAME}
                    SET cookie = %s, client_ip = %s, nickname = %s, expires_at = %s
                    WHERE session_token = %s""",
                (cookie_str.strip(), client_ip, nickname[:128] if nickname else '', cookie_expires, token)
            )
        return True
    finally:
        conn.close()


# ── Cookie cleaning ─────────────────────────────────────────────

_COOKIE_ATTR_KEYS = {
    'Expires', 'Path', 'Domain', 'Max-Age', 'HttpOnly', 'Secure',
    'SameSite', 'first_domain',
}


def _clean_cookie(cookie_str):
    """Remove cookie HTTP attributes that were incorrectly included as name=value pairs."""
    if not cookie_str:
        return cookie_str
    parts = cookie_str.split('; ')
    clean = [p for p in parts if '=' in p and p.split('=', 1)[0] not in _COOKIE_ATTR_KEYS]
    return '; '.join(clean)


def get_valid_cookie(client_ip):
    """Get the latest valid cookie for an IP.
    
    Returns (cookie_str, nickname) or (None, None) if no valid cookie.
    Cleans up expired cookies on each call.
    
    Degrades gracefully to (None, None) when MySQL is unreachable so that a
    DB outage never crashes a request that only needs an optional cookie.
    """
    try:
        conn = _get_conn()
    except Exception as e:
        import sys
        sys.stderr.write(
            f'[qr_cookie] get_valid_cookie: MySQL unavailable, returning no cookie: {e}\n'
        )
        return None, None
    try:
        with conn.cursor() as cur:
            # Clean expired cookies
            cur.execute(f"DELETE FROM {TABLE_NAME} WHERE expires_at < NOW() AND cookie != ''")
            # Fetch latest valid
            cur.execute(
                f"""SELECT cookie, nickname FROM {TABLE_NAME}
                    WHERE client_ip = %s AND cookie != '' AND expires_at > NOW()
                    ORDER BY created_at DESC LIMIT 1""",
                (client_ip,)
            )
            row = cur.fetchone()
            if row:
                return _clean_cookie(row[0]), row[1] or ''
    except Exception as e:
        import sys
        sys.stderr.write(f'[qr_cookie] get_valid_cookie query error: {e}\n')
        return None, None
    finally:
        conn.close()
    return None, None


def get_cookie_status(client_ip):
    """Get cookie status summary for an IP.
    
    Returns:
        {
            'has_cookie': bool,
            'nickname': str,
            'expires_at': 'YYYY-MM-DD HH:MM:SS' or '',
            'days_left': int
        }
    """
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""SELECT cookie, nickname, expires_at FROM {TABLE_NAME}
                    WHERE client_ip = %s AND cookie != '' AND expires_at > NOW()
                    ORDER BY created_at DESC LIMIT 1""",
                (client_ip,)
            )
            row = cur.fetchone()
            if row:
                _, nickname, expires_at = row
                days_left = (expires_at - datetime.now()).days if expires_at else 0
                return {
                    'has_cookie': True,
                    'nickname': nickname or '',
                    'expires_at': expires_at.strftime('%Y-%m-%d %H:%M:%S') if expires_at else '',
                    'days_left': max(0, days_left),
                }
    finally:
        conn.close()
    return {'has_cookie': False, 'nickname': '', 'expires_at': '', 'days_left': 0}


def invalidate_cookie(client_ip):
    """Force-expire all cookies for an IP (e.g., when B站 returns auth error)."""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE {TABLE_NAME} SET expires_at = NOW() WHERE client_ip = %s AND cookie != '' AND expires_at > NOW()",
                (client_ip,)
            )
    finally:
        conn.close()


# Cookie verification cooldown tracker
_LAST_VERIFY = {}  # ip → last B站 nav API verify timestamp
_VERIFY_COOLDOWN = 3600  # seconds (1 hour) between verifications


def get_verified_cookie(client_ip):
    """Get valid cookie for IP, with periodic B站 verification to detect stale cookies.
    
    First looks up MySQL. If found and not verified recently (within 1 hour),
    does a quick B站 nav API check to confirm the cookie is still valid.
    If B站 says invalid, auto-cleans and returns None.
    
    This catches B站-side expiration (e.g. IP change, security flags) that 
    happens before our local TTL.
    
    Returns (cookie_str, nickname) or (None, None).
    """
    cookie_str, nickname = get_valid_cookie(client_ip)
    if not cookie_str:
        return None, None

    # Skip verification if checked recently
    now = time.time()
    if client_ip in _LAST_VERIFY and (now - _LAST_VERIFY[client_ip]) < _VERIFY_COOLDOWN:
        return cookie_str, nickname

    _LAST_VERIFY[client_ip] = now

    # Quick B站 verification
    verify = verify_cookie(cookie_str)
    if verify['valid']:
        # Update nickname if it changed (best-effort; never crash on DB error)
        if verify.get('nickname') and verify['nickname'] != nickname:
            try:
                conn = _get_conn()
                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            f"UPDATE {TABLE_NAME} SET nickname = %s WHERE client_ip = %s AND cookie = %s",
                            (verify['nickname'], client_ip, cookie_str)
                        )
                finally:
                    conn.close()
            except Exception as e:
                import sys
                sys.stderr.write(f'[qr_cookie] nickname update failed (non-fatal): {e}\n')
        return cookie_str, verify.get('nickname', nickname)

    # Cookie is invalid — auto-clean
    invalidate_cookie(client_ip)
    return None, None


def get_cookie_health(client_ip):
    """Check cookie health without consuming B站 API quota.
    
    Returns:
        {'healthy': True/False, 'nickname': str, 'hours_left': int, 'last_error': str}
    """
    cookie_str, nickname = get_valid_cookie(client_ip)
    if not cookie_str:
        return {'healthy': False, 'nickname': '', 'hours_left': 0, 'last_error': '无有效 Cookie，请扫码登录'}

    # Just report what we have without hitting B站 API
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT TIMESTAMPDIFF(HOUR, NOW(), expires_at) FROM {TABLE_NAME} WHERE client_ip = %s AND cookie != '' AND expires_at > NOW() ORDER BY created_at DESC LIMIT 1",
                (client_ip,)
            )
            row = cur.fetchone()
            hours_left = max(0, row[0]) if row else 0
    finally:
        conn.close()

    return {
        'healthy': True,
        'nickname': nickname,
        'hours_left': hours_left,
        'last_error': '',
    }


# ── B站 Official QR Login ─────────────────────────────────────

BILI_QR_GENERATE_URL = 'https://passport.bilibili.com/x/passport-login/web/qrcode/generate'
BILI_QR_POLL_URL = 'https://passport.bilibili.com/x/passport-login/web/qrcode/poll'

BILI_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
    'Referer': 'https://www.bilibili.com/',
    'Accept': 'application/json, text/plain, */*',
    'Accept-Language': 'zh-CN,zh;q=0.9',
}

BILI_NAV_URL = 'https://api.bilibili.com/x/web-interface/nav'


def verify_cookie(cookie_str):
    """Verify a B站 cookie by calling /x/web-interface/nav.
    
    Returns:
        {'valid': True, 'nickname': str, 'mid': int, 'level': int}
        {'valid': False, 'reason': str}
    """
    if not cookie_str or not cookie_str.strip():
        return {'valid': False, 'reason': 'Cookie 为空'}

    try:
        resp = requests.get(
            BILI_NAV_URL,
            headers={**BILI_HEADERS, 'Cookie': cookie_str.strip()},
            timeout=10,
        )
        data = resp.json()
    except requests.RequestException as e:
        return {'valid': False, 'reason': f'B站 API 不可达: {str(e)}'}
    except Exception as e:
        return {'valid': False, 'reason': f'验证异常: {str(e)}'}

    if data.get('code') == 0:
        user = data.get('data', {})
        is_login = user.get('isLogin', False)
        if is_login:
            return {
                'valid': True,
                'nickname': user.get('uname', ''),
                'mid': int(user.get('mid', 0)),
                'level': int(user.get('level_info', {}).get('current_level', 0)),
            }
        else:
            return {'valid': False, 'reason': 'Cookie 无效（未登录状态）'}
    elif data.get('code') == -101:
        return {'valid': False, 'reason': 'Cookie 已过期（需要重新登录）'}
    else:
        return {'valid': False, 'reason': f"B站返回异常: code={data.get('code')} {data.get('message', '')}"}


def create_bili_qr_session(client_ip):
    """Create a B站 official QR login session.
    
    Calls B站 /qrcode/generate API, stores qrcode_key in MySQL,
    returns the qrcode_key and the B站 login URL for QR rendering.
    
    Returns:
        {'ok': True, 'qrcode_key': str, 'bili_url': str}
        {'ok': False, 'error': str}
    """
    try:
        resp = requests.get(
            BILI_QR_GENERATE_URL,
            params={
                'source': 'main_mini',
                'go_url': 'https://m.bilibili.com',
            },
            headers=BILI_HEADERS,
            timeout=10,
        )
        data = resp.json()
        if data.get('code') != 0:
            return {'ok': False, 'error': f"B站接口异常: {data.get('message', 'unknown')}"}

        qrcode_key = data['data']['qrcode_key']
        bili_url = data['data']['url']

        # Store session in MySQL (use qrcode_key as session_token)
        conn = _get_conn()
        try:
            with conn.cursor() as cur:
                # Purge expired pending sessions for this IP
                cur.execute(
                    f"DELETE FROM {TABLE_NAME} WHERE client_ip = %s AND cookie = '' AND expires_at < NOW()",
                    (client_ip,)
                )
                session_expires = datetime.now() + timedelta(minutes=SESSION_TIMEOUT_MINUTES)
                cur.execute(
                    f"INSERT INTO {TABLE_NAME} (session_token, client_ip, cookie, expires_at) VALUES (%s, %s, '', %s)",
                    (qrcode_key, client_ip, session_expires)
                )
        finally:
            conn.close()

        return {
            'ok': True,
            'qrcode_key': qrcode_key,
            'bili_url': bili_url,
        }

    except requests.RequestException as e:
        return {'ok': False, 'error': f'网络请求失败: {str(e)}'}
    except Exception as e:
        return {'ok': False, 'error': f'MySQL 错误: {str(e)}'}


def poll_bili_qr_session(qrcode_key):
    """Poll B站 QR scan status and auto-capture cookie when confirmed.
    
    B站 poll response status codes:
        86101 — 未扫码 (pending)
        86090 — 已扫码未确认 (scanned, waiting for tap)
        86038 — 二维码已过期 (expired)
        0     — 登录确认成功 (confirmed, Set-Cookie returned)
    
    Returns:
        {'status': 'pending'|'scanned'|'confirmed'|'expired'|'error',
         'nickname': str}
    """
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            # ── Priority 1: already confirmed (cookie already saved) ──
            cur.execute(
                f"SELECT nickname FROM {TABLE_NAME} WHERE session_token = %s AND cookie != '' AND expires_at > NOW()",
                (qrcode_key,)
            )
            row = cur.fetchone()
            if row:
                return {'status': 'confirmed', 'nickname': row[0] or ''}

            # ── Priority 2: still pending (cookie empty, not expired) ──
            cur.execute(
                f"SELECT id FROM {TABLE_NAME} WHERE session_token = %s AND cookie = '' AND expires_at > NOW()",
                (qrcode_key,)
            )
            if not cur.fetchone():
                return {'status': 'expired', 'nickname': ''}
    finally:
        conn.close()

    try:
        session = requests.Session()
        session.headers.update(BILI_HEADERS)
        resp = session.get(BILI_QR_POLL_URL, params={'qrcode_key': qrcode_key}, timeout=10)
        data = resp.json()

        if data.get('code') != 0:
            return {'status': 'error', 'nickname': data.get('message', '')}

        inner_code = data['data'].get('code', -1)

        if inner_code == 86101:  # 未扫码
            return {'status': 'pending', 'nickname': ''}

        elif inner_code == 86090:  # 已扫码未确认
            return {'status': 'scanned', 'nickname': ''}

        elif inner_code == 86038:  # 二维码过期
            conn = _get_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        f"UPDATE {TABLE_NAME} SET expires_at = NOW() WHERE session_token = %s",
                        (qrcode_key,)
                    )
            finally:
                conn.close()
            return {'status': 'expired', 'nickname': ''}

        elif inner_code == 0:  # 登录确认成功
            # B站 qrcode/poll code=0 returns a cross-domain login URL in data.url
            # The URL contains all login cookies as query parameters, e.g.:
            #   passport.biligame.com/.../crossDomain?DedeUserID=xxx&SESSDATA=xxx&bili_jct=xxx&...
            cookie_parts = []
            added_keys = set()

            # Method 1: Extract cookies from data.url query string (primary source)
            cross_url = data.get('data', {}).get('url', '')
            # Cookie attribute keys to skip (not real cookies, just HTTP Set-Cookie attributes)
            _COOKIE_ATTRS = {
                'gourl', 'goto', 'from', 'callback',
                'Expires', 'Path', 'Domain', 'Max-Age', 'HttpOnly', 'Secure',
                'SameSite', 'first_domain',
            }
            if cross_url:
                from urllib.parse import urlparse, unquote
                parsed = urlparse(cross_url)
                if parsed.query:
                    for part in parsed.query.split('&'):
                        if '=' in part:
                            key, value = part.split('=', 1)
                            if key in _COOKIE_ATTRS:
                                continue
                            cookie_parts.append(f'{key}={unquote(value)}')
                            added_keys.add(key)

            # Method 2: Also collect any Set-Cookie headers from the poll response
            for cookie in session.cookies:
                c = f'{cookie.name}={cookie.value}'
                if cookie.name not in added_keys:
                    cookie_parts.append(c)
                    added_keys.add(cookie.name)

            # Method 3: Visit cross-domain URL to collect additional cookies via redirects
            if cross_url:
                try:
                    # Use a fresh session with proper headers to follow redirects
                    # Don't allow redirects — manually follow to capture intermediate cookies
                    cross_session = requests.Session()
                    cross_session.headers.update(BILI_HEADERS)
                    cross_session.get(cross_url, timeout=15, allow_redirects=True)
                    for cookie in cross_session.cookies:
                        if cookie.name not in added_keys:
                            cookie_parts.append(f'{cookie.name}={cookie.value}')
                            added_keys.add(cookie.name)
                except Exception:
                    pass  # Non-fatal: query-string cookies are usually sufficient

            cookie_str = '; '.join(cookie_parts)

            if not cookie_str:
                return {'status': 'error', 'nickname': 'Cookie 为空'}

            # ── Verify cookie before saving ──
            verify = verify_cookie(cookie_str)
            if not verify['valid']:
                return {
                    'status': 'error',
                    'nickname': f'Cookie 验证失败: {verify["reason"]}',
                }

            nickname = verify.get('nickname', '')
            mid = verify.get('mid', 0)

            # Save to MySQL
            conn = _get_conn()
            try:
                cookie_expires = datetime.now() + timedelta(days=COOKIE_TTL_DAYS)
                with conn.cursor() as cur:
                    cur.execute(
                        f"""UPDATE {TABLE_NAME}
                            SET cookie = %s, nickname = %s, expires_at = %s
                            WHERE session_token = %s""",
                        (cookie_str, nickname, cookie_expires, qrcode_key)
                    )
                    # Also clean up old cookies for the same IP
                    cur.execute(
                        f"""UPDATE {TABLE_NAME}
                            SET expires_at = NOW()
                            WHERE client_ip = (SELECT client_ip FROM (SELECT client_ip FROM {TABLE_NAME} WHERE session_token = %s) AS t)
                              AND session_token != %s
                              AND cookie != '' AND expires_at > NOW()""",
                        (qrcode_key, qrcode_key)
                    )
            finally:
                conn.close()

            return {
                'status': 'confirmed',
                'nickname': nickname,
                'mid': mid,
                'level': verify.get('level', 0),
            }

        else:
            return {'status': 'error', 'nickname': f'未知状态码: {inner_code}'}

    except requests.RequestException as e:
        return {'status': 'error', 'nickname': str(e)}
    except Exception as e:
        return {'status': 'error', 'nickname': str(e)}


# ── BiliCast Link Management ──────────────────────────────────

LINK_TABLE = 'bilicast_links'
LINK_TTL_DAYS = 7  # Generated links expire after 7 days


def _init_link_table():
    """Create bilicast_links table if not exists."""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(f"""
                CREATE TABLE IF NOT EXISTS {LINK_TABLE} (
                    id VARCHAR(64) PRIMARY KEY,
                    link_type VARCHAR(16) NOT NULL,
                    user_input VARCHAR(256) NOT NULL,
                    feed_url VARCHAR(512) NOT NULL,
                    quality VARCHAR(16) DEFAULT '64',
                    title VARCHAR(256) DEFAULT '',
                    item_count INT DEFAULT 0,
                    custom_title VARCHAR(256) DEFAULT '',
                    custom_cover VARCHAR(512) DEFAULT '',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    expires_at DATETIME,
                    INDEX idx_expires (expires_at)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)
            # Migration: add new columns if missing (for existing databases)
            for col, col_def in [
                ('custom_title', "VARCHAR(256) DEFAULT ''"),
                ('custom_cover', "VARCHAR(512) DEFAULT ''"),
            ]:
                try:
                    cur.execute(f"ALTER TABLE {LINK_TABLE} ADD COLUMN {col} {col_def}")
                except Exception:
                    pass  # Column already exists
            conn.commit()
    finally:
        conn.close()


def migrate_uid_to_up():
    """一次性迁移：早期 UP 主以 'uid_<id>' 存储，而 feed 路由与缓存键统一使用 'up_'。
    不统一的话，feed 读取的 link_key（up_<id>）与存储的 link_id（uid_<id>）不匹配，
    自定义标题/封面永远读不到，缓存失效也删不到对应行。启动时把存量 uid_ 改成 up_。
    """
    try:
        conn = _get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(f"SELECT id FROM {LINK_TABLE} WHERE id LIKE 'uid_%'")
                rows = cur.fetchall()
                for (oid,) in rows:
                    nid = 'up_' + oid[4:]
                    cur.execute(f"SELECT 1 FROM {LINK_TABLE} WHERE id = %s", (nid,))
                    if cur.fetchone():
                        # 已存在 up_ 记录，删除孤儿 uid_ 行
                        cur.execute(f"DELETE FROM {LINK_TABLE} WHERE id = %s", (oid,))
                    else:
                        cur.execute(f"UPDATE {LINK_TABLE} SET id = %s WHERE id = %s", (nid, oid))
                conn.commit()
        finally:
            conn.close()
    except Exception as e:
        import sys
        sys.stderr.write(f'[qr_cookie] migrate_uid_to_up failed (MySQL unavailable?): {e}\n')


try:
    _init_link_table()
    migrate_uid_to_up()
except Exception as e:
    import sys
    sys.stderr.write(f'[qr_cookie] init failed (MySQL unavailable?): {e}\n')


def _extract_feed_path(feed_url):
    """Extract relative path from a feed URL, e.g. http://host/feed/bv/BV.xml → /feed/bv/BV.xml"""
    if not feed_url:
        return ''
    if '://' in feed_url:
        # Full URL: split after the 3rd '/' (after http://host)
        return '/' + feed_url.split('/', 3)[-1]
    # Already a path
    return feed_url if feed_url.startswith('/') else '/' + feed_url


def save_bilicast_link(link_id, link_type, user_input, feed_url, quality, title, item_count=0):
    """Save or update a BiliCast generated link.
    
    feed_url is converted to a relative path (e.g. /feed/bv/BVxxx.xml)
    before storage, so the link works regardless of which IP/hostname
    the server is accessed from.
    """
    feed_path = _extract_feed_path(feed_url)
    conn = _get_conn()
    try:
        expires_at = datetime.now() + timedelta(days=LINK_TTL_DAYS)
        with conn.cursor() as cur:
            cur.execute(
                f"""INSERT INTO {LINK_TABLE} (id, link_type, user_input, feed_url, quality, title, item_count, expires_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        feed_url = VALUES(feed_url), quality = VALUES(quality),
                        title = VALUES(title), item_count = VALUES(item_count),
                        expires_at = VALUES(expires_at), created_at = NOW()""",
                (link_id, link_type, user_input, feed_path, quality, title, item_count, expires_at)
            )
    finally:
        conn.close()


def get_bilicast_links():
    """Get all active (non-expired) BiliCast links."""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            # Clean expired
            cur.execute(f"DELETE FROM {LINK_TABLE} WHERE expires_at < NOW()")
            # Fetch active links, newest first
            cur.execute(
                f"""SELECT id, link_type, user_input, feed_url, quality, title, item_count,
                           custom_title, custom_cover,
                           created_at, expires_at
                    FROM {LINK_TABLE} WHERE expires_at > NOW()
                    ORDER BY created_at DESC"""
            )
            rows = cur.fetchall()
            result = []
            for row in rows:
                feed_path = row[3]
                # Normalize: handle both legacy full URLs and new paths
                feed_path = _extract_feed_path(feed_path)
                result.append({
                    'id': row[0],
                    'type': row[1],
                    'input': row[2],
                    'feed_path': feed_path,
                    'feed_url': feed_path,  # backwards compat, will be overwritten by API layer
                    'quality': row[4],
                    'title': row[5],
                    'item_count': row[6],
                    'custom_title': row[7] or '',
                    'custom_cover': row[8] or '',
                    'cached_at': row[9].strftime('%Y-%m-%d %H:%M') if row[9] else '',
                    'expires_at': row[10].strftime('%Y-%m-%d %H:%M') if row[10] else '',
                })
            return result
    finally:
        conn.close()


def get_bilicast_link(link_id):
    """Get a single BiliCast link by ID. Returns dict or None."""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""SELECT id, link_type, user_input, feed_url, quality, title, item_count,
                           custom_title, custom_cover, created_at, expires_at
                    FROM {LINK_TABLE} WHERE id = %s""",
                (link_id,)
            )
            row = cur.fetchone()
            if not row:
                return None
            feed_path = _extract_feed_path(row[3])
            return {
                'id': row[0],
                'type': row[1],
                'input': row[2],
                'feed_path': feed_path,
                'quality': row[4],
                'title': row[5],
                'item_count': row[6],
                'custom_title': row[7] or '',
                'custom_cover': row[8] or '',
                'cached_at': row[9].strftime('%Y-%m-%d %H:%M') if row[9] else '',
                'expires_at': row[10].strftime('%Y-%m-%d %H:%M') if row[10] else '',
            }
    finally:
        conn.close()


def update_bilicast_link(link_id, custom_title=None, custom_cover=None):
    """Update custom title and/or cover for a BiliCast link.
    
    Passing None for a field leaves it unchanged.
    Passing '' (empty string) clears the custom value.
    """
    updates = []
    params = []
    if custom_title is not None:
        updates.append('custom_title = %s')
        params.append(custom_title)
    if custom_cover is not None:
        updates.append('custom_cover = %s')
        params.append(custom_cover)
    if not updates:
        return False
    
    params.append(link_id)
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE {LINK_TABLE} SET {', '.join(updates)} WHERE id = %s",
                params
            )
            return cur.rowcount > 0
    finally:
        conn.close()


def delete_bilicast_link(link_id):
    """Delete a BiliCast link."""
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(f"DELETE FROM {LINK_TABLE} WHERE id = %s", (link_id,))
    finally:
        conn.close()
