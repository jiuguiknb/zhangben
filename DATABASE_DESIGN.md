# 数据库核心设计（Phase 0）

状态：概念模型，待关键口径确认；不是已实现的 schema。生产数据库建议 PostgreSQL。除明确标注外，实体使用 UUID、`created_at`、`updated_at`、`version`；用户数据按个人单租户实现，但保留 `owner_id`/租户边界决策空间。

## 核心实体和关系

```mermaid
erDiagram
  ACCOUNT ||--o{ LEDGER_ENTRY : posts
  CATEGORY ||--o{ TRANSACTION : classifies
  TRANSACTION ||--o{ LEDGER_ENTRY : generates
  TRANSACTION ||--o{ TRANSACTION_REVISION : revised_by
  TRANSACTION ||--o{ REFUND_LINK : original
  TRANSACTION ||--o{ REFUND_LINK : refund
  TRANSFER ||--|{ TRANSACTION : groups
  CURRENCY ||--o{ ACCOUNT : denominates
  CURRENCY ||--o{ TRANSACTION : denominates
  TRANSACTION ||--o{ TRANSACTION_TAG : tagged
  TAG ||--o{ TRANSACTION_TAG : labels
  IMPORT_BATCH ||--o{ STAGED_TRANSACTION : stages
  STAGED_TRANSACTION ||--o| TRANSACTION : posts_as
  DEVICE ||--o{ SYNC_OPERATION : submits
  SYNC_OPERATION ||--o| SYNC_CONFLICT : may_create
  TRANSACTION ||--o{ AUDIT_EVENT : audited
```

实体说明：

- **Account**：账户名称、类型、机构、币种、是否计入资产、启用状态、排序；初始余额以指定日期的 opening entry 表达，避免未来直接改初始余额掩盖历史。
- **Currency**：ISO/自定义代码、名称、minor unit 精度；精度规则变更不得重解释已有金额。
- **Category**：类型（收入/支出等）、父分类、软删除/停用状态；历史交易引用不可因删除分类而失联。
- **Transaction**：业务意图和来源记录，包括类型/状态（待确认/已入账/作废等）、发生时间、录入时间、账户/分类、原币金额、备注、来源和设备。交易是逻辑对象；实际账户影响由 ledger entries 表达。
- **LedgerEntry**：不可变过账分录，账户、交易、金额、币种、方向、账期/发生时间、关联组。过账后更正采用反向分录与替代记录；分录只能由受控过账服务生成。
- **Transfer**：关联转账双方交易/分录，共同 transfer_id、两侧币种与金额、成交汇率及手续费归属；以数据库约束保证双方一致提交。
- **TransactionRevision**：修订序号、前后字段快照/差异、原因、操作者、设备、修订时间；敏感数据保留策略需确认。
- **RefundLink**：原消费、退款交易、退款金额及币种；支持一对多部分退款并约束累计退款规则。
- **ExchangeRateSnapshot**：源/目标币种、精确汇率、时间、来源；交易记录固定其使用的快照和折算值。
- **AuditEvent**：实体、动作、操作者/设备、时间、前后摘要、关联请求/操作 ID；可审计重要配置与交易操作。
- **Tag / TransactionTag**：标签与交易多对多关联。
- **ImportBatch / ImportFile / StagedTransaction**：原始文件元数据和哈希、解析器版本、原始字段 JSON、规范化候选记录、映射结果、重复提示、最终过账交易 ID、批次撤销状态。原文件独立持久化。
- **Device / SyncOperation / SyncConflict / SyncCursor**：设备身份、操作 ID（全局唯一幂等键）、实体及基线版本、操作种类和负载、服务端序号/时间、冲突双方快照、解决事件、逐设备增量游标。
- **RecurringSchedule / Occurrence** 与 **Budget / BudgetPeriod**：后续阶段加入；周期发生实例以唯一 schedule+period 防重复，预算范围与统一统计口径关联。
- **Attachment**：文件哈希、MIME、大小、安全存储键和元数据，文件放附件卷/对象存储，数据库不放大文件内容。

## 财务分录模型

建议将业务交易与账户分录分离。收入/支出通常生成影响一个资产账户的分录；转账生成两个账户分录并共用 transfer_id；手续费生成独立费用交易/分录；调整生成带原因的调整交易；退款是一笔有退款类型的资金流并关联原消费。具体借贷复式账模型、信用卡负债方向及费用科目在确认会计口径后定稿。

账户余额查询针对已入账、未冲销、非软删除逻辑状态的分录聚合。对已发生过账的记录，所谓“删除”必须创建冲正/作废事件，不物理删除流水；回收站只作用于允许撤销的业务对象，且撤销必须更新余额投影并保留审计轨迹。

金额采用 `NUMERIC` 或整数最小单位，禁止 `FLOAT/DOUBLE`。字段中必须固定金额所用币种；汇总不同币种前必须明确折算币种、汇率时间和舍入方式。

## 约束和索引

- UUID 主键；外键限制账户、币种、交易和分录引用完整性。
- `sync_operation.operation_id` 唯一；外部来源平台+账户范围+平台交易号唯一（平台号非空时）。
- 转账成对结构通过事务级约束/应用服务和一致性检查实现；不能只依赖 UI。
- 索引：交易发生时间、录入时间、账户+时间、分类+时间、状态+时间、导入批次、设备游标、冲突未解决状态；按查询负载再验证。
- 删除/停用以 `deleted_at`/状态标志实现；账本分录和审计记录保留策略单独管理。
- 迁移必须前向版本化，并备有升级前备份及失败恢复步骤。
# 交易更正关联

`transactions.related_transaction_id` 是自引用外键，用于将冲正、替代和恢复记录指回其原始交易。冲正总账行同时通过 `ledger_entries.reversal_of` 指向被抵消的原始总账行。`transaction_revisions` 保存更正或冲正前后的 JSON 快照、理由与来源。迁移 `0002_transaction_relations` 增加关联列，不修改已发布的初始迁移。
