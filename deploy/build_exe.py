#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PyInstaller 打包脚本 — 将 deploy.py 打包为无 Python 依赖的 exe

重要：本脚本只打包【脱敏版】deploy.py（源码默认值为占位符 mysql.example.com，
真实密钥/地址仅从 .env 读取）。构建前会做脱敏自检，若 deploy/ 下仍残留真实云
数据库地址或硬编码密钥，将拒绝构建，防止真实信息被打包进 exe。

用法:
    pip install pyinstaller
    python deploy/build_exe.py          # 交互确认后构建
    BRSS_BUILD_CONFIRM=Y python deploy/build_exe.py   # 跳过交互（自动/代构建）

输出:
    deploy/dist/BiliRSS-Deploy.exe    ← 可执行文件（脱敏版）
    deploy/dist/.env.example          ← 配置模板（使用者 cp 为 .env 填写）
    deploy/dist/config.ini            ← 旧版配置（可选，新流程用 .env）
"""

import os
import re
import sys
import shutil
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent          # deploy/
ROOT_DIR = SCRIPT_DIR.parent                          # 项目根
DIST_DIR = SCRIPT_DIR / 'dist'
DEPLOY_PY = SCRIPT_DIR / 'deploy.py'
CONFIG_INI = SCRIPT_DIR / 'config.ini'
ENV_EXAMPLE = ROOT_DIR / '.env.example'

# 真实云数据库域名（如腾讯云 CynosDB），一旦在待打包源码中出现即拒绝构建
REAL_CLOUD_DB_RE = re.compile(r'[A-Za-z0-9._-]+\.sql\.tencentcdb\.com')
# 非占位符的硬编码密钥（长度 ≥8 且非 CHANGE_ME 占位符）
HARDCODED_SECRET_RE = re.compile(
    r"DELETE_SECRET_KEY\s*=\s*'(?!\x22|CHANGE_ME_BEFORE_DEPLOY)[^']{8,}'")

# 可能被打包进 exe 或随 dist 分发的源码文件（用于脱敏扫描）
SCAN_FILES = [DEPLOY_PY, SCRIPT_DIR / 'deploy_config.py']


def check_pyinstaller():
    try:
        import PyInstaller
        return True
    except ImportError:
        return False


def scan_secrets():
    """脱敏自检：若待打包/分发文件残留真实地址或硬编码密钥，拒绝构建。"""
    bad = []
    for f in SCAN_FILES:
        if not f.exists():
            continue
        try:
            text = f.read_text(encoding='utf-8', errors='ignore')
        except Exception:
            continue
        if REAL_CLOUD_DB_RE.search(text):
            bad.append((f.name, '真实云数据库地址 (*.sql.tencentcdb.com)'))
        if HARDCODED_SECRET_RE.search(text):
            bad.append((f.name, '硬编码密钥（非 CHANGE_ME 占位符）'))
    return bad


def cleanup_old():
    """清理旧的构建产物"""
    dist_build = DIST_DIR / 'build'
    if dist_build.exists():
        shutil.rmtree(dist_build, ignore_errors=True)
    for p in DIST_DIR.glob('*.spec'):
        p.unlink()
    for p in SCRIPT_DIR.glob('*.spec'):
        p.unlink()


def create_default_ini():
    """创建默认 config.ini"""
    if not CONFIG_INI.exists():
        content = '''[BiliRSS Deploy]
# 服务器连接
SERVER_HOST = 192.168.124.20
SERVER_USER = root
SERVER_PORT = 22
SERVER_PASS =
SSH_KEY_PATH =

# 应用配置
APP_PORT = 5000
REPO_URL = https://example.com/your/repo.git
LOCAL_REPO =
REMOTE_BASE = /opt/bili-rss
SERVICE_NAME = bilisrs
'''
        CONFIG_INI.write_text(content, encoding='utf-8')
        print('✅ 已创建默认 deploy/config.ini')


def copy_env_example():
    """把根目录的脱敏配置模板复制到 dist/，供使用者填写。"""
    if not ENV_EXAMPLE.exists():
        print(f'⚠️ 未找到 {ENV_EXAMPLE}，跳过 .env.example 复制')
        return
    dst = DIST_DIR / '.env.example'
    shutil.copy2(ENV_EXAMPLE, dst)
    print(f'✅ .env.example 已复制到: {dst}')


def sanitize_config_ini():
    """对随 dist 分发的 config.ini 做脱敏：真实服务器地址/IP、仓库地址 → 占位符。"""
    ini = DIST_DIR / 'config.ini'
    if not ini.exists():
        return
    text = ini.read_text(encoding='utf-8', errors='ignore')
    orig = text
    # 真实服务器地址/IP → 占位符（跳过示例/占位符，避免误改）
    text = re.sub(
        r'(SERVER_HOST\s*=\s*)(?!your-server|example|localhost|127\.0\.0\.1|192\.168)[^\s#]+',
        r'\1your-server-ip-or-domain', text)
    # 仓库地址整行 → 占位符
    text = re.sub(r'REPO_URL\s*=\s*\S+',
                  'REPO_URL = https://example.com/your/repo.git', text)
    if text != orig:
        ini.write_text(text, encoding='utf-8')
        print('✅ 已对 dist/config.ini 做脱敏（SERVER_HOST / REPO_URL → 占位符）')


def confirm_before_build():
    """构建前确认环节（支持环境变量跳过以便自动/代构建）。"""
    if os.environ.get('BRSS_BUILD_CONFIRM', '').strip().upper() == 'Y':
        print('ℹ️ 已通过环境变量 BRSS_BUILD_CONFIRM=Y 跳过交互确认')
        return
    print('\n⚠️ 构建前确认（请输入 Y 继续）：')
    print('   本工具将打包【脱敏版】deploy.py，exe 本身不含真实地址/密钥。')
    print('   构建完成后，请将整个 dist/ 目录拷贝到目标机，使用者需：')
    print('      cp .env.example .env   （Windows: copy .env.example .env）')
    print('   并填入自己的 BILI_RSS_BASE_URL / BRSS_MYSQL_* /')
    print('   BRSS_DELETE_SECRET_KEY / SERVER_PASS 等脱敏配置后再运行。')
    try:
        ans = input('   已确认？输入 Y 继续构建，其他任意键退出: ').strip().upper()
    except (EOFError, KeyboardInterrupt):
        ans = ''
    if ans != 'Y':
        print('已取消构建。')
        sys.exit(0)


def main():
    print('═' * 50)
    print('  BiliRSS Deploy Exe 打包工具（脱敏构建）')
    print('═' * 50)

    if not check_pyinstaller():
        print('\n❌ 未安装 PyInstaller，请先运行:')
        print('   pip install pyinstaller')
        sys.exit(1)

    # —— 构建前脱敏自检 ——
    bad = scan_secrets()
    if bad:
        print('\n❌ 脱敏自检未通过，拒绝构建（真实信息会被打包进 exe）：')
        for name, why in bad:
            print(f'   {name}: {why}')
        print('   请先将 deploy/ 下源码的默认值改为占位符（如 mysql.example.com），再重新构建。')
        sys.exit(1)
    print('✅ 脱敏自检通过：待打包源码不含真实云数据库地址/硬编码密钥')

    # —— 构建前确认（需输入 Y；自动构建可用 BRSS_BUILD_CONFIRM=Y 跳过）——
    confirm_before_build()

    # 确保有 config.ini
    create_default_ini()

    print(f'\n📁 源文件: {DEPLOY_PY}')
    print(f'📁 输出目录: {DIST_DIR}')

    cleanup_old()
    DIST_DIR.mkdir(parents=True, exist_ok=True)

    # 复制 config.ini 到 dist/（用户可直接编辑，与 exe 同目录）
    dist_ini = DIST_DIR / 'config.ini'
    shutil.copy2(CONFIG_INI, dist_ini)
    print(f'✅ config.ini 已复制到: {dist_ini}')
    sanitize_config_ini()

    # 复制 .env.example 到 dist/（脱敏配置模板）
    copy_env_example()

    # PyInstaller 打包
    print('\n🔨 正在打包 …')
    import PyInstaller.__main__

    args = [
        str(DEPLOY_PY),
        '--onefile',
        '--name', 'BiliRSS-Deploy',
        '--distpath', str(DIST_DIR),
        '--workpath', str(DIST_DIR / 'build'),
        '--specpath', str(DIST_DIR),
        '--console',
        '--clean',
        '--noconfirm',
        # 排除不需要的大模块以减小 exe 体积
        '--exclude-module', 'tkinter',
        '--exclude-module', 'matplotlib',
        '--exclude-module', 'numpy',
        '--exclude-module', 'pandas',
        '--exclude-module', 'PIL',
        '--exclude-module', 'cv2',
    ]

    PyInstaller.__main__.run(args)

    # 清理
    for sp in DIST_DIR.glob('*.spec'):
        sp.unlink()
    build_dir = DIST_DIR / 'build'
    if build_dir.exists():
        shutil.rmtree(build_dir, ignore_errors=True)

    exe_file = DIST_DIR / 'BiliRSS-Deploy.exe'
    if exe_file.exists():
        size_mb = exe_file.stat().st_size / (1024 * 1024)
        print(f'\n✅ 打包完成！')
        print(f'   {exe_file}')
        print(f'   文件大小: {size_mb:.1f} MB')
        print(f'\n📋 使用说明（脱敏部署流程）:')
        print(f'   1. 将 deploy/dist/ 整个文件夹拷贝到目标电脑')
        print(f'   2. 执行  cp .env.example .env  （Windows: copy .env.example .env）')
        print(f'   3. 编辑 .env 填写服务器/MySQL 等脱敏配置（勿提交真实值）')
        print(f'   4. 双击 BiliRSS-Deploy.exe 运行')
    else:
        print('\n❌ 打包失败，exe 未生成')


if __name__ == '__main__':
    main()
