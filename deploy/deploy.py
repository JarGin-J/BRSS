#!/usr/bin/env python3
"""
BiliRSS 部署工具（云服务器 · Python 环境版）

支持目标：
  - 任意 Linux 服务器（默认 your-server-ip-or-domain），通过 SSH 部署
  - 使用 Python 虚拟环境（venv）+ gunicorn 生产级 WSGI，由 systemd 托管
  - 真实密钥（删除密钥 / MySQL 密码等）只从本机 .env 读取，经 systemd
    Environment= 注入服务器；源码与仓库均不含真实值（已脱敏）

部署流程（首次）：
  1) 本地上传 bili_rss/ 包 + requirements.txt 到 /opt/bili-rss
  2) 服务端 python3 -m venv 创建虚拟环境
  3) pip install -r requirements.txt && pip install gunicorn
  4) 写 systemd 单元（gunicorn + 环境变量注入）
  5) enable + restart + 验证

更新代码：重新上传 bili_rss/ 包 + requirements.txt 并重启服务。

密钥来源：本机项目根目录 .env（已被 .gitignore 忽略）：
  BRSS_DELETE_SECRET_KEY=...
  BRSS_MYSQL_PASSWORD=...
  BRSS_MYSQL_HOST / BRSS_MYSQL_PORT / BRSS_MYSQL_USER / BRSS_MYSQL_DB （可选，有默认值）
"""

import os
import sys
import re
import time
import shutil
import subprocess
import configparser as _cp
from pathlib import Path

# 加载本地 .env（含真实密钥；.env 已被 .gitignore 忽略）。
# 显式从项目根目录加载，避免不在根目录运行时读不到。
try:
    from dotenv import load_dotenv
    _script_dir = Path(__file__).resolve().parent
    _proj_root = _script_dir.parent if (_script_dir / '..' / 'bili_rss').exists() else _script_dir
    _env_file = _proj_root / '.env'
    if _env_file.exists():
        load_dotenv(_env_file)
    else:
        load_dotenv()
except Exception:
    pass

# ═══════════════════════════════════════════════
# 路径
# ═══════════════════════════════════════════════
def _exe_dir():
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent

SCRIPT_DIR   = _exe_dir()
PROJECT_ROOT = SCRIPT_DIR.parent if (SCRIPT_DIR / '..' / 'bili_rss').exists() else SCRIPT_DIR
CONFIG_FILE  = SCRIPT_DIR / 'config.ini'

# ═══════════════════════════════════════════════
# 配置加载
# ═══════════════════════════════════════════════
def _create_default_config():
    default = '''[BiliRSS Deploy]
# 服务器连接（云服务器）
SERVER_HOST = your-server-ip-or-domain
SERVER_USER = root
SERVER_PORT = 22
SERVER_PASS =
SSH_KEY_PATH =
# 若走密钥认证，把私钥路径填到 SSH_KEY_PATH（如 ~/.ssh/id_rsa）
# 若走密码，把密码填到 SERVER_PASS（仅本机，请勿提交到仓库）

# 应用配置
APP_PORT = 5000
REMOTE_BASE = /opt/bili-rss
SERVICE_NAME = bilisrs
'''
    CONFIG_FILE.write_text(default, encoding='utf-8')
    return default


def _load_config():
    cfg = {
        'host': '', 'user': 'root', 'port': 22, 'password': '',
        'key_path': '', 'app_port': 5000, 'remote_base': '/opt/bili-rss',
        'service': 'bilisrs',
    }
    if not CONFIG_FILE.exists():
        _create_default_config()
        print('   ℹ️  已创建默认 config.ini，请编辑 SERVER_PASS / SSH_KEY_PATH 后重新运行')
        _apply_env_overrides(cfg)
        return cfg

    cp = _cp.ConfigParser()
    cp.read(CONFIG_FILE, encoding='utf-8')
    sec = 'BiliRSS Deploy'
    if cp.has_section(sec):
        g = lambda k, d='': cp.get(sec, k, fallback=d)
        cfg['host']        = g('SERVER_HOST').strip()
        cfg['user']        = g('SERVER_USER', 'root').strip()
        cfg['port']        = int(g('SERVER_PORT', '22').strip())
        cfg['password']    = g('SERVER_PASS').strip()
        cfg['key_path']    = g('SSH_KEY_PATH').strip()
        cfg['app_port']    = int(g('APP_PORT', '5000').strip())
        cfg['remote_base'] = g('REMOTE_BASE', '/opt/bili-rss').strip()
        cfg['service']     = g('SERVICE_NAME', 'bilisrs').strip()
    _apply_env_overrides(cfg)
    return cfg


