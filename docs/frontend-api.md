# 前端接口契约（v2）

前端由 FastAPI 直接托管：`app/web/index.html` + `app/web/static/*`。所有请求同源，带 Cookie。

## 0. 通用

- 错误响应：`{"error": {"code": "...", "message": "...", "detail": ...}}`；前端展示 `error.message`。
- 除 `GET /api/auth/status`、`POST /api/auth/setup`、`POST /api/auth/login` 外，所有 `/api/*` 需要会话。
- 写请求（POST/PUT/PATCH/DELETE）必须带 `X-CSRF-Token`，值取 `GET /api/auth/status` 返回的 `csrf_token`（与 Cookie `mm_csrf` 一致）。
- 时间戳均为 Unix 秒。

## 1. 启动与鉴权

`GET /api/auth/status` →

```json
{ "needs_setup": false, "authenticated": true, "csrf_token": "..." }
```

- `needs_setup=true`：显示「设置应用密码」页，提交 `POST /api/auth/setup {"password":"..."}`。
- `authenticated=false`：显示登录页，提交 `POST /api/auth/login {"password":"..."}`。
- 成功响应 `{"status":"success","csrf_token":"..."}`，同时设置 HttpOnly 会话 Cookie。
- 登出：`POST /api/auth/logout`。
- 改密：`POST /api/auth/password {"old_password","new_password"}`。

## 2. 总览

`GET /api/dashboard` →

```json
{
  "accounts": {
    "qq": {"platform":"qq","logged_in":true,"nickname":"","avatar_url":"","cooldown_until":0},
    "netease": {"platform":"netease","logged_in":false,"nickname":"","avatar_url":"","cooldown_until":0}
  },
  "monitor": {"health": {"qq": {"last_check_at":0,"last_success_at":0,"consecutive_failures":0,"last_error":""}}, "playlists": [...], "count": 5},
  "tasks": {"counts": {"completed":12,"failed":1}, "active": {"queued":2,"downloading":1}, "recent": [TASK], "completed_total": 13},
  "batches": [{"id":"...","title":"我喜欢","platform":"qq","total":12,"status":"reported","created_at":0,"finished_at":0,"stats":{}}],
  "library_count": 842,
  "supervisor": {"monitor": {"running":true,"last_success":0,"consecutive_failures":0,"stale_seconds":30}},
  "server_time": 0,
  "version": "2.0.0"
}
```

监控歌单条目字段：`id, platform, platform_playlist_id, title, cover_url, monitored, download_dir, date_folder, last_check_at, last_success_at, last_error, resolved_dir, track_count, platform_name`。

## 3. 平台账号

- `GET /api/accounts` → `{accounts: {qq: {...}, netease: {...}}}`
- `POST /api/accounts/{platform}/logout`
- `GET /api/accounts/qq/login/qr?type=QQ|WX` → `{kind:"image", image:"data:image/png;base64,..."}`
- `GET /api/accounts/netease/login/qr` → `{kind:"url", url:"https://music.163.com/login?codekey=...", key:"...", image:"data:image/svg+xml;base64,..."}`
- `GET /api/accounts/{platform}/login/qr/status` → QQ: `{status:"scan|conf|success|expired|error", message, is_success, account?}`；网易云：`{code: 800|801|802|803, message, account?}`
- `POST /api/accounts/{platform}/login/sms {"phone","country_code"}` → `{status:"success|risk|failed", message, verify_url?}`
- `POST /api/accounts/{platform}/login/phone {"phone","code","country_code"}` → `{status:"success|risk|failed", message, account?}`
- `POST /api/accounts/netease/login/cookie {"cookie":"MUSIC_U=...; __csrf=..."}` → `{status:"success",account}`

QQ 手机号登录可能先返回 `captcha_required` 和 `captcha_url`，前端用 iframe/新窗口展示。

## 4. 歌单与搜索

- `GET /api/playlists?platform=qq|netease` → `{platform, playlists:[{id,title,cover,track_count,kind,monitored}]}`
- `GET /api/playlists/{platform}/{playlist_id}` → `{platform,id,title,cover,dir,monitored,date_folder,tracks:[TRACK]}`
- `POST /api/playlists/{platform}/{playlist_id}/download` → `{status,message,added,skipped,dir,batch_id}`
- `GET /api/search?platform=&q=&page=1&num=20` → `{platform,query,page,dir,tracks:[TRACK]}`

TRACK：

```json
{
  "id":"002xxxx","name":"晴天","artists":["周杰伦"],"artist_text":"周杰伦",
  "album":"叶惠美","cover":"https://...","duration":269,"year":"2003","track_no":3,
  "playable":true,"display_name":"晴天 - 周杰伦",
  "status":"queued|downloading|completed|local_exists|failed|waiting_for_retry|cancelled|null",
  "progress":0,"quality":"SQ无损音质","local_info":{"filename":"...","path":"...","size":0,"quality":"..."},"task_id":12
}
```

## 5. 单曲下载 / 任务

- `POST /api/tracks/{platform}/{track_id}/like` body `{track?: TRACK}` → `{status:"success",liked:true,download_status:"queued|local_exists|exists|skipped",task_id?,message}`；写入对应平台「我喜欢」，已监控时自动加入下载队列。
- `POST /api/tracks/{platform}/{track_id}/download`
  body `{force:false, playlist_id:"", playlist_name:"", track:{...可选，列表里的 TRACK}}`
  → `{status:"queued|skipped|local_exists", message, task_id?}`
