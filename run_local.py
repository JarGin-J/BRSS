"""BiliRSS 本地开发入口
在项目根目录运行：python run_local.py
PyCharm 中直接右键此文件 → Run 即可
双击本文件也能直接运行：脚本会先自动切换到项目自带的 .venv 解释器，
并在任何启动错误时暂停（按回车退出），避免「一闪而过」看不到报错。
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_PY = ROOT / '.venv' / 'Scripts' / 'python.exe'

# ---- 若当前不是用项目 .venv 运行（双击 .py 时系统可能用别的 python）----
# 则重新用 .venv 的解释器执行本文件，避免缺少依赖导致「一闪而过」。
if (getattr(sys, 'frozen', False) is False
        and sys.executable.lower() != str(VENV_PY).lower()
        and VENV_PY.exists()):
    import subprocess
    try:
        subprocess.run([str(VENV_PY), str(__file__)], check=True)
    except subprocess.CalledProcessError:
        # 子进程已自行打印错误并暂停，这里仅兜底
        if sys.stdin is not None and sys.stdin.isatty():
            try:
                input("\n启动失败，按回车键退出...")
            except (EOFError, KeyboardInterrupt):
                pass
    sys.exit(0)


def _pause_on_error(msg: str) -> None:
    print(msg, file=sys.stderr)
    if sys.stdin is not None and sys.stdin.isatty():
        try:
            input("\n运行出错，按回车键退出...")
        except (EOFError, KeyboardInterrupt):
            pass


try:
    # ---- 本地数据目录（项目下的 local_data/）----
    LOCAL_DATA = ROOT / 'local_data'
    for sub in ['audio', 'meta', 'rss', 'cookies', 'covers', 'bilicast_covers']:
        (LOCAL_DATA / sub).mkdir(parents=True, exist_ok=True)

    # ---- 覆盖硬编码的服务器路径 ----
    import bili_rss.app as app_module
    app_module.BASE_DIR = LOCAL_DATA
    app_module.AUDIO_DIR = LOCAL_DATA / 'audio'
    app_module.META_DIR = LOCAL_DATA / 'meta'
    app_module.RSS_DIR = LOCAL_DATA / 'rss'
    app_module.COOKIE_DIR = LOCAL_DATA / 'cookies'
    app_module.COVER_DIR = LOCAL_DATA / 'covers'
    app_module.BILICAST_COVER_DIR = LOCAL_DATA / 'bilicast_covers'
    app_module.DB_FILE = LOCAL_DATA / 'db.json'
    app_module.BASE_URL = 'http://127.0.0.1:5000'  # 本地模式：音频 enclosure URL 指向本机

    # ---- 启动 ----
    print(f"[BiliRSS] 本地模式，数据目录: {LOCAL_DATA}")
    print(f"[BiliRSS] 访问地址: http://127.0.0.1:5000  （Ctrl+C 停止）")
    app_module.app.run(host='0.0.0.0', port=5000, debug=False)
except Exception as e:  # noqa: BLE001
    import traceback
    _pause_on_error("".join(traceback.format_exception(type(e), e, e.__traceback__)))
    sys.exit(1)
