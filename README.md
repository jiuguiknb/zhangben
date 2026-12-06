# 账本自托管服务

个人财务服务端与 Docker Compose 部署仓库。手机端源码和 Android 构建位于 [zhangben-app](https://github.com/jiuguiknb/zhangben-app)；本仓库以 Git 子模块固定引用对应客户端版本，Docker 镜像会将 Web 客户端静态资源一并打包。

## Arch 部署

在 Arch 主机安装 Docker Engine 与 Compose 插件，然后克隆（需包含客户端子模块）：

```sh
git clone --recurse-submodules https://github.com/jiuguiknb/zhangben.git
cd zhangben
cp .env.example .env
```

编辑 `.env`，为 `POSTGRES_PASSWORD` 和 `APP_SECRET` 设置各自的强随机值，再启动：

```sh
docker compose up -d --build
```

默认只监听主机回环地址 `127.0.0.1:8000`。要从手机访问，请通过 HTTPS 反向代理安全暴露服务，并在 App 设置中填写该 HTTPS 地址及 `APP_SECRET`。不要把 `.env` 上传到 GitHub。

## 已实现

- FastAPI + PostgreSQL + Alembic 数据迁移。
- Decimal 账务、复式转账流水、退款关联、幂等键和审计记录。
- 交易更正/冲正/恢复历史，CSV 账单预览、重复检测、人工确认和批次撤销。
- React Web 客户端与 Capacitor Android 客户端；离线收入/支出/转账队列在网络恢复后提交。
- GitHub Actions 检查后端、构建 Docker 镜像；Android APK 在 [zhangben-app](https://github.com/jiuguiknb/zhangben-app) 的 Actions artifact 下载。

## 当前限制

当前使用一个共享 `APP_SECRET`，没有多用户、设备身份或角色权限。完整设备同步、WebDAV 版本备份/恢复、数据库备份 API、预算、定期账单和完整财务 Dashboard 指标仍在计划中。Compose 预留的备份卷本身不是可恢复备份方案；录入唯一财务数据前，请在 Arch 上配置并验证独立 PostgreSQL 备份。

## 文档

- [架构决策](ARCHITECTURE.md)
- [数据库设计](DATABASE_DESIGN.md)
- [API 设计](API_DESIGN.md)
- [业务规则](BUSINESS_RULES.md)
- [部署说明](DEPLOYMENT.md)
- [测试说明](TESTING.md)
- [开发计划](DEVELOPMENT_PLAN.md)
