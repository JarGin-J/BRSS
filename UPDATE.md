# BiliRSS 更新日志

## v11 — 2026-08-01（密钥脱敏与部署配置外置）

### 变更
- **敏感配置全部改为「环境变量 + 占位符默认值」**：`bili_rss/app.py` 的 `DELETE_SECRET_KEY` 改为读取 `BRSS_DELETE_SECRET_KEY`（默认 `CHANGE_ME_BEFORE_DEPLOY`）；`bili_rss/qr_cookie.py` 的 `MYSQL_PASSWORD` 默认改为占位符（读取 `BRSS_MYSQL_PASSWORD`）。仓库与镜像副本不再含真实密钥
- **新增 `.env` / `.env.example`**：本地真实值写在项目根 `.env`（已被 `.gitignore` 忽略，不会进仓库）；`.env.example` 为模板提交进仓库。应用启动自动 `load_dotenv()` 加载
- **新增 `desensitize.py`**：一键生成脱敏上传副本（默认镜像到 `~/Desktop/BRSS`，可用环境变量 `BRSS_DESKTOP_DST` 覆盖）。自动排除 `.venv/.git/.idea/.env/local_data/deploy/dist/deploy/history/.workbuddy` 等，并对产物做回归扫描（命中硬编码密钥/密码或误带 `.env` 即报错退出），确保推 Gitee / 部署前无密钥泄露
- **部署侧 env 注入对齐**：
  - `deploy/deploy.py`（systemd 内网部署）新增 `_build_systemd_env`，把 `BRSS_DELETE_SECRET_KEY` / `BRSS_MYSQL_PASSWORD` 注入 systemd 服务的 `Environment=`（从本机 `.env` 读取）；密钥管理（查看/修改）改为读写 systemd 环境变量
  - `docker-compose.yml` 新增 `BRSS_MYSQL_PASSWORD` / `BRSS_DELETE_SECRET_KEY` 注入（从 compose 项目根 `.env` 读取）
- **`requirements.txt`** 增加 `python-dotenv>=1.0`；`.gitignore` 增加 `deploy/history/`

### 使用
- 本地开发：复制 `.env.example` 为 `.env` 填入真实值即可，代码无需改动
- 生成脱敏副本：`python desensitize.py`（校验通过后把 `Desktop/BRSS` 推 Gitee）
- 服务器：通过环境变量注入真实密钥，切勿把真实值写回代码

---

## v10 — 2026-07-31（第三方音乐平台：网易云音乐）

### 新增
- **网易云音乐播客 RSS 模块**：新增 `bili_rss/netease.py`，支持把网易云音乐电台（`music.163.com/#/djradio?id=xxx`）生成为播客 RSS，导入 Apple Podcasts / 小宇宙等。复用既有 `bilicast_cache` 缓存表、编辑/封面失效、后台自动续期，体验与 BiliCast 完全一致
- **weapi 加密对接**：实现网易云标准请求加密（AES-128-CBC ×2 + RSA 无填充，公钥来自官方 `NeteaseCloudMusicApi`），通过 `/weapi/dj/program/byradio` 拉取节目列表，`/song/media/outer/url?id=` 直链播放（无需登录）
- **页面入口**：BiliCast 生成区「类型」下拉新增「网易云音乐电台」；粘贴电台链接即可生成（图标 🎵），编辑/封面/删除/RSS 复制与 B 站源通用
- **音频代理路由**：`/feed/ncm/<id>.xml` 生成 RSS，单集音频走 `/ncm/audio/<song_id>` 302 跳转至网易云 CDN（带 Referer），客户端直接拉流
- **缓存键对齐**：NCM 缓存键形如 `ncm:<id>:all:q64:ct::cc:`，与失效前缀 `ncm:<id>:`、sweeper 续期完全匹配，编辑标题/封面立即生效、过期自动续

### 修复
- **网易云 RSS 只显示前 60 期的缺陷**：早期 `build_ncm_rss` 仅拉取单页（受 `NCM_FEED_LIMIT` 默认 60 限制），电台有 381 期却只输出 60 期。改为 `get_all_programs` 自动翻页拉取全部节目（已验证 381 期完整输出）；同时把 NCM 缓存 schema 升到 `v2` 以孤立旧的 60 期缓存，并仅在拉全时才写缓存（限流导致未拉全时不缓存，下次请求 / sweeper 自动补满）

