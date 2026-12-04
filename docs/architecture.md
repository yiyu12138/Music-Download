# Music Monitor v2 · 后端架构设计

> 目标：在保留 v1.3.10 全部能力的前提下，修掉交接文档第 6 节的全部 P0/P1，做成可维护、可测试、可部署（Docker + fnOS fpk）的单体应用。
> 版本基线：v2.0.0；Python 3.12；FastAPI；SQLite(WAL)；无前端构建步骤。

## 1. 设计原则

1. **一个平台无关的核心**：QQ / 网易云只是 `Provider` 的两个实现；下载、监控、通知、任务、去重只有一套。
2. **状态必须持久且可观测**：任务、歌单、批次、监控心跳进 SQLite；「上次检查/上次成功/连续失败」首页可见。
3. **后台循环全部受监督**：任何单轮异常都不能杀死循环；任务死亡必须被 watchdog 发现并告警。
4. **所有落盘原子化**：`.part` → `fsync` → `os.replace`；数据库 WAL；配置写入 tmp+replace。
5. **默认安全**：全 API 鉴权、路径白名单、前端默认转义、密码哈希、签名会话、CSRF/同源校验。
6. **配置可手改、不可静默丢字段**：Pydantic 模型 `extra="allow"`，保存前后 diff 校验并保留未知键。
7. **前端资源全本地**：无 CDN；图标内联 SVG；离线可用。

## 2. 目录结构

```
app/
  main.py                  # create_app() + lifespan，注册路由/静态资源
  core/
    config.py              # Pydantic 配置模型、加载/保存/迁移、密钥脱敏
    db.py                  # SQLite 连接、WAL、事务、schema 迁移
    security.py            # 密码哈希(scrypt)、签名会话、CSRF/同源校验
    supervisor.py          # 受监督后台循环 + watchdog + 心跳
    events.py              # 进程内事件总线（SSE）
    logging_setup.py       # 环形日志缓冲 + 文件轮转 + stdout tee
    paths.py               # 目录/文件名清洗、路径白名单、原子写
  providers/
    base.py                # Provider 协议 + Track/Playlist/StreamInfo/Lyrics 数据类
    qq.py                  # QQ 音乐（qqmusic-api-python）
    netease.py             # 网易云（weapi/eapi 自实现）
    registry.py            # platform -> provider 实例
  services/
    library.py             # 本地曲库索引、去重、音质识别（线程池 + mtime/size 缓存）
    downloader.py          # 统一队列、并发池、.part 原子落盘、取消/重试、标签歌词
    monitor.py             # 歌单轮询、known_ids 同步、batch 汇总、健康心跳
    notifier.py            # Bark/企微/Webhook/Telegram 适配器 + 批次聚合 + 重试
    lxsource.py            # 洛雪 LX 自定义源（QuickJS 专用线程）
    player.py              # 音频流代理（Range）
    recommend.py           # MusicRadar：本地种子 + 平台相似/每日推荐
  repositories/
    tasks.py               # 任务表读写/状态机/增量查询
    playlists.py           # 监控歌单/曲目集合
    batches.py             # 批次与统计
    state.py               # app_state 键值（心跳/冷却/迁移标记）
    notifications.py       # 通知记录
  api/
    deps.py                # 鉴权依赖、provider 解析、错误模型
    auth.py                # 首次设置密码/登录/登出/状态
    dashboard.py           # 总览聚合
    accounts.py            # 平台账号、登录（扫码/手机号/Cookie）
    playlists.py           # 歌单浏览、整单下载
    search.py              # 搜索
    downloads.py           # 任务中心/批量/重试/取消/清理
    monitor.py             # 监控 CRUD/立即检查
    settings.py            # 配置读写/重置/通知测试/下载源
    events.py              # SSE
    logs.py                # 日志查询/清空
    player.py              # 播放地址与流代理
  web/                     # 选定方向的静态前端（index.html + css/js/svg）
  migrate.py               # 旧 data/*.json → SQLite（dry-run/幂等）
tests/
fpk/                       # fnOS 打包工程（manifest/build.sh/cmd/main）
docker/                    # Dockerfile/docker-compose
docs/
```

## 3. 数据模型（SQLite，WAL）