def _apply_env_overrides(cfg):
    if os.environ.get('SERVER_HOST'):    cfg['host']     = os.environ['SERVER_HOST']
    if os.environ.get('SERVER_USER'):    cfg['user']     = os.environ['SERVER_USER']
    if os.environ.get('SERVER_PORT'):    cfg['port']     = int(os.environ['SERVER_PORT'])
    if os.environ.get('SERVER_PASS'):    cfg['password'] = os.environ['SERVER_PASS']
    if os.environ.get('SSH_KEY_PATH'):   cfg['key_path'] = os.environ['SSH_KEY_PATH']


# ═══════════════════════════════════════════════
# 部署前配置校验（脱敏副本必填）
# ═══════════════════════════════════════════════
_PLACEHOLDER_MARKS = ('CHANGE_ME', '请替换', '服务器IP', 'your-', 'example')


def _is_placeholder(v):
    v = (v or '').strip()
    if not v:
        return True
    return any(m in v for m in _PLACEHOLDER_MARKS)


def _check_deploy_readiness(cfg):
    """部署前校验：.env 密钥 / SSH 凭据 / 目标主机是否齐备。

    脱敏副本不含真实密钥，部署前必须由用户在本机填入。返回 (ok, problems, hints)。
    """
    problems, hints = [], []

    # 1) 本地 .env：必须存在且密钥非占位符
    env_file = PROJECT_ROOT / '.env'
    if not env_file.exists():
        problems.append(f'未找到本地 .env（应位于 {env_file}）')
        hints.append('请先复制 .env.example 为 .env，并填入 BRSS_MYSQL_PASSWORD / '
                     'BRSS_DELETE_SECRET_KEY / BILI_RSS_BASE_URL')
    else:
        try:
            from dotenv import dotenv_values
            vals = dotenv_values(env_file)
        except Exception:
            vals = dict(os.environ)
        def _val(k):
            return (vals.get(k) or os.environ.get(k) or '').strip()
        mp = _val('BRSS_MYSQL_PASSWORD')
        dk = _val('BRSS_DELETE_SECRET_KEY')
        if _is_placeholder(mp):
            problems.append('BRSS_MYSQL_PASSWORD 未填写或为占位符（.env 中仍是示例值）')
        if _is_placeholder(dk):
            problems.append('BRSS_DELETE_SECRET_KEY 未填写或为占位符（.env 中仍是示例值）')
        if _is_placeholder(_val('BILI_RSS_BASE_URL')):
            hints.append('BILI_RSS_BASE_URL 未显式设置，将以请求 Host 自动推断（反代/域名场景建议显式填写）')

    # 2) SSH 凭据
    if not cfg['password'] and not cfg['key_path']:
        problems.append('未配置 SSH 凭据（config.ini 的 SERVER_PASS 与 SSH_KEY_PATH 均为空）')
        hints.append('请在 config.ini 填入 SERVER_PASS（密码）或 SSH_KEY_PATH（私钥路径）')

    # 3) 目标主机
    if not cfg['host']:
        problems.append('未配置 SERVER_HOST')
        hints.append('请在 config.ini 填入 SERVER_HOST（如 your-server-ip-or-domain）')

    return (len(problems) == 0), problems, hints


# ═══════════════════════════════════════════════
# 进度显示
# ═══════════════════════════════════════════════
_spinner = ['⠋', '⠙', '⠹', '⠸', '⠼', '⠴', '⠦', '⠧', '⠇', '⠏']

class Spinner:
    def __init__(self, msg):
        self.msg = msg; self._i = 0; self._running = False; self._start = 0
    def start(self):
        self._running = True; self._start = time.time(); self._tick()
    def _tick(self):
        if not self._running: return
        elapsed = int(time.time() - self._start)
        m, s = divmod(elapsed, 60)
        sys.stdout.write(f'\r   {_spinner[self._i % len(_spinner)]} {self.msg}… ({m:02d}:{s:02d})')
        sys.stdout.flush(); self._i += 1
    def update(self, msg): self.msg = msg
    def done(self, ok=True):
        self._running = False
        icon = '✅' if ok else '❌'
        elapsed = int(time.time() - self._start)
        m, s = divmod(elapsed, 60)
        sys.stdout.write(f'\r   {icon} {self.msg} ({m:02d}:{s:02d})\n'); sys.stdout.flush()
    def fail(self, msg):
        self._running = False
        sys.stdout.write(f'\r   ❌ {msg}\n'); sys.stdout.flush()


