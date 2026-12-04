# Music Monitor

自托管的**音乐歌单监控下载器**：同时支持 **QQ 音乐**与**网易云音乐**，监控歌单里的新歌并自动按账号可用的最高音质下载；支持洛雪（LX Music）自定义下载源、标签/封面/歌词写入、批次汇总通知，以及飞牛 fnOS 原生与 Docker 两种部署方式。

> v2.0.3 重构版。功能基线来自 Music-monitor v1.3.10，重写了数据层、任务/监控/通知核心与鉴权，修复了「应用在跑但监控死了」「半成品被当成已下载」「状态文件写坏」「取消退不出」等历史问题。

## 下载

- **fnOS fpk（x86，未签名）**：[music-monitor-2.0.3-fnos-x86-unsigned.fpk](../../releases/download/v2.0.3/music-monitor-2.0.3-fnos-x86-unsigned.fpk)
  - SHA-256：`c1657c2f7a9026bd59385229d52da46096fcd9117ccff80e46e3e5394be25929`
  - 前置：应用中心安装 Python 3.12；应用中心 → 手动安装 fpk
  - 安装后飞牛桌面会出现「音乐监控」图标；已使用 `micro_app` + `app.sock` 网关，点击在飞牛桌面内嵌窗口打开（不再新开浏览器标签）
  - 当前构建机没有 fnOS 开发者证书，所以是未签名本地调试包；正式分发请配置 `fnpack cert` 后执行 `./fpk/build.sh`
- **Docker / 源码**：见下方「快速开始」；完整更新说明见 [Releases](../../releases/tag/v2.0.3)

## 功能

- **双平台账号**：QQ 音乐（QQ/微信扫码、手机号）、网易云（扫码、手机号、Cookie），登录态本地保存。
- **歌单 / 搜索 / 试听 / 下载**：浏览自建与收藏歌单，搜索歌曲，在线试听（服务端代理，支持拖动），单曲或整单下载。
- **MusicRadar 推荐**：用本地最近下载/已入库歌曲做种子，结合平台相似歌曲与每日推荐，过滤已入库后给出「发现」流，可试听、一键下载。
- **歌单监控**：定时检查监控歌单，新歌自动入队；每个歌单可单独设置下载目录与「按日期建子文件夹」。
- **下载渠道三选一**：`both` 先官方、失败回退下载源；`official` 只用官方；`source` 只用下载源，不占账号额度。
- **最高音质**：QQ 母带 → 全景声 → FLAC → …；网易云超清母带 → Hi-Res → 无损 → …
- **可靠落盘**：统一 `.part` + `fsync` + `os.replace`，启动清理孤儿 `.part`；按目标目录实际文件去重。
- **任务中心**：排队/下载中/完成/失败/等待重试/本地已存在/已取消；取消、重试、批量操作；SSE 实时进度。
- **批次通知**：歌单模式不逐首推送，整批结束只发一条汇总；全成功与有失败的文案、歌名上限、本地数量均按 v1.3.10 约定。
- **通知渠道**：Bark、企业微信机器人、通用 Webhook、Telegram（支持代理与自建 API 地址）。
- **标签与歌词**：标题/歌手/专辑/曲目号/年份、封面、普通/逐字/翻译歌词，可分别写入音频标签与 `.lrc`。
- **可观测**：首页显示上次检查/上次成功/连续失败；后台循环受 Supervisor + watchdog 保护；`/healthz` 供容器健康检查。
- **安全**：首次启动设置应用密码；全 API 会话鉴权 + CSRF；路径白名单；前端本地资源、无 CDN。

## 界面

正式界面采用 **A · 深夜唱片店**（暖黑 + 香槟金），生产前端在 [`app/web/`](app/web/)，由 FastAPI 直接托管；三套方向的完整设计稿与截图见 [`design/`](design/)。

![总览](design/A-深夜唱片店/shots/desktop-dashboard.png)

![监控](design/A-深夜唱片店/shots/desktop-monitor.png)

![手机](design/A-深夜唱片店/shots/mobile-dashboard.png)

## 快速开始

### Docker（推荐先试）

```bash
git clone https://github.com/<you>/Music-Download.git
cd Music-Download
# 按需修改 docker-compose.yml 里的音乐目录挂载（默认 /vol1/1000/music）
docker compose up -d --build
```