```sql
-- 配置主体仍在 config.json（便于手改），DB 只存运行态与业务数据
CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at INTEGER NOT NULL);

CREATE TABLE app_state (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,              -- JSON
  updated_at INTEGER NOT NULL
);

CREATE TABLE accounts (            -- 仅存非敏感状态；凭证在 data/credentials/*.json (0600)
  platform TEXT PRIMARY KEY,       -- qq | netease
  display_name TEXT,
  avatar_url TEXT,
  logged_in INTEGER NOT NULL DEFAULT 0,
  checked_at INTEGER,
  cooldown_until INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE playlists (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform TEXT NOT NULL,
  platform_playlist_id TEXT NOT NULL,
  title TEXT NOT NULL,
  cover_url TEXT,
  monitored INTEGER NOT NULL DEFAULT 0,
  download_dir TEXT NOT NULL DEFAULT '',   -- 空 = 默认 <root>/<title>
  date_folder INTEGER NOT NULL DEFAULT 0,
  last_check_at INTEGER,
  last_success_at INTEGER,
  last_error TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE(platform, platform_playlist_id)
);

CREATE TABLE playlist_tracks (      -- known_ids 集合（替代 JSON 大数组）
  playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
  track_id TEXT NOT NULL,
  first_seen_at INTEGER NOT NULL,
  last_seen_at INTEGER NOT NULL,
  PRIMARY KEY (playlist_id, track_id)
);

CREATE TABLE batches (
  id TEXT PRIMARY KEY,              -- uuid
  playlist_id INTEGER REFERENCES playlists(id) ON DELETE SET NULL,
  platform TEXT NOT NULL,
  title TEXT NOT NULL,
  source TEXT NOT NULL,             -- monitor | manual | playlist | search
  total INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'running', -- running | reported | abandoned
  stats_json TEXT,
  created_at INTEGER NOT NULL,
  finished_at INTEGER
);

CREATE TABLE download_tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform TEXT NOT NULL,
  track_id TEXT NOT NULL,
  batch_id TEXT REFERENCES batches(id) ON DELETE SET NULL,
  song_name TEXT NOT NULL,
  artist TEXT,
  album TEXT,
  cover_url TEXT,
  duration INTEGER,
  status TEXT NOT NULL,             -- queued|downloading|completed|local_exists|failed|waiting_for_retry|cancelled
  quality TEXT,
  progress INTEGER NOT NULL DEFAULT 0,
  error TEXT,
  download_dir TEXT NOT NULL DEFAULT '',
  date_folder INTEGER NOT NULL DEFAULT 0,
  playlist_mode INTEGER NOT NULL DEFAULT 0,
  force INTEGER NOT NULL DEFAULT 0,
  file_path TEXT,
  file_size INTEGER,
  retry_at INTEGER,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE(platform, track_id)
);
CREATE INDEX idx_tasks_status_updated ON download_tasks(status, updated_at);
CREATE INDEX idx_tasks_batch ON download_tasks(batch_id);

CREATE TABLE notification_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id TEXT,
  channel TEXT NOT NULL,
  ok INTEGER NOT NULL,
  error TEXT,
  created_at INTEGER NOT NULL
);
```

**状态机**（服务端唯一入口）：

```
queued → downloading → completed
         ├→ local_exists（下载前扫描命中）
         ├→ failed（可 retry）
         ├→ cancelled（用户取消）
         └→ waiting_for_retry（限额冷却，retry_at 到期回 queued）
completed/local_exists 文件消失 → failed（“本地文件已被删除”）
启动恢复：downloading/queued → failed（“程序重启导致中断”），可一键重试
```

## 4. 配置模型（config.json）

- `AppConfig`（Pydantic v2，`model_config = ConfigDict(extra="allow")`）：
  - `app`: host/port；`security`: 密码哈希/session secret（不入库明文；首次设置生成）
  - `download`: channel, max_concurrent, retry_interval_seconds, default_dir, downloads_root,
    playlist_subfolder, date_folder 默认, prefer_mp3, quality_order, 标签/歌词开关
  - `monitor`: check_interval_seconds, settle_timeout_seconds, report_max_songs
  - `notification`: webhook/bark/wecom/telegram（token 等敏感字段返回时脱敏）
