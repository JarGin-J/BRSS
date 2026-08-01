#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""desensitize.py — 生成脱敏上传副本（用于推送到 Gitee / 部署）

用法：
    python desensitize.py                 # 默认镜像到 ~/Desktop/BRSS（可用环境变量 BRSS_DESKTOP_DST 覆盖）
    python desensitize.py D:/some/path    # 指定目标目录

做了什么：
    1. 完整镜像项目目录，但排除 .venv / .git / .idea / __pycache__ / .env /
       local_data / deploy/history / .workbuddy / workbuddy-context
       / build / dist / *.pyc / *.spec 等冗余或敏感项；
       （deploy/dist 会随副本一起分发：其中的 EXE 为已脱敏构建版本，
        并会对二进制做敏感字节串扫描校验；config.ini 与 .env.example 均为占位符）
    2. 源码中的敏感项（DELETE_SECRET_KEY、MySQL 密码、云数据库地址）已改为
       「环境变量 + 占位符默认值」；镜像时还会把真实云数据库域名
       （*.sql.tencentcdb.com 等）替换成 mysql.example.com，确保副本零真实地址；
    3. 真实密钥只存在于本机被 .gitignore 忽略的 .env，本脚本明确不复制 .env；
    4. 镜像后做「回归扫描」：若目标副本中仍出现「非占位符的硬编码密钥/密码」
       （即有人把真实值写回代码默认值）或误带 .env，则报错退出，防止密钥泄露。

结果：目标副本即为「脱敏副本」，可直接 git push 到 Gitee 或用于部署，
      服务器侧通过环境变量（BRSS_DELETE_SECRET_KEY / BRSS_MYSQL_PASSWORD /
      BILI_RSS_BASE_URL）注入真实值即可正常运行。