打开 `http://NAS地址:6696`，首次访问按提示设置应用密码，然后登录音乐平台账号。

- 数据（配置、数据库、凭证、日志）在 `./data`
- 音乐目录默认挂载为 `/vol1/1000/music`（与宿主机同路径，迁移配置无需改写）
- 健康检查：`GET /healthz`
- 日志：`data/logs/app.log`，同时可在应用内「日志」页查看

### 飞牛 fnOS 原生 fpk

前置：应用中心安装 **Python 3.12**；构建机有 `fnpack`。

```bash
./fpk/build.sh                 # 输出 fpk/.build/*.fpk
SIGN=--nosign ./fpk/build.sh   # 本地调试不签名
```

在飞牛应用中心手动安装 fpk。应用数据在应用私有目录，音乐目录默认 `/vol1/1000/music`，可在应用「配置 → 保存位置」修改。

> 已安装应用升级请走应用中心 GUI；`appcenter-cli install-fpk` 对已安装应用可能报 success 但不升级。

### 本地开发

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
MM_DATA_DIR=./data uvicorn app.main:app --host 127.0.0.1 --port 6696
```

打开 `http://127.0.0.1:6696`。首次启动会在 `data/` 下生成 `config.json`、`music.db`、`auth.json`。

需要一份假数据看界面：

```bash
python scripts/seed_demo.py --data-dir ./demo-data --password <至少8位的演示密码>
MM_DATA_DIR=./demo-data uvicorn app.main:app --host 127.0.0.1 --port 6696
```

## 从 v1.3.10 迁移

```bash
# 先试运行，看统计不写入
python -m app.migrate --legacy-data /vol1/@appdata/music-monitor/data --dry-run

# 正式迁移（不会删除旧数据）
python -m app.migrate --legacy-data /vol1/@appdata/music-monitor/data --data-dir ./data
```

迁移内容：`config.json`、监控歌单与 known_ids、双方任务历史、QQ/网易云凭证、device 指纹、洛雪下载源。旧目录原样保留；迁移幂等，可重复执行。

## 配置要点

- 配置存 `data/config.json`，支持手改；应用内保存会保留未知字段并做类型校验。
- `download.default_dir`：单曲/搜索下载目录。
- `download.downloads_root`：歌单下载根目录；开启 `playlist_subfolder` 时为 `<root>/<歌单名>`。
- 每个监控歌单可覆盖下载目录，并可单独开启「按日期建子文件夹」（`YYMMDD`）。
- `download.channel`：`both` / `official` / `source`。
- 通知里的密钥（Telegram token、Bark key、Webhook URL）读取时脱敏，写回时保留原值。

## 目录

```
app/
  core/          # 配置、SQLite、鉴权、日志、Supervisor、事件总线
  providers/     # QQ / 网易云 / Provider 协议
  services/      # 下载器、监控、通知、本地曲库、LX 下载源、标签
  repositories/  # 任务、歌单、批次、账号、通知记录
  api/           # REST + SSE
  web/           # 前端静态资源
  migrate.py     # v1 → v2 迁移
fpk/             # fnOS 打包工程
tests/           # pytest
docs/            # 架构与交接文档
design/          # UI 设计稿
```

## 测试

```bash
python -m pytest -q
```

覆盖：配置未知键/脱敏、鉴权与 CSRF、任务状态机、监控 known_ids、批次通知文案、原子下载/去重/取消、v1 数据迁移。

## 安全说明

- 单用户密码（scrypt）+ HMAC 签名会话 Cookie；所有 `/api/*` 默认需要登录，写请求校验 CSRF。
- 平台凭证仅保存在 `data/credentials/`，接口不返回完整 token；下载文件只允许访问配置的下载目录。
- 默认监听 `0.0.0.0` 便于局域网访问；如需公网访问，请在反向代理上启用 HTTPS 并保持密码强度。

## 致谢

基于 [huohen92/QQMusic-monitor](https://github.com/huohen92/QQMusic-monitor) 二次开发；网易云加密、洛雪自定义源兼容、fnOS 打包等来自 Music-monitor v1.3.10。

## 声明

仅供个人备份自己有权访问的音乐使用。请遵守各音乐平台的服务条款与版权规定。