- 保存流程：`model_validate(merge) → 与旧值 diff → tmp+fsync+replace → 原子热更新运行时`。
- 未登记字段保留并 warning；类型错误返回 422 而不是静默强转。
- 环境变量仅作启动覆盖：`MM_DATA_DIR`、`MM_DOWNLOAD_ROOT`、`MM_HOST`、`MM_PORT`、`MM_LOG_LEVEL`。
- 旧配置迁移：`/app/downloads` 前缀检测 → 迁移向导要求显式选择宿主机音乐目录；不再静默 remap。

## 5. 鉴权与会话

- 首次启动：无密码 → 前端进入「设置应用密码」；`POST /api/auth/setup` 仅允许在无密码时调用。
- 密码：`scrypt(password, salt)`，参数存储；恒定时间比较。
- 会话：HMAC-SHA256 签名 cookie：`base64(payload).signature`，payload 含 `uid/sid/iat/exp`；HttpOnly、SameSite=Lax、Secure（HTTPS 时）；默认 30 天，登出即失效（sid 存 app_state）。
- 状态变更请求：校验 `Origin/Referer` 同源 + `X-CSRF-Token`（页面注入）；GET 不产生副作用。
- 全 `/api/*` 默认要求会话，白名单：`/api/healthz`、`/api/auth/status|setup|login`。
- 绑非局域网地址时（检测 host 非 127/10/172.16-31/192.168）启动日志强警告；仍强制密码。
- 凭证文件 `data/credentials/*.json` 权限 0600；接口永不返回完整 cookie/token。

## 6. 后台循环监督（修 P0-1）

`Supervisor` 负责注册命名循环：

```python
supervisor.loop("monitor.qq", monitor_loop, interval=60)
supervisor.loop("monitor.netease", ...)
supervisor.loop("retry", retry_loop, interval=60)
supervisor.loop("watchdog", watchdog_loop, interval=30)
```

每个循环：

- 单轮 `try/except`，异常写日志 + `last_error` + `consecutive_failures += 1`；成功则清零并写 `last_success_at`。
- 心跳表 `app_state["supervisor.<name>"] = {running, last_run, last_success, failures, restarts}`。
- watchdog 检测：任务不存在（意外退出）→ 自动重启 + 计数；连续失败 ≥ 3 → 发通知（每 6 小时最多一次）。
- 首次启动静态自检：通知模板渲染、DB 可写、下载目录可写、Provider 依赖可导入；失败只告警不阻止启动。
- `/api/healthz` 返回进程、DB、上次检查、各循环心跳；总览页顶部直接展示。

## 7. Provider 抽象（修 P1-8）

```python
class Provider(Protocol):
    platform: str
    async def restore_session() -> Account | None
    async def logout() -> None
    async def login_qr() -> QRSession
    async def login_qr_poll(session) -> LoginEvent
    async def send_sms(phone, ctcc) -> ...
    async def login_phone(...) -> ...
    async def login_cookie(raw) -> Account
    async def account() -> Account | None
    async def list_playlists() -> list[Playlist]
    async def get_playlist(pid) -> PlaylistDetail   # 含 tracks
    async def search(q, page, num) -> list[Track]
    async def get_track(tid) -> Track
    async def get_download_url(tid, quality_order) -> StreamInfo | None
    async def get_stream_url(tid) -> StreamInfo | None
    async def get_lyrics(tid) -> Lyrics
```

- `Track` 统一字段：`id/name/artists/album/album_id/cover/duration/year/track_no/playable/raw`。
- QQ 的 `mid`、网易云的 `id` 都映射为字符串 `track_id`；数据库以 `(platform, track_id)` 唯一。
- 登录会话状态保存在 provider 实例（二维码 session），不落库。
- Provider 层只负责「拿到链接」，下载渠道选择（official/source/both）、回退、冷却由 `downloader` 统一处理。

## 8. 下载服务（修 P0-2/P0-4/P1-5/P1-6）

