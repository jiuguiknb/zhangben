# 部署说明（开发基线）

## Docker Compose

1. 安装 Docker Engine/Compose 插件。
2. 将 `.env.example` 复制为 `.env`，设置强随机 `POSTGRES_PASSWORD` 与 `APP_SECRET`；不要把 `.env` 提交到 Git。
3. `docker compose up --build`。应用容器等待 PostgreSQL 健康检查后执行 `alembic upgrade head`，然后启动 API 与内嵌静态 Web。
4. 默认访问 `http://127.0.0.1:8000`。端口只绑定本机回环地址；当前版本使用单一共享 APP_SECRET bearer key，没有多用户/角色控制。远程访问还必须配置强 APP_SECRET、HTTPS 反向代理和受信证书。

PostgreSQL、附件和备份使用独立 Docker volumes。当前附件/备份流程尚未实现，预留卷不代表已具备可恢复备份。应在 Arch 主机上配置并定期验证 PostgreSQL 的独立备份，然后再录入唯一财务数据。

## 本地分开运行

后端：Python 3.12+，在 `backend/` 安装 `requirements.txt`，配置 `DATABASE_URL`（本机 PostgreSQL）后运行 `alembic upgrade head` 和 `uvicorn app.main:app --reload`。前端：Node.js 24+ 和 pnpm，在 `frontend/` 运行 `pnpm install --frozen-lockfile`、`pnpm dev`。Vite 将 `/api` 代理到 `localhost:8000`。

## GitHub Actions

CI 构建 Web/PWA 和 Android debug APK，并将 APK 作为 workflow artifact 保存；仓库未配置发布密钥，工作流不发布商店。将来添加发布签名时，应将签名凭据保存在 GitHub Actions Secrets，不能写入仓库文件。
