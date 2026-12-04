# Music Monitor · 生产前端（方向 A 深夜唱片店）

FastAPI 直接托管的单页应用，原生 ES module，无构建步骤、无 CDN、无内联脚本。
样式基于 `design/A-深夜唱片店` 的令牌与组件，生产层补充了登录、弹层、表单、SSE、播放器与响应式。

## 运行

```bash
python scripts/seed_demo.py --data-dir ./demo-data --password <password>
MM_DATA_DIR=./demo-data uvicorn app.main:app --host 127.0.0.1 --port 6696
```

打开 http://127.0.0.1:6696/。首次启动无密码时进入设置密码页；已设置后进入登录页。

## 文件

```
app/web/index.html            应用壳 + 内联图标雪碧图（CSP 无内联 script）
app/web/static/app.css        A 令牌 / 组件 / 生产态 / 响应式
app/web/static/app.js         启动、鉴权、hash 路由、主题、全局快捷键
app/web/static/core.js        store、fetch 封装、CSRF、格式化、弹层、toast
app/web/static/data.js        数据刷新、SSE 流与断线补齐
app/web/static/ui.js          通用 HTML 片段（任务行、歌单行、健康条等）
app/web/static/player.js      全局 audio、桌面播放条、手机迷你条、全屏播放器
app/web/static/platform-login.js  平台扫码 / 手机号 / Cookie 登录弹层
app/web/static/pages/*.js     overview / discover / monitor / downloads / search / settings / logs
app/web/shots/*.png           实测截图
```

## 已实现

- **鉴权**：`GET /api/auth/status` 决定首次设置或登录；保存 `csrf_token`；所有写请求带 `X-CSRF-Token`；401 回到登录；应用密码修改；退出。
- **路由**：`#/overview`、`#/discover`、`#/monitor`、`#/downloads`、`#/search`、`#/settings`、`#/logs`，刷新保持当前页；支持 `?section=` 深链到配置分区、`?q=&platform=` 搜索。
- **总览**：dashboard 聚合；健康条（上次检查 / 上次成功 / 连续失败 / supervisor 心跳）、双平台账号实时登录态、监控歌单、最近任务、批次、快捷操作、空闲播放条。
- **发现（MusicRadar）**：平台筛选、换一批（`refresh=true`）、推荐理由/匹配分、试听、单曲下载复用 `/api/tracks/.../download`；空态按账号登录态引导，不伪造推荐。
- **监控**：列表/平台筛选/搜索、日期开关 PATCH、目录设置、取消监控、立即检查、添加监控抽屉（平台歌单 → 勾选 → 批量 toggle）；平台接口失败时展示真实错误。
- **下载**：状态标签、平台筛选、搜索；取消、重试、移除、重试全部失败、清理已完成；SSE 实时刷新，断线重连后 `GET /api/tasks?since=` 补齐。
- **搜索**：平台切换、分页、试听、下载、本地已存在/已入队状态。
- **配置**：账号与安全（平台登录/退出、应用密码）、下载渠道三选一、并发/冷却/音质、保存位置、标签歌词、监控参数、四类通知 + 测试、下载源（链接/脚本/上传、排序、启停、重载、测试、删除）、关于/主题；`PUT /api/settings` 局部保存。
- **日志**：`/api/logs?after=` 增量轮询、级别筛选、自动滚动、清空。
- **播放**：真实 `<audio>`、桌面常驻播放条（空闲/播放/加载/错误）、手机迷你条、全屏播放器（封面、曲目信息、进度拖动、音量、队列、上一首/下一首、关闭）；`/api/player/...` 失败显示真实原因。
- **体验**：深色默认（可跟随系统/日间）、localStorage 记忆；空/加载/错误/骨架；确认弹层；toast；focus-visible；`prefers-reduced-motion`；手机底部 5 项导航，搜索在顶栏。

## 假设

1. 演示数据没有真实平台凭证：账号显示未登录、推荐为空、播放取不到链接，均按真实状态展示。
2. 封面统一用 CSS 抽象封套，不加载远端 `cover_url`：后端 CSP `img-src 'self' data: blob:` 不允许外链图片，且这样离线可用。
3. 手机全屏播放器从迷你条进入；桌面以常驻播放条为主，队列按钮也可打开全屏视图。
4. 应用是单用户；顶栏头像使用中性的 `M`，不假设用户昵称。

## 实测（demo-data）

- 登录成功；桌面 1440×900、手机 390×844 全路由无横向滚动、无 JS 异常。
- SSE `/api/events` 200，UI 显示「SSE 已连接」；任务/监控事件触发刷新。
- 配置保存 `PUT /api/settings` 返回 200，toast「配置已保存并生效」。
- 主题日间/夜间切换生效；浅色配置页截图通过。
- 搜索「晴天」返回 20 条真实 QQ 结果；试听错误如实提示「无法获取播放链接（无版权、需要 VIP 或未登录）」；全屏播放器在手机端正常渲染。
- 添加监控在 demo 下返回真实 502「QQ 音乐未登录」，抽屉显示错误、重试与去登录。

## 已知缺口 / 风险

1. 真实平台账号、二维码、手机号、Cookie、非空推荐与真实音频播放无法在 demo 凭证下端到端验证；UI 与错误态已验证（主智能体已用真实账号复测发现页 30 条、账号登录态与搜索）。
2. 未做 NVDA/VoiceOver 实机走查；Chrome 桌面/移动模拟通过。
3. 多标签页同时打开会各自持有 SSE 长连接，Chrome 每域名 6 连接上限可能让第 7 个请求排队；单页使用无影响。