### 注意
- 网易云请求绕过本地代理直连（`ProxyHandler({})`），与 BiliCast 背景线程续期共用同一管线
- 全量分页：默认每页 `NCM_PAGE_SIZE=100`（上限 500）、翻页间隔 `NCM_PAGE_DELAY=1.0s` 规避网易云限流；翻页失败自动重试，未拉全时不写入缓存

---

## v9 — 2026-07-30（BiliCast 缓存与编辑体验）

### 修复
- **编辑播客信息（标题/封面）立即生效**：修改 BiliCast 链接的自定义标题或封面后，调用 `stream._invalidate_feed_cache(link_id)` 主动清除该链接的 RSS 缓存，下一次访问即返回最新 RSS，不再被旧的 30 分钟缓存顶住
- **RSS 缓存与主机名解耦**：Feed XML 内所有自引用地址（enclosure / 单集封面 / 频道图）改用 `__BILI_RSS_BASE__` 占位符，仅在「被请求时」替换为真实 `base_url`。同一份缓存既能被 127.0.0.1 访问也能被公网访问，彻底杜绝错误主机名残留

### 新增
- **Feed 缓存后台自动续期**：新增守护线程 `_start_feed_cache_sweeper`，每 `BILICAST_FEED_SWEEP_INTERVAL`（默认 120s）扫描已订阅的 BiliCast 链接，对即将在 `BILICAST_FEED_REFRESH_LEAD`（默认 300s）内过期的 Feed 缓存提前重建。监听器不再因缓存过期被迫等待整轮 B 站 API 拉取；设 `BILICAST_DISABLE_SWEEPER=1` 可关闭

---

## v8 — 2026-07（修复与健壮性）

### 修复
- **RSS 链接主机名修复（不再写 127.0.0.1）**：`BILI_RSS_BASE_URL` 环境变量成为后台生成 RSS 的权威地址（最高优先）；`get_base_url()`/`_get_base_url()` 不再把 `127.0.01`/`localhost` 这类回环地址记入链接（访问本地只回显给你自己，不污染订阅链接）；BiliCast 订阅链接同理
- **下载后文件库自动刷新（问题1）**：下载任务在后台线程完成后，前端 `pollStatus` 自动调用 `loadFiles()` 刷新「文件管理」音频库与统计，无需手动刷新页面；切换文件 tab 时也自动刷新
- **BiliCast 删除链接加鉴权**：`DELETE /api/bilicast/link/<id>` 需 `DELETE_SECRET_KEY` 校验，复用前端密钥弹窗，避免未授权枚举删除
- **qr_cookie 启动健壮性**：`init_table`/`_init_link_table` 在 MySQL 不可达时不再抛异常崩溃，改为告警降级
- **代理回退模式 206 透传**：`BILICAST_DIRECT=0` 时正确透传 `Content-Range`/`Content-Length`，客户端可正常 seek
- **BiliCast 封面图（Apple Podcasts 可见）**：`serve_cover` 修正 B 站协议相对地址 `//` 导致的 502（实测曾因协议相对地址导致 127.0.0.1 死链）；封面裁为正方形 1400×1400 JPEG（Apple 要求）
- **生成链接 500（MySQL 不可达）**：`get_valid_cookie` 不可达时优雅降级为无 cookie（公开链接仍可用），不再整请求 500
- **下载改用原生 API +ffmpeg（不再依赖 yt-dlp）**：`download_audio` 主路径用项目自带 B 站 API 直链 +ffmpeg 转码，m4a 免转码；yt-dlp 仅兜底；最终状态附带「（最后错误:…）」便于定位

---

## v7 — 2026-07

