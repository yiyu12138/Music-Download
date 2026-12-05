# Music Monitor

自托管的**音乐歌单监控下载器**：同时支持 **QQ 音乐**与**网易云音乐**，监控歌单里的新歌并自动按账号可用的最高音质下载；支持洛雪（LX Music）自定义下载源、标签/封面/歌词写入、批次汇总通知，使用 Docker 部署。

> v2.2.0。v2.1.5 重构版的功能基线来自 Music-monitor v1.3.10，重写了数据层、任务/监控/通知核心与鉴权，修复了「应用在跑但监控死了」「半成品被当成已下载」「状态文件写坏」「取消退不出」等历史问题。

## 功能

- **双平台账号**：QQ 音乐（QQ/微信扫码、手机号）、网易云（扫码、手机号、Cookie），登录态本地保存。
- **歌单 / 搜索 / 试听 / 下载**：浏览自建与收藏歌单，搜索歌曲，在线试听（服务端代理，支持拖动），单曲或整单下载。
- **MusicRadar 每日推荐**：按平台生成每日推荐歌单，进入歌单可整单播放或一次下载全部歌曲；已入库/已入队的歌曲会标注状态。
- **一键喜欢**：播放器上的爱心按钮可把当前歌曲收藏到对应平台「我喜欢」，并立即加入下载队列；QQ 与网易云均已验证。
- **歌单监控**：开启监控时把歌单现有歌曲记为基线，之后**只自动下载新加进歌单的歌**；需要补老歌时在监控页点「一键下载全部」（或单个歌单的「补齐整个歌单」），本地已有会自动跳过。每个歌单可单独设置下载目录与「按日期建子文件夹」。
- **下载渠道三选一**：`both` 先官方、失败回退下载源；`official` 只用官方；`source` 只用下载源，不占账号额度。
- **最高音质**：QQ 母带 → 全景声 → FLAC → …；网易云超清母带 → Hi-Res → 无损 → …
- **可靠落盘**：统一 `.part` + `fsync` + `os.replace`，启动清理孤儿 `.part`；按目标目录实际文件去重。
- **任务中心**：排队/下载中/完成/失败/等待重试/本地已存在/已取消；取消、重试、批量操作；SSE 实时进度。
- **批次通知**：歌单模式不逐首推送，整批结束只发一条汇总；全成功与有失败的文案、歌名上限、本地数量均按 v1.3.10 约定。
- **通知渠道**：Bark、企业微信机器人、通用 Webhook、Telegram（支持代理与自建 API 地址）。
- **标签与歌词**：标题/歌手/专辑/专辑艺人/曲目号/总曲目/碟号/完整发行日期/厂牌/作曲作词/BPM、封面、普通/逐字/翻译歌词，可分别写入音频标签与 `.lrc`；`python -m app.backfill_tags` 可按平台元数据回填现有文件。
- **封面与每日维护**：QQ/网易云封面通过 `/api/cover` 同源缓存，每日推荐、歌单和歌曲列表都显示真实封面；FLAC 同时写原生封面和 `METADATA_BLOCK_PICTURE`，兼容 Primuse 等只读 Vorbis comment 的播放器；每天自动清理 7 天前的已完成任务记录和封面缓存。
- **元数据检查**：全库审计专辑、专辑艺人、发行日期、曲目号和封面；下载完成后自动标记异常；支持单首刷新、批量刷新异常和手动编辑（含封面 URL），每日审计一次。
- **可观测**：首页显示上次检查/上次成功/连续失败；后台循环受 Supervisor + watchdog 保护；`/healthz` 供容器健康检查。
- **安全**：首次启动设置应用密码；全 API 会话鉴权 + CSRF；路径白名单；前端本地资源、无 CDN。

## 界面

界面采用 **Apple 设计语言**：SF Pro 字体栈（macOS/iOS 上自动使用系统 SF，Windows 回退 Segoe UI Variable）、系统蓝强调色、连续圆角卡片、毛玻璃侧栏与播放条，默认浅色并提供夜间模式。生产前端在 [`app/web/`](app/web/)，样式入口为 [`app/web/static/apple.css`](app/web/static/apple.css)；`design/` 目录保留早期方向探索稿，仅作历史参考。

## 快速开始

### Docker（推荐先试）

```bash
git clone https://github.com/<you>/Music-Download.git
cd Music-Download
# 按需修改 docker-compose.yml 里的音乐目录挂载（默认 /vol1/1000/Music）
docker compose up -d --build
```

打开 `http://NAS地址:6696`，首次访问按提示设置应用密码，然后登录音乐平台账号。

- 数据（配置、数据库、凭证、日志）在 `./data`
- 音乐目录默认挂载为 `/vol1/1000/Music`（与宿主机同路径，迁移配置无需改写）
- 健康检查：`GET /healthz`
- 日志：`data/logs/app.log`，同时可在应用内「日志」页查看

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
- `download.lyrics_dir`：歌词目录；留空时 `.lrc` 与音频同目录，填写后统一放到该目录（例如 `歌曲/` 与 `歌词/` 分开放）。
- `download.cover_sidecar`：为 `true` 时把内嵌封面导出成音频同目录的同名 `.jpg`，Primuse 等只读同名封面的播放器可直接使用。
- 每个监控歌单可覆盖下载目录，并可单独开启「按日期建子文件夹」（`YYMMDD`）。
- `download.channel`：`both` / `official` / `source`。
- 通知里的密钥（Telegram token、Bark key、Webhook URL）读取时脱敏，写回时保留原值。

## 标签回填

已下载的文件可以按平台元数据重新补齐标签（不重新下载音频，保留内嵌歌词；封面会按专辑重新抓取）：

```bash
# 先看效果，不写入
docker compose run --rm music-monitor python -m app.backfill_tags --dry-run

# 正式写入（会先备份原标签到 data/tag_backup_*.json）
docker compose run --rm music-monitor python -m app.backfill_tags
```

## 元数据检查

下载页顶部的「元数据检查」会扫描整个音乐目录，列出专辑、专辑艺人、发行日期、曲目号或封面缺失的歌曲：

- 每首可以「刷新」（按任务记录回平台重新拉取，平台数据不全时保留现有标签，不乱覆盖）；
- 或「编辑」手动填写专辑、专辑艺人、日期、曲目号、总曲目和封面 URL，保存时保留歌词、作曲等其他字段；
- 下载完成和每日维护都会自动审计，异常歌曲在任务列表里带「元数据」标记。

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