- `GET /api/tasks?status=&platform=&since=&limit=500` → `{tasks:[TASK], counts, active:{queued,downloading}, server_time}`
- `POST /api/tasks/{id}/cancel` / `POST /api/tasks/{id}/retry`
- `DELETE /api/tasks/{id}` body `{delete_file:false}`
- `POST /api/tasks/retry-failed`
- `POST /api/tasks/clear?kind=finished|all`
- `GET /api/files/{task_id}` 下载已完成文件。

TASK：

```json
{
  "id":12,"platform":"qq","track_id":"...","batch_id":"...","song_name":"晴天 - 周杰伦",
  "artist":"周杰伦","album":"叶惠美","cover_url":"","duration":269,
  "status":"downloading","quality":"FLAC","progress":42,"error":null,
  "download_dir":"/vol1/1000/music","date_folder":0,"playlist_mode":1,"force":0,
  "file_path":null,"file_size":null,"retry_at":null,"created_at":0,"updated_at":0,
  "file_url":""
}
```

## 5.5 推荐（MusicRadar）

- `GET /api/recommendations?platform=&limit=30&refresh=false` →

```json
{
  "items": [
    {
      "platform": "qq",
      "platform_name": "QQ 音乐",
      "reason": "因为你听了「晴天 - 周杰伦」",
      "score": 8.0,
      "track": TRACK
    }
  ],
  "generated_at": 0,
  "seed_count": 6,
  "platforms": ["qq", "netease"]
}
```

- 推荐来源：本地最近完成/已存在的歌曲作为种子 → 平台相似歌曲；叠加平台每日推荐/猜你喜欢/雷达。
- 已入库、已在任务列表中的歌曲会在服务端过滤；前端只需展示。
- 试听：`GET /api/player/{platform}/{track_id}`；下载：复用 `POST /api/tracks/{platform}/{track_id}/download`，body 传列表里的 `track` 对象。
- 无登录账号或暂时取不到推荐时返回空 `items`，前端展示空状态与「去登录」。

## 6. 监控

- `GET /api/monitor?platform=` → `{playlists:[...], health:{...}}`
- `POST /api/monitor/{platform}/{playlist_id}/toggle` → `{monitored:bool, message}`
- `PATCH /api/monitor/{playlist_row_id}` body `{download_dir:"", date_folder:false}`
- `POST /api/monitor/check-now` → `{status:"success"}`（后台异步，结果走 SSE/刷新）

## 7. 配置与下载源

- `GET /api/settings` → `{config: {...}, version, paths:{data_dir,downloads_root,default_song_dir}, features:{lxsource:true}}`
- `PUT /api/settings` body 为配置局部对象（如 `{"download":{"channel":"both"}}`），返回 `{status,message,config}`；密钥字段传回脱敏占位符会保留原值。
- `POST /api/settings/reset`
- `POST /api/settings/notification/test`
- `GET /api/sources` → `{available, sources:[{id,name,description,version,author,homepage,url,enabled,loaded,error,platforms,logs}]}`
- `POST /api/sources` `{url}` 或 `{script}`
- `POST /api/sources/upload` multipart `file`
- `DELETE /api/sources/{id}`
- `POST /api/sources/{id}/toggle {enabled}`
- `POST /api/sources/{id}/reload`
- `POST /api/sources/{id}/move {delta:-1|1}`
- `POST /api/sources/{id}/test {platform,songmid,name,singer}`

配置结构（节选）：

```json
{
  "app": {"host":"0.0.0.0","port":6696},
  "download": {
    "max_concurrent":3,"retry_interval_seconds":86400,"channel":"both",
    "default_dir":"/vol1/1000/music","downloads_root":"/vol1/1000/music",
    "playlist_subfolder":true,"playlist_date_folder":false,
    "write_tags":true,"write_cover":true,"write_lyrics":true,
    "lyric_include_normal":true,"lyric_include_qrc":false,"lyric_include_trans":true,
    "lyric_write_tag":true,"lyric_write_lrc":true,"prefer_mp3":false
  },
  "monitor": {"check_interval_seconds":60,"settle_timeout_seconds":1800,"report_max_songs":50},
  "notification": {"webhook":{"enabled":false,"url":""},"bark":{...},"wecom":{...},"telegram":{...}},
  "security": {"session_days":30}
}
```

## 8. 日志

- `GET /api/logs?after=seq&limit=500&level=WARNING,ERROR` → `{logs:[{seq,ts,level,source,message}], last_seq, first_seq, kept, max_records}`
- `DELETE /api/logs`

## 9. SSE

`GET /api/events`（EventSource，自动带 Cookie）：

```
event: task.updated    data: {"id":12,"status":"downloading","progress":42,"quality":"FLAC","updated_at":0}
event: batch.updated   data: {"id":"...","status":"reported","title":"我喜欢","stats":{},"finished_at":0}
event: monitor.health  data: {"platform":"qq","last_check_at":0,"last_success_at":0,"consecutive_failures":0,"last_error":""}
event: account.updated data: {"platform":"qq","logged_in":true,"cooldown_until":0}
```

断线重连后先 `GET /api/tasks?since=上次 updated_at` 补齐。

## 10. 播放

- `GET /api/player/{platform}/{track_id}` → `{url:"/api/player/.../stream", quality, extension, source_url}`
- `<audio>` 直接使用返回的 `url`；支持 Range/拖动。

## 11. 健康检查

- `GET /healthz`（无需鉴权）：`{status:"ok",version}`，供 Docker/fnOS 使用。
- `GET /api/healthz`（需登录）：包含 DB、循环心跳、监控健康。

## 12. 前端路由建议

使用 hash 路由（无服务端依赖）：`#/overview`、`#/monitor`、`#/downloads`、`#/search`、`#/settings`、`#/logs`。未登录时显示登录/首次设置页。
