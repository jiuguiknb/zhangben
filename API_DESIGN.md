# API 设计（Phase 0）

基线：JSON REST API `/api/v1`，HTTPS。统一身份验证、输入 schema 验证、结构化错误、请求追踪和权限检查。交易写操作支持 `Idempotency-Key`；同步另以 `operation_id` 幂等。业务金额采用十进制字符串，避免 JSON 数值被客户端浮点精度改变。

当前单用户阶段以 `Authorization: Bearer <APP_SECRET>` 保护 `/api/*` 路由，`/health` 保持公开用于容器健康检查。该共享密钥不是多用户认证或细粒度授权；公网使用仍必须配置强密钥和 HTTPS。Android 客户端可配置服务地址和共享密钥。

## 响应约定

成功列表使用 `{ "data": [], "meta": {"next_cursor": null} }`；单对象使用 `{ "data": {} }`。错误使用 `{ "error": {"code":"...", "message":"...", "details":{}, "request_id":"..."} }`。时间使用带时区 ISO 8601；金额字符串和币种代码同时返回。分页游标适用于变更流，普通筛选可使用 limit/offset。

## 第一阶段资源

| 路由 | 用途 |
|---|---|
| `GET/POST /accounts`、`POST /accounts/{id}/reconciliations` | 账户列表/创建和余额核对；账户编辑接口后续补充。 |
| `GET/POST /categories` | 分类列表和创建；预置分类由初始迁移建立，分类编辑后续补充。 |
| `GET/POST /transactions` | 查询与收入/支出录入；`POST /transactions/{id}/correct`、`/reverse`、`/restore` 以命令方式记录更正/冲正/恢复。 |
| `POST /transactions/{id}/post`、`/reverse`、`/restore` | 明确过账、冲正及恢复操作，均可审计。 |
| `POST /transfers`、`POST /transfers/{id}/reverse` | 原子化成对转账及冲正。 |
| `POST /transactions/{id}/refunds` | 创建关联的部分/全额退款。 |
| `GET /dashboard` | 返回账户币种余额、本月收入/支出/退款净额、结余、待确认交易数和口径。 |
| `GET /transactions?kind=&start=&end=&status=&account_id=` | 带期间/账户/类型筛选的组成明细。 |
| `GET /statistics/...` | 后续扩展统一统计服务的分类、趋势和账户变化查询。 |

## 导入、数据安全和同步接口

- CSV 导入已有预览、确认、读取和撤销端点，见下文。平台专用解析器、多文件和 Excel 导入后续补充。
- `GET /export` 生成标准化数据包；`POST /backups`、`GET /backups/{id}`、`POST /backups/{id}/restore-preview`、`POST /backups/{id}/restore` 提供分阶段备份恢复流程。
- `POST /sync/operations` 接收操作队列（operation_id、device_id、entity_id、base_version、kind、payload）；`GET /sync/changes?cursor=...` 拉取已授权变更；`GET /sync/conflicts` 查看冲突；`POST /sync/conflicts/{id}/resolution` 提交基于用户选择的解决事件；`POST /sync/devices` 注册设备。

冲突响应不能只返回通用 409：应包含当前版本、冲突实体字段差异和可选解决操作；服务端仍须重新验证财务约束。删除/恢复、冲正等操作使用明确命令，避免普通 PATCH 造成隐含的财务副作用。

## Dashboard 明细契约

每一项指标包括 `value`、`currency`、`period`、`as_of`、`definition`、`coverage`、`drilldown`。点击明细必须复用同一统计口径和快照游标/时间界限，避免首页数字与明细因过滤条件不同而不一致。对尚未支持的总资产/负债，应返回覆盖范围/不可用状态，不得伪造全局财务状况。
# 已入账交易的历史操作

- `GET /api/v1/transactions/{id}/history`：返回原交易当前状态、版本快照及关联的冲正/替代/恢复记录。

- `POST /api/v1/transactions/{id}/correct`：仅允许已入账收入或支出。请求包含必填 `reason`、新 `amount`，以及可选账户、分类、发生时间、备注。必须传 `Idempotency-Key`。服务器锁定原交易，在一个数据库事务中写入原流水冲正、替代流水、版本快照、审计事件和幂等记录。原金额和原流水保持不变；转账、退款和调整暂不支持该端点。
- `POST /api/v1/transactions/{id}/reverse`：仅冲正已入账收入或支出，要求理由和幂等键。原交易状态改为 `reversed`，金额字段不改，冲正分录通过 `ledger_entries.reversal_of` 指向原分录。
- `POST /api/v1/transactions/{id}/restore`：为已冲正收入或支出追加一笔新交易，要求理由和幂等键。旧交易与冲正记录继续保留；同一原交易只能恢复一次，后续如需撤销恢复结果，对恢复生成的新交易执行冲正。被更正替代的原交易不能直接恢复，需先冲正替代交易再恢复，以免旧金额和新金额同时生效。

三个接口都返回新记录 ID。冲正和恢复不是物理删除；所有金额变化仍通过新总账分录表达。

# 账单导入

- `POST /api/v1/imports/preview` 接收 UTF-8 CSV 文本、文件名、目标账户和列映射（date/amount/type 必填；note/category/external_id 可选）。原文和解析预览存为导入批次，不写正式交易。预览报告可识别格式错误、账户内重复交易和分类未匹配提示。
- `GET /api/v1/imports/{batch_id}` 读取批次预览和当前状态。
- `POST /api/v1/imports/{batch_id}/confirm` 将有效且非疑似重复行原子写为正式交易及总账分录。批次 ID 保证重复确认不会重复入账。
- `POST /api/v1/imports/{batch_id}/undo` 通过冲正分录撤销批次已入账交易，保留原记录及导入文件。请求需要 `reason`。

Phase 1 CSV 导入器采用人工字段映射；支付宝、微信、美团账单格式专用解析器后续逐个适配，导入仍需确认。
