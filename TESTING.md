# 测试方法与当前结果

## 后端领域测试

```powershell
python -m pip install -r backend/requirements.txt
python -m pytest backend/tests
```

测试覆盖 Decimal 精度与浮点拒绝、收支余额方向、退款正向金额及转账成对净额。数据库 API 集成、导入预览/确认/撤销、交易修订、PostgreSQL 迁移、移动端 UI、Docker 重启/恢复和双设备同步测试尚未完成。

GitHub Actions 在 Ubuntu 上运行后端测试、Web TypeScript/Vite 构建、Capacitor Android debug 编译和 Docker 构建。只有绿色 workflow 才证明云端构建成功；本地当前环境缺少 Docker 与 Python Web 依赖，须待可运行环境执行验证。