- 单一 `asyncio.Queue` + `WorkerPool`（可 resize 1–20）；任务行是 DB 中的 `queued`，启动时重建队列。
- 执行步骤：
  1. 解析目标目录（单曲目录 / 歌单目录 + 可选日期子目录）；
  2. `library.find` 去重（除非 force）；
  3. 取链接：official →（失败/试听/未登录）→ source；记录回退原因；
  4. 下载到 `<final>.part`，每 chunk 检查取消标记；结束后 `flush + fsync + os.replace`；
  5. 失败清理 `.part`；启动清理 >24h 孤儿 `.part`；
  6. 写标签/封面/歌词（`asyncio.to_thread`）；
  7. 更新任务 + 发事件；单曲非歌单模式发单曲通知，歌单模式等批次汇总。
- 取消：业务取消标志 + `UserCancelled` 异常；`asyncio.CancelledError` 清理后**必须重抛**；`stop()` 10s 超时后记录并强杀。
- 批量入队：单事务批量 INSERT/UPDATE + 一次 commit（修 P1-5）；队列事件驱动。
- HTTP：全局 `httpx.AsyncClient` 连接池（按代理分组），统一超时/重试/HTTP2（修 P1-6）。
- 限额：`accounts.cooldown_until`；到期由 retry 循环重新入队；冷却状态进 API/事件，前端倒计时。

## 9. 监控服务（修 P1-1/P1-2）

- 每平台一个循环，遍历 `playlists.monitored=1`；按 `check_interval_seconds` 分散检查，全局锁防重叠。
- 每轮：
  1. 拉取远端曲目；
  2. `current_ids` 与 `playlist_tracks` 对比：新增 → 建 batch + 事务入队；消失 → 删除 known（避免「删了又加」重复下载）；
  3. 更新 `last_check_at` / `last_success_at` / `last_error`；
  4. `known` 集合更新在下载入队成功后提交（失败下轮还能重试发现）。
- **batch 模型**：batch_id 贯穿任务与通知；汇总只统计 `batch_id` 内任务，彻底修 P1-1（不再取歌单前 50 首）。
- 批次结算：所有任务 terminal 或超过 `settle_timeout`（默认 30 分钟）→ 生成一条汇总 → 标记 reported → 通知；失败不无限重试。
- 通知文案对齐 v1.3.10：全成功 `我喜欢：12 首全部完成`；有失败 `完成 11 · 失败 1（本次新增 12 首）` + 最多 8 条失败歌名；≤3 首列歌名；单曲两行；末尾 `本地：N 首`。

## 9.5 MusicRadar 推荐

- 种子：任务表中最近 `completed/local_exists` 的歌曲（每平台最多 6 首）。
- 召回：种子 → 平台相似歌曲（QQ `song.get_similar_song`、网易云 `/v1/discovery/simiSong`）；叠加平台推荐（QQ 猜你喜欢/雷达/新歌、网易云每日推荐）。
- 过滤：任务表已有、下载目录已存在（文件名归一化）的歌曲直接剔除；跨平台同名去重，保留得分更高者。
- 排序：相似命中次数/排名加权 > 每日推荐排名；输出理由（“因为你听了「X」”）。
- 缓存：进程内 5 分钟；`refresh=true` 绕过。
- 推荐只做展示与试听，不自动下载；下载复用单曲下载接口。

## 10. 本地曲库与去重（修 P1-3/P1-4）

- `library` 维护按目录的索引：`(path, mtime, size)` 缓存；扫描在线程池执行，不阻塞事件循环。
- 去重优先级：归一化完整文件名 → 歌名部分匹配（与旧行为兼容）；`local_exists` 要求文件可读、size>0。
- 任务状态接口：`GET /api/tasks?since=<updated_at>&status=` 增量返回；SSE 推送 `task.updated`；不再每 2s 全表 `os.path.exists`。
- 文件存在性校验异步化并缓存 60s；`completed` 任务仅在被请求详情或后台低频校验时检查。

## 11. 通知（修 P1-2）

- 适配器：`Webhook/Bark/Wecom/Telegram`，统一 `send(title, text) -> DeliveryResult`。
- 事件：`batch.finished`、`download.failed`（仅单曲）、`login.expired`、`monitor.failing`、`test`。
- 聚合在服务端完成：批次一条；失败重试 3 次后落 `notification_log`；静默时段（可选）内只记录不推送。
- 模板集中 `notifier/templates.py`，启动静态渲染自检；所有渠道限制长度自动分段（移植旧实现）。