### 新增
- **BiliCast 零存储流式模块**：`stream.py` / `bili_api.py` / `qr_cookie.py`，把 B 站 UP 主 / 收藏夹 / 稍后再看 / 单视频直接生成 RSS 播客源，不下载音频
- **302 直连 B 站 CDN（边下边播）**：`/stream/<bvid>` 默认返回 `302` 重定向到 B 站最新签名的 DASH 音频地址（`Accept-Ranges: bytes` + `Cache-Control: no-store`），客户端直接从 B 站边缘节点拉流、原生支持 HTTP Range，彻底不占服务器带宽；设环境变量 `BILICAST_DIRECT=0` 回退为服务端 Range 感知代理
- **音质按需选流**：`bili_api.py` 的 `_extract_audio_from_dash` 支持 `prefer_id`，按请求的 qn（64→30216 / 128→30232 / 320→30280）精确选流，修复此前恒取最高码率导致 `?quality=64` 名不副实的问题
- **音质可选**：流式子支持 `?quality=64|128|320`（默认 64k 流畅）
- **二维码登录**：B 站官方扫码登录绑定 Cookie，MySQL 存储（`bili_cookies`），默认 7 天有效期，无需手动粘贴
- **MySQL 三级缓存**：元数据（12h）/ 播放地址（10min，含 quality）/ Feed XML（30min），降低对 B 站 API 的调用

---

## v6.1 — 2026-05-25

### 新增

- Docker部署：Docker部署相关文件，包括配置文件、操作手册和常见问题解决办法

## v6 — 2026-05-25

### 新增
- **一键部署 EXE**：`deploy/dist/BiliRSS-Deploy.exe`，无需 Python 环境，双击运行即可管理服务器
- **交互式部署菜单**：11 项功能（首次部署 / 更新代码 / 启停重启 / 状态 / 日志 / 卸载 / 查看密钥 / 修改密钥），操作完成后自动重新展示菜单
- **INI 配置文件**：`config.ini` 替代 Python 配置，exe 同目录放置，首次运行自动创建默认配置
- **部署进度显示**：Git clone、pip install、文件上传、服务操作均有旋转动画 + 计时器（MM:SS）
- **远程密钥管理**：菜单直接查看/修改服务器 `app.py` 中的删除密钥（DELETE_SECRET_KEY），修改完自动重启服务

### 修复
- 修复 `generate_rss()` 中 RSS enclosure URL 指向 `localhost` 而非实际访问 IP 的问题（改用 `Host` 请求头动态拼接）
- 修复 `download_audio` / `download_up_videos` 后台线程并发写 `db.json` 数据丢失（加 `threading.Lock`）
- 修复首次部署时 git clone 失败不清理、目录已存在不删除的问题（`_cleanup_clone` finally 清理）
- 修复 PyInstaller 打包后 `config.ini` 路径错误（`sys.frozen` 检测 exe 运行环境）
- 修复修改密钥时特殊字符（`$#.'"` 等）导致 shell 转义崩溃（改用 base64 + SFTP 临时脚本）

### 改进
- 部署时自动检查并安装缺失的 Python 依赖（逐包 `pip show` + 缺啥装啥）
- Systemd unit 通过 SFTP 写入（避免 heredoc 转义问题）
- 配置文件优先级：环境变量 > config.ini > 自动创建的默认值
- 环境变量支持 `BILI_RSS_BASE_URL` 和 `SERVER_PASS` / `SSH_KEY_PATH` 等配置项

---

## v5 — 2026-05

### 新增
- 批量删除音频 + 全局密钥核验（DELETE_SECRET_KEY）
- 首页统计 5 秒实时刷新（音频总数、磁盘用量、运行时长）
- Tab 状态保持（sessionStorage），刷新页面后回到最后操作标签页
- 模态框独立渲染，避免页面整体重载
- Vue 3 动态运行时长计数器

---

## v4

### 新增
- 合集删除密码保护（SHA256 哈希存储）
- 合集封面图上传（JPG/PNG/GIF/WEBP，保存到 `covers/`）
- 服务器磁盘与运行时长状态页（`/api/server-status`）
- 版权声明页

---

## v3

### 新增
- 功能完善，Bug 修复
- 删除密钥保护机制
- 合集增删改功能完善

---

## v2

### 新增
- Web 管理界面（Vue 3 + Tokyo Night Dark 主题）
- yt-dlp 视频/音频下载引擎
- RSS 2.0 播客源生成（iTunes 兼容）
- 分类管理（按 UP 主 / 主题分组）
- 6 种音频格式支持（MP3 / FLAC / M4A / Opus / WAV / 最佳质量）

---

## v1

- 项目初始化，基础 Flask 架构
