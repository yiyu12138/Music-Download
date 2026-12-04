# Music Monitor · 生产前端

当前界面采用 **Apple 设计语言**：SF 字体栈、系统蓝强调色、连续圆角、毛玻璃材质与浅/深两套主题。

- `index.html`：应用外壳、SVG 图标 sprite、播放器挂载点
- `static/app.css`：基础组件与布局
- `static/apple.css`：Apple 设计语言主题层（生产样式入口）
- `static/app.js`、`static/core.js`、`static/data.js`、`static/player.js`：路由、状态、API/SSE、播放器
- `static/pages/`：各页面模块

由 FastAPI 直接托管，无 CDN、无构建步骤。