def _step(msg): print(f'\n🔹 {msg}')
def _ok(msg):   print(f'   ✅ {msg}')
def _info(msg): print(f'   ℹ️  {msg}')
def _warn(msg): print(f'   ⚠️  {msg}', file=sys.stderr)
def _err(msg):  print(f'   ❌ {msg}', file=sys.stderr)


# ═══════════════════════════════════════════════
# SSH
# ═══════════════════════════════════════════════
def _connect_ssh(cfg):
    try:
        import paramiko
    except ImportError:
        _err('缺少 paramiko，请运行：pip install paramiko')
        sys.exit(1)

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    kwargs = dict(hostname=cfg['host'], port=cfg['port'], username=cfg['user'], timeout=30)
    if cfg['password']:
        kwargs['password'] = cfg['password']; hint = '密码'
    else:
        key = cfg['key_path'] or os.path.expanduser('~/.ssh/id_rsa')
        if not os.path.exists(key):
            _err(f'SSH 密钥不存在: {key}')
            _err('请在 config.ini 设置 SERVER_PASS 或 SSH_KEY_PATH')
            sys.exit(1)
        kwargs['key_filename'] = key; hint = f'密钥({key})'

    _info(f'连接 {cfg["user"]}@{cfg["host"]}:{cfg["port"]} ({hint}) …')
    client.connect(**kwargs)
    _ok(f'已连接 {cfg["host"]}')
    return client


def _run(ssh, cmd, check=True, progress_msg=None):
    sp = None
    if progress_msg:
        sp = Spinner(progress_msg); sp.start()
    _, stdout, stderr = ssh.exec_command(cmd)
    while not stdout.channel.exit_status_ready():
        if sp: sp._tick()
        time.sleep(0.15)
    code = stdout.channel.recv_exit_status()
    out = stdout.read().decode('utf-8', errors='replace').strip()
    err = stderr.read().decode('utf-8', errors='replace').strip()
    if sp: sp.done(ok=(code == 0 if check else True))
    if check and code != 0:
        if err: _err(err[-500:])
        raise RuntimeError(f'远程命令失败 (exited {code}): {cmd}')
    return out, err, code


# ═══════════════════════════════════════════════
# 文件上传（递归上传整个 bili_rss 包 + requirements.txt）
# ═══════════════════════════════════════════════
EXCLUDE_DIRS = {'__pycache__', '.venv', '.git', 'local_data', 'deploy', 'build', 'dist'}
EXCLUDE_FILES = {'.env', '.gitignore', 'desensitize.py', '*.pyc'}

def _upload_tree(ssh, sftp, local_root, remote_root, label=''):
    """递归上传 local_root 下所有文件到 remote_root（排除缓存/无关文件）"""
    _run(ssh, f'mkdir -p {remote_root}')
    count = 0
    for root, dirs, files in os.walk(local_root):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        rel = os.path.relpath(root, local_root)
        rdir = remote_root if rel == '.' else remote_root + '/' + rel.replace('\\', '/')
        _run(ssh, f'mkdir -p {rdir}')
        for fn in files:
            if fn in EXCLUDE_FILES or fn.endswith('.pyc'):
                continue
            lp = os.path.join(root, fn)
            rp = rdir + '/' + fn
            sp = Spinner(f'上传 {label}{rel.replace(chr(92), "/")}/{fn}')
            sp.start()
            try:
                with open(lp, 'rb') as lf:
                    data = lf.read()
                tmp = rp + '.deploy_tmp'
                with sftp.file(tmp, 'wb') as rf:
                    rf.write(data)
                _run(ssh, f'mv -f {tmp} {rp}', check=True)
                sp.done(ok=True)
                count += 1
            except Exception as e:
                sp.fail(f'{fn} 上传失败: {e}')
                raise
    _ok(f'已上传 {count} 个文件到 {remote_root}')


def _upload_files(ssh, sftp, cfg):
    _step('上传代码到服务器')
    rb = cfg['remote_base']
    # 整个 bili_rss 包
    _upload_tree(ssh, sftp, PROJECT_ROOT / 'bili_rss', f'{rb}/bili_rss', label='bili_rss/')
    # requirements.txt
    req = PROJECT_ROOT / 'requirements.txt'
    if req.exists():
        _run(ssh, f'mkdir -p {rb}')
        with sftp.file(f'{rb}/requirements.txt', 'wb') as rf:
            rf.write(req.read_bytes())
        _ok('已上传 requirements.txt')
    else:
        _warn('未找到 requirements.txt')


