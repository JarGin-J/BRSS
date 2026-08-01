# BiliRSS

**Bilibili 音频 → RSS 播客订阅服务**

BiliRSS 提供两种使用模式：

- **下载模式（BiliRSS）**：将 B 站视频提取为音频文件落盘，生成 iTunes 兼容的 RSS 播客源，配合 Web 管理面板进行下载、分类、合集与文件管理。
- **流式模式（BiliCast）**：零存储的播客流式服务。直接把 B 站 UP 主 / 收藏夹 / 稍后再看 / 单个视频生成 RSS，**不下载音频**，默认 302 直连 B 站 CDN 流式播放（可回退服务端代理），客户端可边下边播。详见 [BiliCast 流式播客（零存储）](#bilicast-流式播客零存储)。

**使用前记得在RSS页点击重新生成RSS订阅源**

## 使用部署脚本的顺序（快速部署）

> 适用于把桌面脱敏副本（`Desktop/BRSS`）部署到自有服务器（Python 环境 + systemd + gunicorn）。脱敏副本中的密钥、密码、数据库地址均为占位符，**部署前必须先填写配置，否则脚本会拦截**。

1. **填写配置（必做）**
   复制根目录模板并填入真实值：
   ```bash
   cp .env.example .env
   ```
   在 `.env`（项目根目录）中至少填写：`BILI_RSS_BASE_URL`（对外地址，如 `http://服务器IP:5000`）、`BRSS_DELETE_SECRET_KEY`（删除密钥）、`BRSS_MYSQL_HOST/PORT/USER/DB/PASSWORD`（MySQL 连接）、`SERVER_PASS`（SSH 密码，仅本地部署用，不入库）。其余见 `.env.example` 内注释。

2. **首次初始化服务器环境**
   登录目标服务器执行 `deploy/setup_server.sh`（或按 `deploy/deploy.py` 提示）：自动创建 venv、安装依赖、写入 `bilisrs.service` systemd 单元并注入环境变量；脚本会校验密钥/密码，缺失或仍是占位符将直接退出。

3. **上传 / 更新代码**
   本地运行 `deploy/deploy.py`，选择「上传并重启服务」：脚本上传 `bili_rss/` 包与 `requirements.txt`、重写 systemd 单元（确保环境变量生效）、重启 `bilisrs` 服务。

4. **验证**
   - `http://服务器IP:5000` 返回管理页面；
   - `http://服务器IP:80` 返回 `403`（nginx 已强制只走 5000）；
   - 在播客客户端订阅生成的 RSS，刷新一次拉取最新 feed。

> 部署前可用 `deploy/deploy.py` 的「检查部署配置」菜单项预检 `.env` 是否齐全、是否仍含占位符。

---
[Bug反馈链接](https://my.feishu.cn/share/base/form/shrcnCWSzz9ZcX8dZTRsa09a8S2)

## 目录

- [功能特性](#功能特性)
- [技术栈](#技术栈)
- [环境要求](#环境要求)
- [快速开始](#快速开始)
  - [本地开发](#本地开发)
  - [Docker 部署](#docker-部署)
  - [服务器部署](#服务器部署)
- [使用部署脚本的顺序（快速部署）](#使用部署脚本的顺序快速部署)
- [使用说明](#使用说明)
- [项目结构](#项目结构)
- [使用指南](#使用指南)
- [RSS 订阅](#rss-订阅)
- [BiliCast 流式播客（零存储）](#bilicast-流式播客零存储)
- [音频格式说明](#音频格式说明)
- [API 参考](#api-参考)
- [安全机制](#安全机制)
- [常见问题](#常见问题)
- [更新日志](#更新日志)

---

## 使用说明

> 服务启动后，通过浏览器管理面板操作（本地 `http://127.0.0.1:5000` 或服务器 `http://<IP>:5000`）。下面按「你想做什么」给出最短路径；更细的步骤见 [使用指南](#使用指南) 与 [BiliCast 流式播客（零存储）](#bilicast-流式播客零存储)。

### 先选模式

| 你想… | 用哪个模式 | 说明 |
|------|-----------|------|
| 把音频存到服务器、反复听 / 归档 | **下载模式（BiliRSS）** | 音频落盘，生成 iTunes 兼容 RSS |
| 不占服务器空间、即时把 B 站 / 网易云变成播客 | **流式模式（BiliCast）** | 零存储，直接生成 RSS，边下边播 |

### 一、下载模式：把音频存下来

1. 打开管理面板 → **下载管理** 标签页。
2. 新建一个分类（或选已有分类），用于给音频分组并对应一条 RSS。
3. 粘贴内容并创建任务：
   - **单个视频**：粘贴 B 站视频链接或 `BVxxx`，选音频格式（默认 MP3），点「创建任务」。
   - **UP 主整站**：类型切到「UP 主」，粘贴空间链接 `https://space.bilibili.com/UID` 或填 UID，系统会拉取全部视频、只下载新增。
   - 私有 / 会员视频需填 B 站 Cookie（见 [Cookie 配置](#cookie-配置)）。
4. 任务完成后，到 **RSS 页** 点「重新生成 RSS 订阅源」，拿到分类 / 合集的 `.xml` 地址。
5. 把地址导入播客客户端即可收听。

### 二、流式模式 BiliCast：零存储播客

1. 打开 **BiliCast** 面板。
2. （仅私有内容）点「二维码登录」，用哔哩哔哩 App 扫码绑定 Cookie；公开视频可跳过。
3. 选「类型」并粘贴链接：
   - 单个视频：`https://www.bilibili.com/video/BVxxx`
   - UP 主：空间链接或 UID
   - 收藏夹 / 稍后再看：需登录态 Cookie
   - 网易云音乐电台：`https://music.163.com/#/djradio?id=<id>`
4. 选音质（`quality=64/128/320`，默认 64k 流畅），点「生成」。
5. 复制返回的订阅地址（形如 `/feed/up/<UID>.xml?quality=64`），导入客户端。

> 流式模式不把音频存到服务器；默认由服务端返回 302 把客户端直连 B 站 CDN（原生边下边播），个别节点拦截时设 `BILICAST_DIRECT=0` 回退服务端代理。详见 [BiliCast 流式播客（零存储）](#bilicast-流式播客零存储)。

### 三、在播客客户端里收听

- 支持的客户端：**Apple Podcasts / 小宇宙 / Pocket Casts / Overcast / AntennaPod** 等。
- 操作：在客户端「添加订阅 / 通过 URL 订阅」处粘贴上面拿到的 `.xml` 地址。
- **刷新**：首次订阅、或编辑了播客标题 / 封面后，记得在客户端点「刷新 / 更新此播客」拉取最新 feed（部分客户端会缓存旧 feed）。

### 四、常见场景速查

| 场景 | 怎么做 |
|------|--------|
| 只听某个 UP 主最近 N 集 | BiliCast 生成 `UP 主` 类型，地址加 `?max=20` |
| 把网易云电台当播客 | BiliCast 选「网易云音乐电台」，订阅 `/feed/ncm/<电台ID>.xml` |
| 跨分类做精选合集 | 下载模式建「合集」→ 加音频 → 生成独立 RSS（可设封面 / 删除密码） |
| 分享给朋友 | 把对应的 `.xml` 订阅地址发给他，对方自行在客户端订阅即可 |
| 删音频怕误删 | 删除需输入全局删除密钥（见 [安全机制](#安全机制)） |

---

## 功能特性

- **视频 → 音频** — 单个视频或 UP 主整站批量下载，自动提取音频
- **6 种音频格式** — MP3 / FLAC / M4A / Opus / WAV / 最佳质量
- **RSS 播客源** — 生成 iTunes 兼容的 RSS 2.0 订阅源，可导入 Apple Podcasts、小宇宙等播客客户端
- **分类管理** — 按 UP 主或主题创建分类，音频自动归类
- **合集功能** — 跨分类创建精选合集，支持封面图片上传和密码保护
- **Web 管理面板** — 现代化暗色主题界面，实时任务状态、文件搜索过滤、批量操作
- **实时统计** — 首页 5 秒刷新音频总数、占用空间、磁盘用量、运行时长
- **安全删除** — 全局密钥保护的单个/批量删除，防止误操作
- **一键部署 EXE** — Windows 上无需 Python 环境，双击 `BiliRSS-Deploy.exe` 管理服务器（首次部署 / 更新代码 / 启停 / 日志 / 密钥管理等 11 项功能）
- **Cookie 支持** — 支持传入 B 站 Cookie 以下载仅会员可见内容
- **BiliCast 流式模式（零存储）** — 不落盘音频，直接生成 RSS 播客源；默认 302 把客户端直连 B 站 CDN 做 Range 流式传输（可回退服务端代理），客户端可边下边播
- **BiliCast 音质可选** — 流式子支持 64k / 128k / 320k 音质（`?quality=` 参数，默认 64k 流畅）
- **BiliCast 二维码登录** — 通过 B 站官方扫码登录绑定 Cookie（MySQL 存储），无需手动粘贴
- **BiliCast 第三方音乐平台（网易云音乐）** — 在生成区「类型」选「网易云音乐电台」，粘贴电台链接 `music.163.com/#/djradio?id=xxx` 即可把网易云电台转为播客 RSS；音频经 `/ncm/audio/<song_id>` 302 跳转网易云 CDN 播放（无需登录），编辑/封面/缓存续期与 B 站源一致
- **跨平台** — 本地 Windows 开发 + Linux 服务器生产部署 + Docker 容器化

---

## 技术栈

| 层次 | 技术 |
|------|------|
| Web 框架 | Flask (Python) |
| 模板引擎 | Jinja2 (`render_template_string`) |
| 前端交互 | 原生 JavaScript + Vue 3 (CDN) |
| 主题风格 | Tokyo Night Dark |
| 下载引擎 | yt-dlp |
| 音频转码 | ffmpeg |
| 流式引擎 | BiliCast 纯标准库流式引擎（`stream.py` / `bili_api.py`），默认 302 直连 B 站 CDN、可回退 Range 代理，零第三方依赖 |
| 数据存储 | 下载模式：JSON 文件 (`db.json`)；流式模式：MySQL (`bilicast_cache`) |
| 部署方式 | systemd / Docker / Nginx 反向代理 |

---

## 环境要求

| 依赖 | 最低版本 | 说明 |
|------|----------|------|
| Python | 3.8+ | 推荐 3.10+ |
| Flask | 2.0+ | Web 框架 |
| yt-dlp | 2024.0+ | 视频/音频下载 |
| ffmpeg | 系统安装 | 音频格式转码（必需） |
| paramiko | 2.0+ | 仅部署脚本需要（exe 已内置） |

### 安装依赖

```bash
pip install -r requirements.txt
```

### 安装 ffmpeg

- **Windows**: 从 [ffmpeg.org](https://ffmpeg.org/download.html) 下载，添加到系统 PATH
- **Linux (Ubuntu/Debian)**:
  ```bash
  sudo apt install ffmpeg
  ```
- **macOS**:
  ```bash
  brew install ffmpeg
  ```

---

## 快速开始

### 本地开发

```bash
# 1. 进入项目
cd BRSS

# 2. 安装依赖
pip install -r requirements.txt

# 3. 启动本地服务
python run_local.py
```

启动后访问 `http://127.0.0.1:5000` 即可看到管理面板。

`run_local.py` 自动在项目目录下创建 `local_data/` 文件夹存放所有数据，不会与系统其他路径冲突。

#### PyCharm 运行配置

1. 右键 `run_local.py` → **Run 'run_local'**
2. 或在 PyCharm 中创建运行配置：
   - Script path: `run_local.py`
   - Working directory: 项目根目录
   - Python interpreter: 你的虚拟环境

### Docker 部署

详细说明见 [BiliRSS_Docker_部署手册.md](BiliRSS_Docker_部署手册.md) 。

> ⚠️ `docker-compose.yml` 默认只注入 `BRSS_MYSQL_PASSWORD` / `BRSS_DELETE_SECRET_KEY`。若使用**你自己的 MySQL**，必须在项目根 `.env` 中补充 `BRSS_MYSQL_HOST/PORT/USER/DB`（compose 已透传这些变量），否则容器会回退到镜像内的默认占位符 / 仓库默认值而连不上库。容器本身不含 MySQL，需自建实例。

### 服务器部署

#### 方式一：一键部署 EXE（推荐，无需 Python 环境）

1. 将 `deploy/dist/` 整个文件夹拷贝到 Windows 电脑
2. 填写配置：
   - 编辑 `config.ini` 填服务器 SSH 信息（`SERVER_HOST` / `SERVER_PASS` 或 `SSH_KEY_PATH`）；
   - 把同目录的 `.env.example` **复制为 `.env`**，填入 `BRSS_MYSQL_PASSWORD`（MySQL 密码）与 `BRSS_DELETE_SECRET_KEY`（删除密钥）。部署工具会校验这两项，缺失或仍是占位符将**中止**。
3. 双击 `BiliRSS-Deploy.exe`，按菜单操作

```
════════════════════════════════════════
  BiliRSS 部署工具
════════════════════════════════════════
  1. 首次部署          6. 查看状态
  2. 更新代码          7. 查看日志
  3. 启动服务          8. 卸载服务
  4. 停止服务          9. 查看密钥
  5. 重启服务         10. 修改密钥
                       0. 退出
════════════════════════════════════════
```

**菜单说明**：

| 选项 | 功能 | 说明 |
|------|------|------|
| 1. 首次部署 | git clone → 上传文件 → 安装依赖 → 创建 systemd → 启动 | 全新服务器一键部署 |
| 2. 更新代码 | git pull → 上传文件 → 重启服务 | 日常更新用 |
| 3-5. 启停重启 | systemctl start/stop/restart | 服务控制 |
| 6. 查看状态 | 运行状态 + 端口监听 + 磁盘用量 | 快速诊断 |
| 7. 查看日志 | journalctl 最近 30 行 | 排查问题 |
| 8. 卸载服务 | 停止 + 禁用 + 删除文件 | 需输入 "yes" 确认 |
| 9. 查看密钥 | 显示服务器当前的删除密钥 | 用于删除音频时的验证 |
| 10. 修改密钥 | 修改删除密钥并自动重启服务 | 密钥含特殊字符也能安全替换 |

#### 方式二：Python 脚本部署

```bash
cd BRSS
python deploy/deploy.py
```

功能和 EXE 完全一致，但需要本机安装 Python 3.8+ 和 paramiko。

#### 方式三：手动部署

> ⚠️ **此方式描述已过时，仅作历史参考。** 当前服务器实际以 `bili_rss/` Python 包 + gunicorn 运行，并非展平成单文件 `python app.py`。手动部署请直接上传整个 `bili_rss/` 包与 `requirements.txt`、重写 systemd 单元并重启服务（逻辑同方式二），下方 scp 命令的路径已不匹配。

```bash
# 上传主程序和模板
scp bili_rss/app.py root@<服务器IP>:/opt/bili-rss/app.py
scp bili_rss/templates/index.py root@<服务器IP>:/opt/bili-rss/templates_index.py
scp bili_rss/templates/category.py root@<服务器IP>:/opt/bili-rss/templates_category.py

# 重启服务
ssh root@<服务器IP> "systemctl restart bilisrs"
```

#### 运维命令

```bash
# 查看状态 + 实时日志
systemctl status bilisrs
journalctl -u bilisrs -f

# 查看音频占用
du -sh /opt/bili-rss/audio/
```

#### 部署文件映射

| 本地文件 | 服务器路径 |
|----------|------------|
| `bili_rss/app.py` | `/opt/bili-rss/app.py` |
| `bili_rss/templates/index.py` | `/opt/bili-rss/templates_index.py` |
| `bili_rss/templates/category.py` | `/opt/bili-rss/templates_category.py` |

> **设计说明**: 本地使用 Python 包结构（`bili_rss/` + 相对导入），服务器展平为单文件以便直接 `python app.py` 运行。部署脚本会自动完成 import 重写。

#### 配置说明（config.ini）

```ini
[BiliRSS Deploy]
SERVER_HOST = 192.168.124.20    # 服务器 IP
SERVER_USER = root              # SSH 用户
SERVER_PORT = 22                # SSH 端口
SERVER_PASS =                   # SSH 密码（与密钥二选一）
SSH_KEY_PATH =                  # SSH 密钥路径（与密码二选一）
APP_PORT = 5000                 # 应用端口
REPO_URL = https://example.com/your-username/BRSS.git   # Git 仓库地址（示例；当前 deploy.py 直接上传本地文件，git clone 流程已不主用）
REMOTE_BASE = /opt/bili-rss     # 服务器部署路径
SERVICE_NAME = bilisrs          # systemd 服务名
```

> 配置优先级：**环境变量** > `config.ini` > 默认值。支持 `BILI_RSS_BASE_URL`、`SERVER_HOST`、`SERVER_PASS` 等环境变量覆盖。

---

## 项目结构

```
BRSS/
├── bili_rss/                        # 主应用包
│   ├── __init__.py                  # 包标识
│   ├── app.py                       # Flask 入口 + 路由（下载 + 流式）
│   ├── stream.py                    # BiliCast 零存储流式引擎（RSS 生成 + 302 直连 CDN / Range 代理）
│   ├── bili_api.py                  # B 站 API 封装（WBI 签名、DASH 解析，纯标准库）
│   ├── qr_cookie.py                 # BiliCast Cookie 存储（MySQL）+ 二维码登录
│   └── templates/                   # HTML 模板（作为 Python 模块）
│       ├── __init__.py
│       ├── index.py                 # 首页模板
│       └── category.py              # 合集页模板
│
├── deploy/                          # 部署工具
│   ├── deploy.py                   # 交互式部署脚本（11 项菜单）
│   ├── build_exe.py                # PyInstaller 打包脚本
│   ├── config.ini                  # 部署配置示例
│   └── dist/                       # 打包输出
│       ├── BiliRSS-Deploy.exe      # Windows 一键部署 EXE
│       └── config.ini              # EXE 同目录配置文件
│
├── scripts/                         # 辅助脚本
│   ├── create_task.py              # 通过 HTTP API 创建下载任务
│   ├── test_wbi_api.py             # 测试 Bilibili wbi API
│   ├── test_wbi_server.py          # 测试 API（使用服务器 cookie）
│   └── test_polymer_api.py         # 测试 Polymer 动态 API
│
├── run_local.py                     # 本地开发入口
├── regen_rss.py                     # 手动 RSS 重新生成
├── requirements.txt                 # Python 依赖
├── Dockerfile                       # Docker 镜像构建
├── docker-compose.yml              # Docker Compose 配置
├── UPDATE.md                        # 更新日志
├── BiliRSS_Docker_部署手册.md        # Docker 部署教程
├── README.md                        # 本文件
└── LICENSE                          # MIT License
```

### 服务器端数据目录

```
/opt/bili-rss/
├── app.py                   # 主应用
├── templates_index.py       # 首页模板
├── templates_category.py    # 合集模板
├── db.json                  # JSON 数据库
├── audio/                   # 音频文件 (.mp3/.flac/.m4a 等)
├── meta/                    # 元数据 (.info.json)
├── rss/                     # RSS XML 文件
├── cookies/                 # Cookie 文件
└── covers/                  # 合集封面图片
```

---

## 使用指南

### 下载音频

#### 单个视频

1. 打开管理面板，定位到「下载管理」标签页
2. 选择或创建分类
3. 粘贴 B 站视频链接（如 `https://www.bilibili.com/video/BV1xx411c7mD` 或直接输入 `BV1xx411c7mD`）
4. 选择音频格式（默认 MP3）
5. 如有需要，填写 B 站 Cookie
6. 点击「创建任务」

#### UP 主整站下载

1. 类型切换为「UP 主」
2. 粘贴 UP 主空间链接（如 `https://space.bilibili.com/123456`）或直接输入 UID
3. 服务会自动拉取该 UP 主的全部视频列表，跳过已下载的，只下载新增视频

### 分类与合集

**分类（Category）**：按 UP 主或主题对已下载音频进行分组，每个分类有独立的 RSS 订阅源。

**合集（Collection）**：精选跨分类的音频集合，支持：
- 自定义名称和描述
- 上传封面图片（JPG/PNG/GIF/WEBP）
- 设置删除密码保护
- 独立 RSS 订阅源

### 文件管理

- **搜索过滤**: 按标题、BV 号、UP 主名称搜索
- **格式筛选**: 按音频格式（MP3/FLAC/M4A 等）过滤
- **批量选择**: 勾选多个文件，使用底部批量操作栏
- **添加到合集**: 选中文件一键加入指定合集
- **删除**: 需要输入全局删除密钥验证，防止误操作

### Cookie 配置

BiliRSS 使用全局 Cookie 机制。获取方法：
1. 浏览器登录 B 站 → F12 → Application → Cookies → `bilibili.com`
2. 复制完整 Cookie 字符串，粘贴到管理面板

---

## RSS 订阅

### 订阅地址

| 类型 | 地址格式 |
|------|----------|
| 全局 | `http://<IP>:5000/rss/all.xml` |
| 分类 | `http://<IP>:5000/rss/<类别ID>.xml` |
| 合集 | `http://<IP>:5000/rss/col_<合集ID>.xml` |

### BiliCast 流式订阅（零存储）

BiliCast 不下载音频，直接生成 RSS，音频由服务端代理流式传输：

| 类型 | 地址格式 | 说明 |
|------|----------|------|
| 单个视频 | `http://<IP>:5000/feed/bv/<BV号>.xml` | 如 `/feed/bv/BV1xx411c7mD.xml` |
| UP 主 | `http://<IP>:5000/feed/up/<UID>.xml?max=N` | N=单集数量，0 或省略为全部 |
| 收藏夹 | `http://<IP>:5000/feed/fav/<media_id>.xml?max=N` | 需登录态 Cookie |
| 稍后再看 | `http://<IP>:5000/feed/watchlater.xml?max=N` | 需登录态 Cookie |
| 网易云音乐电台 | `http://<IP>:5000/feed/ncm/<电台ID>.xml?quality=64` | 粘贴电台链接生成，音频 302 跳网易云 CDN，无需登录 |

所有 BiliCast 订阅源均支持 `?quality=64|128|320` 音质参数（默认 64k 流畅，按请求 qn 精确选流）。Feed 中的音频链接指向 `/stream/<BV号>?quality=N`；默认服务端返回 302 将客户端直连 B 站 CDN 原生 Range 流式播放（设 `BILICAST_DIRECT=0` 可回退服务端代理），兼容 Apple Podcasts / AntennaPod / Pocket Casts 等支持流式播放的客户端。

### 支持的播客客户端

RSS 输出兼容 iTunes 播客规范（`xmlns:itunes`），支持 `itunes:category`、`itunes:image`、`itunes:duration`、`itunes:author` 等扩展字段。

可导入 **Apple Podcasts**、**小宇宙**、**Pocket Casts**、**Overcast**、**AntennaPod** 等主流播客应用。

> **提示**：小宇宙等客户端采用「先下载后播放」模型，会自动完整下载单集后再播放（属客户端行为）；下载模式下单集为本地文件，流式模式下单集默认由服务端 302 直连 B 站 CDN（亦可回退代理），均会尽量加速，但「边下边播」的真·流式体验需使用支持 HTTP Range 播放的客户端（如 Apple Podcasts、AntennaPod）。

---

## BiliCast 流式播客（零存储）

BiliCast 是 BiliRSS 内置的**零存储流式模块**：它把 B 站内容直接转成 RSS 播客源，但**不把音频落盘**。默认情况下，服务端对 `/stream/<bvid>` 返回 **302 重定向**到 B 站最新签名的音频地址，客户端直接从 B 站边缘节点拉流（原生支持 HTTP Range → 真·边下边播，且不占服务器带宽）；个别 CDN 节点拦截第三方请求时，设环境变量 `BILICAST_DIRECT=0` 即回退为服务端 Range 感知代理。适合不想占用服务器磁盘、希望即时收听的场景。

### 内容类型

| 类型 | 含义 | 登录要求 |
|------|------|----------|
| 单个视频（BV） | 某一集 B 站视频转音频 | 公开视频无需登录 |
| UP 主 | 该 UP 主的全部 / 最近 N 个视频 | 公开视频无需登录 |
| 收藏夹 | 指定收藏夹内的视频 | 需绑定的登录 Cookie（私有收藏夹） |
| 稍后再看 | 登录账号的「稍后再看」列表 | 需绑定的登录 Cookie |
| 网易云音乐电台 | 网易云音乐电台节目转音频（第三方平台） | 公开电台无需登录 |

### 三步订阅

1. **（私有内容）扫码登录**：在 BiliCast 面板点击「二维码登录」，用哔哩哔哩 App 扫码绑定 Cookie（存于 MySQL，默认 7 天有效期）。
2. **生成 RSS**：粘贴 B 站链接（视频 / UP 主空间 / 收藏夹 `favlist?fid=` / 稍后再看），选择音质，点击「生成」。后端自动识别类型并返回订阅源地址（如 `/feed/up/123456.xml?quality=64`）。
3. **导入客户端**：把订阅源地址复制到 Apple Podcasts / AntennaPod / Pocket Casts 等客户端即可收听。

### 边下边播原理

- **默认（302 直连 CDN）**：`GET /stream/<bvid>?quality=N` 返回 `302` 重定向到 B 站最新签名的 DASH 音频地址（`Location` + `Accept-Ranges: bytes`），客户端随后直接从 B 站边缘节点拉流。B 站 CDN 原生支持 HTTP Range，因此客户端可边接收边播放，且完全不占用你的服务器带宽。
- **回退（服务端代理）**：若某音频 CDN 节点拦截第三方请求（极少），在运行环境设置 `BILICAST_DIRECT=0` 即切换为服务端 Range 感知代理——读取客户端 `Range` 头转发给 B 站，以 `256KB` 分块（生成器模式、**不缓冲整文件**）流式吐出，同样支持边下边播。
- 配合 `?quality=64` 默认音质（按请求的 qn 精确选流，而非恒取最高码率），单集体积小、起播快。

### 二维码登录

- 端点：`POST /qr/generate` 生成 B 站官方登录二维码；`GET /api/qr/check?qrcode_key=...` 轮询登录状态；`GET /api/cookie/status` 查看绑定状态。
- Cookie 通过 `qr_cookie.py` 存入 MySQL（表 `bili_cookies`），过期后重新扫码即可。

### 缓存

BiliCast 用 MySQL 做三级缓存，降低对 B 站 API 的频繁调用：

| 缓存项 | 表 | TTL |
|--------|----|-----|
| 视频元数据 | `bilicast_cache`（meta） | 12 小时 |
| 播放地址（playurl） | `bilicast_cache`（playurl，含 quality） | 10 分钟 |
| Feed XML | `bilicast_cache`（feed） | 30 分钟 |

### 管理接口

| 方法 | 路径 | 说明 |
|------|------|------|
| `POST` | `/api/bilicast/generate` | 解析链接生成 BiliCast RSS（返回 `feed_path`） |
| `GET` | `/api/bilicast/links` | 已生成的 BiliCast 链接列表 |
| `DELETE` | `/api/bilicast/link/<id>` | 删除已生成的链接 |
| `PUT` | `/api/bilicast/link/<id>` | 编辑标题 / 自定义封面 |
| `POST` | `/api/bilicast/link/<id>/cover` | 上传自定义封面图 |

### 网易云音乐电台（第三方平台）

BiliCast 也支持把**网易云音乐电台**（非 B 站来源）转为播客 RSS：

- **生成**：在 BiliCast 生成区「类型」选「网易云音乐电台」，粘贴电台链接（如 `https://music.163.com/#/djradio?id=975707144`，也支持 `https://music.163.com/djradio/<id>`），点击「生成」。
- **订阅地址**：`http://<IP>:5000/feed/ncm/<电台ID>.xml?quality=64`（沿用 `?quality=` 参数语义，默认 64k 流畅）。
- **音频播放**：单集 `<enclosure>` 指向 `/ncm/audio/<song_id>`，服务端返回 **302** 跳转网易云 `/song/media/outer/url` 直链（带 `Referer: https://music.163.com/`），客户端直连网易云 CDN，服务端零存储、不占带宽。
- **编辑 / 缓存**：与 B 站源完全一致——编辑标题或封面会立即清除该链接 RSS 缓存，后台 sweeper 自动续期；列表图标为 🎵。
- **全量分页**：电台节目可能多达数百期，`build_ncm_rss` 会自动翻页拉取**全部**节目（已验证 381 期电台完整输出，不再只取前 60 期）。可用环境变量调优：`NCM_PAGE_SIZE`（每页条数，默认 100，上限 500）、`NCM_PAGE_DELAY`（翻页间隔秒，默认 1.0，用于规避网易云对连续请求的限流）；翻页失败会自动重试，未拉全时不写入缓存（下次请求/后台 sweeper 会自动补满）。
- **实现**：`bili_rss/netease.py`，通过网易云标准 `weapi` 加密（`AES-128-CBC ×2 + RSA` 无填充，公钥来自官方 `NeteaseCloudMusicApi`）调用 `/weapi/dj/program/byradio` 拉取节目，请求直连网易云（绕过本地代理）。

---

## 音频格式说明

| 格式 | 扩展名 | 特点 | 适用场景 |
|------|--------|------|----------|
| MP3 | `.mp3` | 兼容性最好 | 日常收听 |
| FLAC | `.flac` | 无损压缩，文件较大 | 发烧友、存档 |
| M4A | `.m4a` | Apple 生态友好 | iPhone/iPad/Mac 用户 |
| Opus | `.opus` | 最低码率下音质优异 | 节省存储 |
| WAV | `.wav` | 未压缩原始数据 | 后期处理 |
| 最佳质量 | 自动 | yt-dlp 自动选择 | 不确定时使用 |

---

## API 参考

> 所有 API 返回 JSON，`ok` 字段表示操作是否成功。

### 分类

| 方法 | 路径 | 说明 |
|------|------|------|
| `POST` | `/api/category` | 创建分类 |
| `DELETE` | `/api/category/<cat_id>` | 删除分类 |

### 合集

| 方法 | 路径 | 说明 |
|------|------|------|
| `POST` | `/api/collection` | 创建合集 |
| `DELETE` | `/api/collection/<col_id>` | 删除合集 |
| `POST` | `/api/collection/<col_id>/add` | 添加音频到合集 |
| `POST` | `/api/collection/<col_id>/remove` | 从合集移除音频 |
| `POST` | `/api/collection/<col_id>/cover` | 上传封面图 |

### 任务

| 方法 | 路径 | 说明 |
|------|------|------|
| `POST` | `/api/task` | 创建下载任务 |
| `DELETE` | `/api/task/<task_id>` | 删除任务记录 |
| `POST` | `/api/task/<task_id>/download` | 重新下载 |

**创建任务参数** (`/api/task`):

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `category_id` | string | 是 | 分类 ID |
| `url` | string | 是 | 视频链接/BV号 或 UP 主链接/UID |
| `url_type` | string | 是 | `video` 或 `up` |
| `cookie` | string | 否 | B 站 Cookie 字符串 |
| `audio_format` | string | 否 | 音频格式，默认 `mp3` |

### 音频管理

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/api/audio/list` | 获取音频列表（支持 `?search=` 过滤） |
| `DELETE` | `/api/audio/<bv_id>` | 删除单个音频（需 `secret_key`） |
| `POST` | `/api/audio/batch-delete` | 批量删除（需 `secret_key` + `bv_ids`） |
| `POST` | `/api/audio/verify-key` | 验证删除密钥 |

### 统计与状态

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/api/stats` | 动态统计 |
| `GET` | `/api/status` | 任务下载状态（SSE） |
| `GET` | `/api/server-status` | 服务器磁盘与运行时长 |
| `POST` | `/api/rss/regenerate` | 手动重新生成 RSS |

### BiliCast 流式

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/feed/bv/<bvid>.xml` | 单视频播客 RSS（`?quality=`） |
| `GET` | `/feed/up/<uid>.xml` | UP 主播客 RSS（`?max=&quality=`） |
| `GET` | `/feed/fav/<media_id>.xml` | 收藏夹播客 RSS（`?max=&quality=`，需登录） |
| `GET` | `/feed/watchlater.xml` | 稍后再看 RSS（`?max=&quality=`，需登录） |
| `GET` | `/stream/<bvid>` | 302 直连 B 站 CDN 的 DASH 音频（`?quality=`；`BILICAST_DIRECT=0` 回退代理） |
| `GET` | `/cover/<bvid>` | 封面图反防盗链代理 |

### 二维码登录（BiliCast Cookie）

| 方法 | 路径 | 说明 |
|------|------|------|
| `POST` | `/qr/generate` | 生成 B 站官方登录二维码 |
| `POST` | `/qr/generate-manual` | 生成手动提交 Cookie 的二维码（兜底） |
| `POST` | `/qr/submit` | 手动提交 Cookie 字符串 |
| `GET` | `/api/qr/check` | 轮询扫码登录状态 |
| `GET` | `/api/cookie/status` | 当前 Cookie 绑定状态 |
| `GET` | `/api/cookie/health` | Cookie 健康检测 |

---

## 配置与密钥（脱敏部署）

所有敏感配置均通过**环境变量**注入，仓库与镜像副本不含真实密钥。**脱敏副本在部署前必须先填写配置**——部署工具（`deploy.py` / `setup_server.sh`）会强制校验，缺失或仍为占位符将**中止并提示**。

### 已脱敏（副本中不含真实值）

| 位置 | 脱敏方式 |
|------|----------|
| `bili_rss/app.py` 的 `DELETE_SECRET_KEY` | 默认值占位符 `CHANGE_ME_BEFORE_DEPLOY`，真实值由 `BRSS_DELETE_SECRET_KEY` 环境变量注入 |
| `bili_rss/qr_cookie.py` 的 `MYSQL_PASSWORD` | 默认值占位符 `CHANGE_ME_BEFORE_DEPLOY`，真实值由 `BRSS_MYSQL_PASSWORD` 环境变量注入 |
| 本地 `.env`（真实密钥） | 被 `desensitize.py` 排除，不会进入副本 |
| `.workbuddy/` | 记忆/日志文件，可能含密钥片段，被排除 |
| `deploy/history/` | 历史归档含旧版真实密钥，被排除 |
| `.venv/`、`.git/`、`.idea/`、`local_data/`、`build/`、`dist/` | 冗余 / 本地数据，被排除 |

> 校验：运行 `python desensitize.py` 后会做回归扫描，若副本中误带 `.env` 或出现硬编码密钥/密码即报错退出。

### 必须的环境变量
| 变量 | 说明 | 默认值（占位符） |
|------|------|------------------|
| `BILI_RSS_BASE_URL` | 公网访问地址（生成 RSS enclosure 用），如 `http://your-server-ip-or-domain` 或 `https://your.domain` | 无（自动按请求 Host 推断） |
| `BRSS_MYSQL_HOST/PORT/USER/DB` | MySQL 连接信息 | 仓库 / 脱敏副本中为占位符 `mysql.example.com`，**部署到你自己的 MySQL 时必须改成你的地址 / 端口 / 用户 / 库名** |
| `BRSS_MYSQL_PASSWORD` | MySQL 密码（**敏感**） | `CHANGE_ME_BEFORE_DEPLOY` |
| `BRSS_DELETE_SECRET_KEY` | 全局删除密钥（**敏感**） | `CHANGE_ME_BEFORE_DEPLOY` |

### 部署前必填配置（脱敏副本步骤）

1. **创建 `.env`**：复制 `.env.example` → `.env`，填入：
   - `BRSS_MYSQL_PASSWORD` —— 真实 MySQL 密码（**必填**，否则 MySQL 连接失败）
   - `BRSS_DELETE_SECRET_KEY` —— 强随机删除密钥（**必填**，否则删除功能不可用）
   - `BILI_RSS_BASE_URL` —— 公网地址，如 `http://your-server-ip-or-domain:5000`（推荐显式填写，避免 enclosure 链接错乱）
2. **填写 `deploy/config.ini`**：
   - `SERVER_HOST` —— 目标服务器 IP（如 `your-server-ip-or-domain`）
   - `SERVER_PASS` 或 `SSH_KEY_PATH` —— 二选一填 SSH 密码或私钥路径（**必填**，否则无法登录）
3. **（必填，若用你自己的 MySQL）**：`BRSS_MYSQL_HOST/PORT/USER/DB` 在脱敏副本中为占位符，必须改成你自己的 MySQL 地址 / 端口 / 用户 / 库名（密码另填 `BRSS_MYSQL_PASSWORD`）。若仍用默认占位符，容器 / 服务将连不上数据库。

### 部署工具的自动校验

- `python deploy/deploy.py` 选择「1.首次部署 / 2.更新代码」时，会先调用配置校验：
  - `.env` 不存在，或 `BRSS_MYSQL_PASSWORD` / `BRSS_DELETE_SECRET_KEY` 仍为占位符 → **中止并列出缺失项**
  - `SERVER_PASS` 与 `SSH_KEY_PATH` 均为空 → **中止并提示填 SSH 凭据**
  - 也可选菜单 **`9.检查部署配置`** 提前核对（不连服务器）
- 服务器端 `sudo bash setup_server.sh` 在缺少 `BRSS_MYSQL_PASSWORD` / `BRSS_DELETE_SECRET_KEY` 时也会**直接报错退出**，并打印注入方式。

### 本地开发
1. 复制 `.env.example` 为 `.env`：`cp .env.example .env`
2. 在 `.env` 填入真实值（MySQL 密码、删除密钥）。`.env` 已被 `.gitignore` 忽略，不会提交
3. 正常 `python run_local.py` 即可，应用启动自动 `load_dotenv()` 加载

### 生成脱敏上传副本（推 Gitee / 部署前）
运行 `python desensitize.py`（默认镜像到 `~/Desktop/BRSS`，可用环境变量 `BRSS_DESKTOP_DST` 覆盖）：
- 自动排除 `.venv/.git/.idea/.env/local_data/deploy/dist/deploy/history/.workbuddy` 等冗余/敏感目录
- 对产物做回归扫描：若误带 `.env` 或出现硬编码密钥/密码即报错退出
- 校验通过后，将 `Desktop/BRSS` 推送到 Gitee 或用于部署

### 服务器注入（任选其一）
- **systemd（内网部署）**：`deploy/deploy.py` 自动把本机 `.env` 中的 `BRSS_DELETE_SECRET_KEY` / `BRSS_MYSQL_PASSWORD` 写入 systemd 的 `Environment=`
- **Docker**：`docker-compose.yml` 已含这两项，从 compose 项目根 `.env` 读取（与本地开发同一份 `.env` 即可）
- **手动**：在 systemd unit 或容器 env 显式设置上述变量

---

## 安全机制

### 全局删除密钥

删除音频文件需要提供预置的全局密钥。密钥的 SHA256 哈希用于验证，密钥本身**通过环境变量 `BRSS_DELETE_SECRET_KEY` 注入（仓库仅保留占位符默认值 `CHANGE_ME_BEFORE_DEPLOY`，不含真实密钥）**。

- **查看/修改密钥**：通过部署 EXE 菜单选项 9/10 直接读写服务器 systemd 服务的 `BRSS_DELETE_SECRET_KEY` 环境变量，修改后自动 `daemon-reload` + 重启生效（不再硬编码进 `app.py`）
- **本地开发**：在项目根 `.env` 写入 `BRSS_DELETE_SECRET_KEY=你的强随机密钥` 即可（`.env` 已被 `.gitignore` 忽略，不会进仓库）
- **使用方式**：管理面板删除操作时弹窗输入密钥，本次会话缓存（sessionStorage），无需反复输入

### 合集密码保护

创建合集时可设置独立的删除密码（SHA256 哈希存储），删除该合集时必须提供正确密码。

---

## 常见问题

### Q: 下载报错 `ffmpeg not found`？

A: 需要系统安装 ffmpeg。Windows: [ffmpeg.org](https://ffmpeg.org) 下载并添加 PATH；Linux: `sudo apt install ffmpeg`。

### Q: UP 主整站下载提示「未找到视频」？

A: 部分 UP 主动态 API 需登录态 Cookie，请在创建任务时填写有效的 B 站 Cookie。

### Q: RSS 中音频链接指向 127.0.0.1 / localhost？

A: 生成 RSS（如下载完成后自动生成）在后台线程进行，链接主机名按以下优先级确定：

1. **环境变量 `BILI_RSS_BASE_URL`（最高优先，推荐）**：设为公网地址，例如
   `BILI_RSS_BASE_URL=http://你的服务器IP:5000`，systemd 用 `Environment=`、
   Docker 用 `docker-compose.yml` 的环境变量配置。**这是最稳妥的方式**，后台生成 RSS 不再依赖“最近一次访问地址”。
2. 否则用「最近一次非回环访问地址」——即通过公网 IP/域名访问页面时记录的地址。
3. **不会再用 `127.0.0.1`/`localhost` 这类回环地址污染链接**（已修复：经本地回环访问时只回显给你自己，不会写进订阅链接）。

注意：若你只通过 `http://127.0.0.1:5000` 访问、又未设置 `BILI_RSS_BASE_URL`，后台生成的 RSS 仍拿不到可用公网地址——**务必设 `BILI_RSS_BASE_URL` 或改用公网 IP/域名访问页面**。从 v9 起，Feed 缓存内不再写死主机名（统一用占位符、请求时再替换），**编辑播客标题/封面会立即清除该链接缓存**，并由后台 sweeper 每约 2 分钟对即将过期的订阅源提前续期，多数情况下无需手动刷新。

### Q: 修改了 BiliCast 播客的标题/封面，RSS 里没变？

A: v9 已修复：编辑接口会调用 `_invalidate_feed_cache` 主动清掉该链接的 RSS 缓存，下一次访问即返回最新内容。若仍看到旧的，多半是 Apple Podcasts / 播放器自身的客户端缓存，在播放器里「刷新 / 更新此播客」即可。

### Q: 为什么 RSS 有时第一次打开要等一下？

A: Feed 缓存 TTL 为 30 分钟，过期后第一次访问需实时拉取 B 站。v9 起有后台 sweeper 对「已订阅」的链接提前续期（提前约 5 分钟），正常订阅场景下基本不会触发等待；未保存为订阅链接的临时 feed 仍需在过期后首次访问时重建。

### Q: 如何更换删除密钥？

A: 使用部署 EXE 的「10. 修改密钥」选项，输入新密钥后会写入服务器 systemd 服务的 `BRSS_DELETE_SECRET_KEY` 环境变量并自动重启生效。或手动在 systemd unit / 容器 env 中设置 `BRSS_DELETE_SECRET_KEY` 后重启服务（不再需要改 `app.py` 源码）。

### Q: 如何部署到新服务器？

A: 使用部署 EXE 的「1. 首次部署」一键完成，或参考 [BiliRSS_Docker_部署手册.md](BiliRSS_Docker_部署手册.md) 使用 Docker 部署。

### Q: BiliCast 音频无法播放 / 返回 403？

A: BiliCast 默认对 `/stream/<bvid>` 返回 302 将客户端直连 B 站 CDN。个别音频 CDN 节点可能拦截第三方请求而返回 403（音频一般无需 Referer，封面图才需要），或视频为区域限制 / 已下架。请确认网络能正常访问 B 站；若直连持续 403，在运行环境设置 `BILICAST_DIRECT=0` 回退服务端代理（代理侧已带 `Referer` / `User-Agent` 头）即可。

### Q: BiliCast 支持边下边播吗？

A: 支持。服务端 `/stream` **默认返回 302 重定向**到 B 站最新签名的音频地址，客户端直接连 B 站 CDN 原生 Range 流式播放，完全不占服务器带宽；个别节点拦截时设 `BILICAST_DIRECT=0` 回退为服务端 Range 代理（转发客户端 `Range`、返回 `Accept-Ranges: bytes`、256KB 分块不缓冲整文件）。使用支持 HTTP Range 流式播放的客户端（如 Apple Podcasts、AntennaPod、Pocket Casts）即可边下边播。**小宇宙**等客户端采用「先下载后播放」模型，会自动完整下载后再播放，属客户端行为，服务端无法改变，但下载源已尽量加速。

### Q: BiliCast 需要 MySQL 吗？

A: 是。BiliCast 的元数据 / 播放地址 / Feed XML 缓存与扫码登录 Cookie 均存储在 MySQL（表 `bilicast_cache`、`bili_cookies`），通过 `BRSS_MYSQL_*` 环境变量（见 `bili_rss/qr_cookie.py`）配置，需自行提供 MySQL 实例。下载模式（BiliRSS）仍使用 JSON 文件，两者互不依赖。

### Q: 如何生成网易云音乐电台的播客 RSS？

A: 在 BiliCast 生成区「类型」下拉选择「网易云音乐电台」，粘贴电台链接（形如 `https://music.163.com/#/djradio?id=975707144`，也支持 `https://music.163.com/djradio/<id>`），点击「生成」即可得到订阅源（如 `/feed/ncm/975707144.xml?quality=64`）。单集音频经 `/ncm/audio/<song_id>` 返回 302 跳转到网易云 CDN 直接播放，**无需登录**。编辑标题/封面会立即失效并重生 RSS，缓存过期由后台 sweeper 自动续期，体验与 B 站源一致。电台请求直连网易云（绕过本地代理）。

### Q: 网易云音乐单集音频无法播放？

A: 单集音频通过服务端 302 重定向到网易云 `/song/media/outer/url` 直链（带 `Referer: https://music.163.com/`）。若客户端拉流失败，多为网络无法访问网易云 CDN，或该节目在网易云下架 / 地区限制；服务端本身不存储音频，无法回退代理。若需排查，可直接在浏览器打开对应 `/ncm/audio/<song_id>` 看是否 302 到可用的 `music.163.com` CDN 地址。

---

## 更新日志

详见 **[UPDATE.md](UPDATE.md)**

---

## 许可证

MIT License — 详见 [LICENSE](LICENSE)

---

*BiliRSS — 把 B 站变成你的私人播客*
