# 猴知了前端

Vue 3 + TypeScript + Vite 的前端工程骨架。当前只包含启动占位页，业务页面由前端同学后续实现。

## 环境要求

- Node.js 22 LTS（推荐）
- npm 10+

## 安装与启动

```powershell
cd frontend
npm install
npm run dev
```

开发地址：

```text
http://localhost:5173
```

开发服务器监听：

```text
0.0.0.0:5173
```

端口固定为 `5173`，`strictPort: true`；端口被占用时会直接失败，不会自动换端口。

## 构建

```powershell
npm run build
npm run preview
```

## API 代理

所有业务请求统一使用：

```text
/api/v1
```

Vite 会把 `/api` 代理到 FastAPI 后端；代理目标由环境变量控制：

```text
VITE_API_PROXY_TARGET
```

默认：

```text
http://127.0.0.1:8000
```

单机联调：

```powershell
Copy-Item .env.example .env.local
```

两台电脑联调时，在前端电脑创建 `.env.local`：

```text
VITE_API_PROXY_TARGET=http://后端电脑的WLAN_IP:8000
```

例如：

```text
VITE_API_PROXY_TARGET=http://192.168.1.20:8000
```

要求：

- 后端监听 `0.0.0.0:8000`，或至少监听前端可访问的 WLAN IP；
- Windows 防火墙允许 8000 端口；
- `.env.local` 已被 `.gitignore` 忽略，不要提交；
- 不要把后端地址硬编码到业务代码。

## 后端接口文档

前端必须参考：

```text
../docs/handover/frontend-api-contract.md
../docs/handover/frontend-integration-guide.md
```

Swagger：

```text
http://127.0.0.1:8000/docs
http://127.0.0.1:8000/openapi.json
```

## 当前范围

本骨架只显示“猴知了”和启动状态，不包含：

- 视频管理；
- 视频上传；
- 知识点检索；
- transcript-search；
- Word/PPT 下载。

这些页面由前端同学后续根据接口契约实现。