# ═══════════════════════════════════════════════
# 虚拟环境 + 依赖
# ═══════════════════════════════════════════════
def _ensure_venv(ssh, cfg):
    rb = cfg['remote_base']
    venv = f'{rb}/venv'
    out, _, code = _run(ssh, f'test -x {venv}/bin/python && echo YES || echo NO', check=False)
    if 'YES' in out:
        _ok('venv 已存在，跳过创建'); return venv
    _info('创建虚拟环境 …')
    out, err, code = _run(ssh, f'python3 -m venv {venv}', check=False)
    if code != 0:
        _warn('venv 创建失败，尝试安装 python3-venv …')
        _run(ssh, 'apt-get update -y >/dev/null 2>&1; apt-get install -y python3-venv python3-pip', check=False)
        out, err, code = _run(ssh, f'python3 -m venv {venv}', check=False)
        if code != 0:
            _err('venv 仍无法创建，请手动在服务器安装 python3-venv 后重试')
            raise RuntimeError('venv 创建失败')
    _ok('venv 创建完成'); return venv


def _install_deps(ssh, cfg, venv):
    rb = cfg['remote_base']
    pip = f'{venv}/bin/pip'
    _run(ssh, f'{pip} install --upgrade pip -q', check=False, progress_msg='升级 pip')
    _run(ssh, f'{pip} install -r {rb}/requirements.txt -q', progress_msg='安装依赖')
    _run(ssh, f'{pip} install gunicorn -q', check=False, progress_msg='安装 gunicorn')
    _ok('依赖安装完成')


# ═══════════════════════════════════════════════
# 运行时目录
# ═══════════════════════════════════════════════
def _ensure_dirs(ssh, cfg):
    rb = cfg['remote_base']
    for sub in ['audio', 'meta', 'rss', 'cookies', 'covers', 'bilicast_covers', 'logs']:
        _run(ssh, f'mkdir -p {rb}/{sub}')


# ═══════════════════════════════════════════════
# Systemd 单元（gunicorn + 环境变量注入）
# ═══════════════════════════════════════════════
SYSTEMD_UNIT = '''[Unit]
Description=BiliRSS Audio RSS Server
After=network.target

[Service]
Type=simple
User={user}
WorkingDirectory={remote_base}
{env_block}
ExecStart={venv}/bin/gunicorn -w {workers} -b 0.0.0.0:{app_port} bili_rss.app:app
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
'''


def _build_env_block(cfg):
    base_url = f'http://{cfg["host"]}:{cfg["app_port"]}'
    lines = [f'Environment="BILI_RSS_BASE_URL={base_url}"']

    dk = os.environ.get('BRSS_DELETE_SECRET_KEY')
    mp = os.environ.get('BRSS_MYSQL_PASSWORD')
    mh = os.environ.get('BRSS_MYSQL_HOST', 'mysql.example.com')
    mport = os.environ.get('BRSS_MYSQL_PORT', '23946')
    mu = os.environ.get('BRSS_MYSQL_USER', 'root')
    mdb = os.environ.get('BRSS_MYSQL_DB', 'brss')

    if dk:
        lines.append(f'Environment="BRSS_DELETE_SECRET_KEY={dk}"')
    else:
        _warn('本地 .env 缺少 BRSS_DELETE_SECRET_KEY，删除功能将不可用')
    if mp:
        lines.append(f'Environment="BRSS_MYSQL_PASSWORD={mp}"')
    else:
        _warn('本地 .env 缺少 BRSS_MYSQL_PASSWORD，MySQL 连接可能失败')
    # Apple Podcasts 无法跟随「302 跳转到 B 站 CDN（带过期签名 + 需 Referer）」的
    # 跨域媒体跳转，会 403/失败。关闭直连模式，改由本服务用 Range 代理直出音频
    # （audio/mp4 + 206 支持），对 Apple 兼容。非 Apple 客户端可设 BILICAST_DIRECT=1 恢复性能。
    lines.append('Environment="BILICAST_DIRECT=0"')
    lines.append(f'Environment="BRSS_MYSQL_HOST={mh}"')
    lines.append(f'Environment="BRSS_MYSQL_PORT={mport}"')
    lines.append(f'Environment="BRSS_MYSQL_USER={mu}"')
    lines.append(f'Environment="BRSS_MYSQL_DB={mdb}"')
    return '\n'.join(lines)