## 12. API 一览（前端契约）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/healthz` | 进程/DB/循环心跳 |
| GET | `/api/auth/status` | 是否已设置密码、是否已登录 |
| POST | `/api/auth/setup` | 首次设置密码 |
| POST | `/api/auth/login` | 登录，返回签名 cookie |
| POST | `/api/auth/logout` | 登出 |
| GET | `/api/dashboard` | 总览聚合（健康、账号、监控、任务、统计） |
| GET | `/api/accounts` | 双平台账号状态 |
| POST | `/api/accounts/{platform}/logout` | 退出平台账号 |
| GET | `/api/accounts/{platform}/login/qr` | 获取二维码（QQ: type=QQ/WX；NCM: key+url） |
| GET | `/api/accounts/{platform}/login/qr/status` | 轮询扫码状态 |
| POST | `/api/accounts/{platform}/login/sms` | 发送短信验证码 |
| POST | `/api/accounts/{platform}/login/phone` | 手机号登录 |
| POST | `/api/accounts/{platform}/login/cookie` | Cookie 登录（网易云） |
| GET | `/api/playlists?platform=` | 用户歌单 |
| GET | `/api/playlists/{platform}/{pid}` | 歌单详情 + 本地状态 |
| POST | `/api/playlists/{platform}/{pid}/download` | 整单入队 |
| GET | `/api/search?platform=&q=&page=` | 搜索 |
| POST | `/api/tracks/{platform}/{tid}/download` | 单曲入队（body: force/playlist_id） |
| GET | `/api/tasks?status=&platform=&since=&limit=` | 任务列表（增量） |
| POST | `/api/tasks/{id}/cancel` | 取消 |
| POST | `/api/tasks/{id}/retry` | 重试 |
| DELETE | `/api/tasks/{id}` | 移除记录（可选删文件） |
| POST | `/api/tasks/retry-failed` | 重试全部失败 |
| POST | `/api/tasks/clear` | 清理已结束 |
| GET | `/api/monitor` | 监控歌单列表 |
| POST | `/api/monitor/{platform}/{pid}/toggle` | 开/关监控 |
| PATCH | `/api/monitor/{id}` | 目录/日期设置 |
| POST | `/api/monitor/check-now` | 立即检查 |
| GET | `/api/settings` | 配置（密钥脱敏） |
| PUT | `/api/settings` | 保存配置（校验+热更新） |
| POST | `/api/settings/reset` | 恢复默认（保留凭证） |
| POST | `/api/settings/notification/test` | 测试通知 |
| GET/POST | `/api/sources` | 下载源列表/添加 |
| POST | `/api/sources/{id}/toggle\|reload\|move\|test` | 源操作 |
| DELETE | `/api/sources/{id}` | 删除源 |
| GET | `/api/logs?after=&level=&limit=` | 日志增量 |
| DELETE | `/api/logs` | 清空 |
| GET | `/api/recommendations` | MusicRadar 推荐流（platform/limit/refresh） |
| GET | `/api/events` | SSE（task/batch/monitor/log） |
| GET | `/api/player/{platform}/{tid}` | 播放地址（本站代理） |
| GET | `/api/player/{platform}/{tid}/stream` | 音频流（Range） |

错误模型：`{"error": {"code": "...", "message": "...", "detail": {...}}}`；401 未登录、403 CSRF、422 校验、429 冷却。

## 13. SSE 事件

```
event: task.updated   data: {id, platform, status, progress, quality, error, batch_id, updated_at}
event: batch.updated  data: {id, status, stats, finished_at}
event: monitor.health data: {platform, last_check_at, last_success_at, consecutive_failures, last_error}
event: account.updated data: {platform, logged_in, cooldown_until}
event: log           data: {seq, ts, level, message}
```

- 事件总线为进程内 `asyncio.Queue` 广播；每客户端独立队列，慢客户端丢弃最旧。
- 前端断线重连后先 `GET /api/tasks?since=` 补齐，再订阅 SSE。

## 14. 日志

- 保留环形 5000 条 + 滚动文件（`data/logs/app.log`，10MB×5）。
- 结构：`seq/ts/level/logger/message`；`/api/logs?after=seq` 增量。
- 所有异常 `logger.exception`；通知/下载/监控关键路径带 `batch_id`/`task_id` 上下文。