"""
import os
import re
import shutil
import sys
import getpass

SRC = os.path.dirname(os.path.abspath(__file__))
# 默认目标目录：当前用户桌面下的 BRSS 文件夹（不硬编码任何具体用户名，
# 以便脚本随仓库公开后在任何机器上都能用；也可用环境变量 BRSS_DESKTOP_DST 覆盖）。
DEFAULT_DST = os.environ.get('BRSS_DESKTOP_DST') or os.path.expanduser('~/Desktop/BRSS')

# 需排除的目录（支持嵌套路径，如 deploy/history）
EXCLUDE_DIRS = {
    '.venv', '.git', '.idea', '__pycache__', 'local_data', 'build',
    'deploy/history', '.workbuddy', 'workbuddy-context',
}
EXCLUDE_FILES = {'.env'}          # 仅排除本地真实 .env；.env.example 会保留
EXCLUDE_EXT = {'.pyc', '.pyo', '.spec'}
# 二进制文件（跳过文本替换，单独做敏感字节串扫描）
_BINARY_EXT = {'.exe', '.dll', '.pyd', '.bin', '.so', '.dylib'}
# 二进制中禁止出现的真实信息字节串
_FORBIDDEN_BIN = [
    b'tencentcdb', b'gz-cynosdb', b'jiajin0920', b'your-server-ip-or-domain',
    b'040807', b'foxmail', b'jiajinol', b'Desktop/BRSS',
    b'C:/Users/你的用户名', b'/c/Users/你的用户名',
]

# 回归检测（不嵌入真实密钥，仅检测「非占位符的硬编码」模式）
# 负向预查排除：值以双引号开头（模板字符串假阳性）或以占位符开头
_KEY_LITERAL_RE = re.compile(r"DELETE_SECRET_KEY\s*=\s*'(?!\x22|CHANGE_ME_BEFORE_DEPLOY)[^']{8,}'")
_PW_DEFAULT_RE = re.compile(r"BRSS_MYSQL_PASSWORD'\s*,\s*'(?!\x22|CHANGE_ME_BEFORE_DEPLOY)[^']{4,}'\s*\)")
# 云数据库真实域名（如腾讯云 CynosDB 实例 mysql.example.com），
# 镜像时替换为占位符，确保脱敏副本不含真实云资源地址。
CLOUD_DB_RE = re.compile(r'[A-Za-z0-9._-]+\.sql\.tencentcdb\.com')


def _is_excluded(root, name, src):
    if name in EXCLUDE_FILES:
        return True
    if os.path.splitext(name)[1].lower() in EXCLUDE_EXT:
        return True
    rel = os.path.relpath(root, src).replace(os.sep, '/')
    if name in EXCLUDE_DIRS:
        return True
    if (rel + '/' + name) in EXCLUDE_DIRS:
        return True
    return False


def _maybe_replace_text(path):
    """把文本文件中的云数据库真实域名替换为占位符，防止泄漏到脱敏副本。"""
    if os.path.splitext(path)[1].lower() in _BINARY_EXT:
        return
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            data = fh.read()
    except (UnicodeDecodeError, OSError):
        return  # 二进制文件，跳过
    new = CLOUD_DB_RE.sub('mysql.example.com', data)
    # 真实服务器公网 IP（部署目标），防止泄漏到脱敏副本
    new = re.sub(r'47\.108\.188\.75', 'your-server-ip-or-domain', new)
    # Gitee 用户名（任意），防止个人仓库标识泄漏到脱敏副本
    new = re.sub(r'gitee\.com/[A-Za-z0-9_-]+', 'example.com/your-username', new)
    # 本地用户目录（避免泄露作者 Windows/Linux 用户名）。用运行时用户名动态匹配，
    # 源码不写死任何具体用户名，也不会与自身规则冲突。
    lu = getpass.getuser()
    if lu:
        new = new.replace(f'C:\\Users\\{lu}', 'C:\\Users\\你的用户名')
        new = new.replace(f'/Users/{lu}', '/Users/你的用户名')
        new = new.replace(f'/home/{lu}', '/home/你的用户名')
        new = new.replace(f'/c/Users/{lu}', '/c/Users/你的用户名')
    if new != data:
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(new)


def mirror(src, dst):
    # 保留目标目录已有的 .git 版本库，避免每次重新生成把 git 仓库清掉
    stash = None
    git_dir = os.path.join(dst, '.git')
    if os.path.isdir(git_dir):
        import tempfile
        stash = os.path.join(tempfile.gettempdir(), 'brss_git_stash')
        if os.path.exists(stash):
            shutil.rmtree(stash)
        shutil.move(git_dir, stash)
    if os.path.exists(dst):
        try:
            shutil.rmtree(dst)
        except (PermissionError, OSError) as e:
            # 目标目录被其他程序占用时无法清空，退化为「覆盖式同步」：
            # 仍会把源文件复制过去（含脱敏替换），仅未能删除的个别残留文件会留下。
            print(f'⚠️ 无法清空目标目录（可能被其他程序占用），将以覆盖方式同步: {e}')
    os.makedirs(dst, exist_ok=True)
    copied = skipped = 0
    for root, dirs, files in os.walk(src):
        keep = []
        for d in dirs:
            if _is_excluded(root, d, src):
                skipped += 1
                continue
            keep.append(d)
        dirs[:] = keep
        rel = os.path.relpath(root, src)
        for f in files:
            if _is_excluded(root, f, src):
                skipped += 1
                continue
            s = os.path.join(root, f)
            d = os.path.join(dst, rel, f)
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.copy2(s, d)
            _maybe_replace_text(d)
            copied += 1
    if stash and os.path.isdir(stash):
        shutil.move(stash, git_dir)
    return copied, skipped


def _scan_binary(path):
    """扫描二进制文件（如 EXE）是否嵌入了真实敏感字节串。"""
    try:
        with open(path, 'rb') as fh:
            data = fh.read()
    except Exception:
        return False
    return any(pat in data for pat in _FORBIDDEN_BIN)


def verify_clean(dst):
    hits = []
    for root, dirs, files in os.walk(dst):
        dirs[:] = [d for d in dirs if d != '.git']
        for f in files:
            p = os.path.join(root, f)
            if f == '.env':
                hits.append(p)
                continue
            if f == 'desensitize.py':           # 跳过自检脚本本身
                continue
            if os.path.splitext(f)[1].lower() in _BINARY_EXT:
                if _scan_binary(p):
                    hits.append(p)
                continue
            try:
                with open(p, 'r', encoding='utf-8', errors='ignore') as fh:
                    data = fh.read()
            except Exception:
                continue
            if (_KEY_LITERAL_RE.search(data) or _PW_DEFAULT_RE.search(data)
                    or CLOUD_DB_RE.search(data)):
                hits.append(p)
    return hits


def main():
    dst = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DST
    print(f'源目录  : {SRC}')
    print(f'目标目录: {dst}')
    copied, skipped = mirror(SRC, dst)
    print(f'已复制 {copied} 个文件，跳过 {skipped} 个排除项')
    hits = verify_clean(dst)
    if hits:
        print('❌ 检测到敏感内容泄露（非占位符硬编码 / 误带 .env）：')
        for h in hits:
            print('   ', h)
        sys.exit(1)
    print('✅ 脱敏校验通过：目标副本不含 .env 与硬编码密钥/密码，可安全推送 Gitee / 部署')
    print(f'下一步：将 {dst} 推送到 Gitee（或用于部署）')


if __name__ == '__main__':
    main()