def _write_systemd(ssh, sftp, cfg, venv):
    svc = cfg['service']
    rb = cfg['remote_base']
    workers = os.environ.get('BRSS_GUNICORN_WORKERS', '2')
    unit = SYSTEMD_UNIT.format(
        user=cfg['user'], remote_base=rb,
        env_block=_build_env_block(cfg),
        venv=venv, workers=workers, app_port=cfg['app_port'],
    )
    with sftp.file(f'/etc/systemd/system/{svc}.service', 'w') as f:
        f.write(unit)
    _run(ssh, 'systemctl daemon-reload')
    _ok(f'systemd 单元已写入 /etc/systemd/system/{svc}.service')


# ═══════════════════════════════════════════════
# 验证 / 状态
# ═══════════════════════════════════════════════
def _verify(ssh, cfg):
    _step('验证服务')
    out, _, code = _run(ssh, f'systemctl is-active {cfg["service"]}', check=False)
    status = out.strip()
    if status == 'active':
        _ok('服务运行正常 ✓')
        logs, _, _ = _run(ssh, f'journalctl -u {cfg["service"]} -n 8 --no-pager', check=False)
        if logs:
            print('\n─── 最近日志 ───\n' + logs + '\n────────────────')
        # 探测端口
        code_url = f'http://127.0.0.1:{cfg["app_port"]}/'
        out2, _, _ = _run(ssh, f'curl -s -o /dev/null -w "%{{http_code}}" {code_url}', check=False)
        _info(f'本地探测 / -> HTTP {out2}')
    else:
        _err(f'服务状态异常: {status}')
        logs, _, _ = _run(ssh, f'journalctl -u {cfg["service"]} -n 25 --no-pager', check=False)
        if logs:
            print('\n─── 最近日志 ───\n' + logs + '\n────────────────')


def _show_status(ssh, cfg):
    svc = cfg['service']
    out, _, _ = _run(ssh, f'systemctl is-active {svc}', check=False)
    icon = '🟢' if out.strip() == 'active' else '🔴'
    print(f'   {icon} 服务状态: {out.strip()}')
    out, _, _ = _run(ssh, f'ss -tlnp | grep :{cfg["app_port"]} || true', check=False)
    print(f'   📡 端口 {cfg["app_port"]}: {"正在监听" if out else "未监听"}')
    out, _, _ = _run(ssh, f'df -h {cfg["remote_base"]} | tail -1 | awk \'{{print $3"/"$2" ("$5")"}}\'', check=False)
    if out: print(f'   💾 磁盘: {out}')


# ═══════════════════════════════════════════════
# 菜单操作
# ═══════════════════════════════════════════════
def do_first_deploy(ssh, sftp, cfg):
    ok, problems, hints = _check_deploy_readiness(cfg)
    if not ok:
        _err('部署前配置校验未通过，已中止首次部署：')
        for p in problems:
            print('   ⛔', p)
        for h in hints:
            print('   💡', h)
        return
    _step('首次部署')
    rb = cfg['remote_base']; svc = cfg['service']
    # 1. 上传代码
    _upload_files(ssh, sftp, cfg)
    # 2. venv + 依赖
    venv = _ensure_venv(ssh, cfg)
    _install_deps(ssh, cfg, venv)
    # 3. 运行时目录
    _ensure_dirs(ssh, cfg)
    # 4. systemd
    _write_systemd(ssh, sftp, cfg, venv)
    # 5. 启动
    _run(ssh, f'systemctl enable {svc}')
    _run(ssh, f'systemctl restart {svc}', progress_msg='等待服务启动')
    time.sleep(3)
    _verify(ssh, cfg)


def do_update_code(ssh, sftp, cfg):
    ok, problems, hints = _check_deploy_readiness(cfg)
    if not ok:
        _err('部署前配置校验未通过，已中止更新代码：')
        for p in problems:
            print('   ⛔', p)
        for h in hints:
            print('   💡', h)
        return
    _step('更新代码')
    _upload_files(ssh, sftp, cfg)
    # 同步 systemd 环境变量（如 BILICAST_DIRECT / MySQL 等）：上传代码后重写单元，
    # 否则环境变量改动（如本次关闭 302 直连）不会生效，线上仍走旧默认值。
    _write_systemd(ssh, sftp, cfg, f'{cfg["remote_base"]}/venv')
    _run(ssh, f'systemctl restart {cfg["service"]}', progress_msg='重启服务')
    time.sleep(3)
    _ok('代码已更新并重启')
    _verify(ssh, cfg)