## 15. 迁移（v1.3.10 → v2）

`python -m app.migrate --legacy-data <dir> [--dry-run] [--backup]`

1. 备份 legacy 目录为 `migration-backup-<ts>/`；
2. `config.json` → 新 schema；未知键保留；检测 `/app/downloads` 并提示设置宿主机路径；
3. `monitored_playlists.json` → playlists + playlist_tracks（known mids/ids）；
4. `ncm_monitored.json` → playlists + tracks；
5. `download_tasks.json` / `ncm_tasks.json` → download_tasks（状态映射：`local_exists` 保留；`completed` 保留 file_path；中断状态置 failed；附 batch_id=null）；
6. `qq_cookie.json` / `ncm_cookie.json` / `device.json` → `data/credentials/`（0600）；
7. `sources/` 原样复制；
8. 幂等：重复执行为 upsert；输出统计报告。
9. 不自动删除任何 legacy 文件；迁移完成后写 `app_state["migrated_from_v1"]`。

## 16. 部署

- **Docker**：多阶段构建；非 root `app` 用户；`HEALTHCHECK` 打 `/api/healthz`；日志轮转（json-file max-size）；`docker-compose.yml` 挂载 `./data` 与音乐目录；端口 6696。
- **fnOS fpk**：`fpk/manifest`、`fpk/cmd/main`（生命周期走 appcenter-cli）、`fpk/build.sh`（fnpack + 飞牛 python312）；启动注入 `MM_DATA_DIR/MM_DOWNLOAD_ROOT`；安装向导创建/纠正目录权限 755。
- 依赖：`pyproject.toml` + `uv.lock`；`ruff` + `pytest`；启动自检缺依赖直接给出中文提示。

## 17. 测试计划（对应交接验收）

- `test_atomic.py`：.part 中断不留成品、重启清理孤儿、force 覆盖。
- `test_cancel.py`：下载中取消、SIGTERM 优雅退出 10s 内完成。
- `test_config.py`：未知键保留、类型校验、密钥脱敏、热更新。
- `test_batch.py`：batch 统计只算本批；通知文案 0/1/N 失败。
- `test_monitor.py`：单轮异常不杀循环；last_check/last_success 持久化；连续失败告警。
- `test_dedupe.py`：文件名归一化、日期子目录、历史文件被删后重下。
- `test_paths.py`：非法字符、`..` 穿越拒绝、路径白名单。
- `test_auth.py`：首次设置、登录、cookie 签名、CSRF、未登录 401。
- `test_migrate.py`：v1 JSON → DB 幂等。
- 集成：`docker compose up` + `/api/healthz` + 假 Provider 端到端下载（本地 HTTP 源）。

## 18. 与交接文档 P0/P1 的对应

| 问题 | 设计落点 |
|---|---|
| P0-1 监控死了 | Supervisor + 心跳 + watchdog + 首页「上次检查」+ 连续失败通知 |
| P0-2 半成品当已存在 | 统一 `.part`+fsync+replace；孤儿清理；local_exists 校验 |
| P0-3 状态文件写坏 | SQLite WAL + 事务；配置 tmp+replace |
| P0-4 取消退不出 | 业务取消异常 + CancelledError 重抛 + stop 超时 |
| P0-5 配置丢字段 | Pydantic extra=allow + diff 校验 + 未知键保留 |
| P1-1 汇报口径 | batch_id + 只统计本批 |
| P1-2 通知轰炸 | 服务端批次聚合 + 模板自检 |
| P1-3 死代码/IO 阻塞 | 删除 SongIndexManager；扫描线程池 + mtime/size 缓存 |
| P1-4 状态接口压力 | 增量 + SSE + 文件校验缓存 |
| P1-5 批量全量落盘 | 批量事务 + 事件驱动 |
| P1-6 每首新建 client | 全局连接池 |
| P1-7 鉴权/XSS | 全 API 会话 + CSRF + 路径白名单 + 前端转义 |
| P1-8 双平台重复 | Provider 抽象 + 单一下载/监控/通知 |
| MusicRadar | 本地种子 + 平台相似/每日推荐；已入库过滤；不自动下载 |