def do_start(ssh, cfg):
    _step('启动服务'); _run(ssh, f'systemctl start {cfg["service"]}'); _ok('已启动'); _show_status(ssh, cfg)
def do_stop(ssh, cfg):
    _step('停止服务'); _run(ssh, f'systemctl stop {cfg["service"]}'); _ok('已停止')
def do_restart(ssh, cfg):
    _step('重启服务'); _run(ssh, f'systemctl restart {cfg["service"]}'); time.sleep(3); _ok('已重启'); _show_status(ssh, cfg)
def do_status(ssh, cfg):
    _step('服务状态'); _show_status(ssh, cfg)
def do_logs(ssh, cfg):
    _step('最近日志（30 行）')
    out, _, _ = _run(ssh, f'journalctl -u {cfg["service"]} -n 30 --no-pager', check=False)
    print(out or '(无日志)'); print('─' * 50)
def do_uninstall(ssh, cfg):
    _step('卸载服务'); svc = cfg['service']; rb = cfg['remote_base']
    confirm = input(f'\n⚠️  确认卸载 {svc} 并删除 {rb}？输入 yes 确认: ').strip()
    if confirm.lower() != 'yes':
        _info('已取消'); return
    _run(ssh, f'systemctl stop {svc}', check=False)
    _run(ssh, f'systemctl disable {svc}', check=False)
    _run(ssh, f'rm -f /etc/systemd/system/{svc}.service', check=False)
    _run(ssh, 'systemctl daemon-reload', check=False)
    _run(ssh, f'rm -rf {rb}', check=False)
    _ok(f'已卸载: {svc}，已删除: {rb}')


def do_check_config(ssh, cfg):
    _step('检查部署配置')
    ok, problems, hints = _check_deploy_readiness(cfg)
    if ok:
        _ok('配置就绪，可以执行部署 ✓')
    else:
        _err('以下配置缺失 / 仍为占位符，部署前必须填写：')
        for p in problems:
            print('   ⛔', p)
    for h in hints:
        print('   💡', h)


MENU_DISPLAY = {
    '1':  ('首次部署',   do_first_deploy, True),
    '2':  ('更新代码',   do_update_code,  True),
    '3':  ('启动服务',   do_start,        True),
    '4':  ('停止服务',   do_stop,         True),
    '5':  ('重启服务',   do_restart,      True),
    '6':  ('查看状态',   do_status,       True),
    '7':  ('查看日志',   do_logs,         True),
    '8':  ('卸载服务',   do_uninstall,    True),
    '9':  ('检查部署配置', do_check_config, False),
}


def main():
    cfg = _load_config()
    if not cfg['host']:
        _err('未配置 SERVER_HOST，请编辑 config.ini'); sys.exit(1)

    ssh = None; sftp = None
    def ensure_ssh():
        nonlocal ssh, sftp
        if ssh is not None: return True
        try:
            ssh = _connect_ssh(cfg); sftp = ssh.open_sftp(); return True
        except Exception as e:
            _err(f'SSH 连接失败: {e}'); return False

    try:
        while True:
            print()
            print('════════════════════════════════════════')
            print('  BiliRSS 部署工具（云服务器 · Python 环境）')
            print('════════════════════════════════════════')
            print(f'  目标: {cfg["user"]}@{cfg["host"]}:{cfg["port"]}')
            print(f'  端口: {cfg["app_port"]}  路径: {cfg["remote_base"]}  服务: {cfg["service"]}')
            print('  1.首次部署  2.更新代码  3.启动  4.停止  5.重启')
            print('  6.状态     7.日志     8.卸载  9.检查配置  0.退出')
            choice = input('\n请选择 [0-9]: ').strip()
            if choice == '0':
                print('已退出'); break
            elif choice in MENU_DISPLAY:
                name, func, needs_ssh = MENU_DISPLAY[choice]
                if needs_ssh and not ensure_ssh(): continue
                try:
                    if func.__code__.co_argcount == 3:
                        func(ssh, sftp, cfg)
                    else:
                        func(ssh, cfg)
                except Exception as e:
                    _err(f'操作失败: {e}')
                    import traceback; traceback.print_exc()
            else:
                _warn('无效选择，请输入 0-8')
    finally:
        if sftp: sftp.close()
        if ssh: ssh.close()


if __name__ == '__main__':
    main()
