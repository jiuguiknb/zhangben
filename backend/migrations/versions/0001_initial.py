"""Initial finance ledger schema."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from uuid import UUID

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False), sa.Column("account_type", sa.String(32), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False), sa.Column("include_in_assets", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
    op.create_table("categories",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True), sa.Column("name", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False), sa.Column("parent_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("categories.id")),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()), sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
    op.bulk_insert(sa.table("categories",
        sa.column("id", postgresql.UUID(as_uuid=True)), sa.column("name", sa.String()),
        sa.column("kind", sa.String()), sa.column("active", sa.Boolean()), sa.column("version", sa.Integer())), [
        {"id": UUID("a0000000-0000-4000-8000-000000000001"), "name": "餐饮", "kind": "expense", "active": True, "version": 1},
        {"id": UUID("a0000000-0000-4000-8000-000000000002"), "name": "交通", "kind": "expense", "active": True, "version": 1},
        {"id": UUID("a0000000-0000-4000-8000-000000000003"), "name": "住房", "kind": "expense", "active": True, "version": 1},
        {"id": UUID("a0000000-0000-4000-8000-000000000004"), "name": "购物", "kind": "expense", "active": True, "version": 1},
        {"id": UUID("a0000000-0000-4000-8000-000000000005"), "name": "医疗", "kind": "expense", "active": True, "version": 1},
        {"id": UUID("a0000000-0000-4000-8000-000000000006"), "name": "其他支出", "kind": "expense", "active": True, "version": 1},
        {"id": UUID("a0000000-0000-4000-8000-000000000007"), "name": "工资", "kind": "income", "active": True, "version": 1},
        {"id": UUID("a0000000-0000-4000-8000-000000000008"), "name": "奖金", "kind": "income", "active": True, "version": 1},
        {"id": UUID("a0000000-0000-4000-8000-000000000009"), "name": "其他收入", "kind": "income", "active": True, "version": 1},
    ])
    op.create_table("transactions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True), sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("status", sa.String(24), nullable=False), sa.Column("account_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("category_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("categories.id")), sa.Column("transfer_id", postgresql.UUID(as_uuid=True)),
        sa.Column("amount", sa.Numeric(20,6), nullable=False), sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False), sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.Text()), sa.Column("source", sa.String(32), nullable=False), sa.Column("source_transaction_id", sa.String(200)),
        sa.Column("original_amount", sa.Numeric(20,6)), sa.Column("original_currency", sa.String(3)), sa.Column("exchange_rate", sa.Numeric(24,12)),
        sa.Column("converted_amount", sa.Numeric(20,6)), sa.Column("converted_currency", sa.String(3)),
        sa.Column("deleted_at", sa.DateTime(timezone=True)), sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
    op.create_index("ix_transactions_transfer_id", "transactions", ["transfer_id"])
    op.create_table("ledger_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True), sa.Column("transaction_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("transactions.id"), nullable=False),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("accounts.id"), nullable=False), sa.Column("amount", sa.Numeric(20,6), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False), sa.Column("posted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reversal_of", postgresql.UUID(as_uuid=True), sa.ForeignKey("ledger_entries.id")))
    op.create_index("ix_ledger_entries_transaction_id", "ledger_entries", ["transaction_id"])
    op.create_index("ix_ledger_entries_account_id", "ledger_entries", ["account_id"])
    op.create_table("audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True), sa.Column("entity_type", sa.String(40), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False), sa.Column("action", sa.String(40), nullable=False),
        sa.Column("operation_id", postgresql.UUID(as_uuid=True), unique=True), sa.Column("actor_device_id", postgresql.UUID(as_uuid=True)),
        sa.Column("before", postgresql.JSONB()), sa.Column("after", postgresql.JSONB()), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("transaction_revisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True), sa.Column("transaction_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("transactions.id"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False), sa.Column("before", postgresql.JSONB(), nullable=False), sa.Column("after", postgresql.JSONB(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False), sa.Column("source", sa.String(32), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("transaction_id", "revision", name="uq_transaction_revision"))
    op.create_index("ix_transaction_revisions_transaction_id", "transaction_revisions", ["transaction_id"])
    op.create_table("refund_links",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True), sa.Column("original_transaction_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("transactions.id"), nullable=False),
        sa.Column("refund_transaction_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("transactions.id"), nullable=False, unique=True),
        sa.Column("amount", sa.Numeric(20,6), nullable=False), sa.Column("currency", sa.String(3), nullable=False))
    op.create_table("idempotency_records",
        sa.Column("key", sa.String(200), primary_key=True), sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("transactions.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))

def downgrade():
    op.drop_table("idempotency_records")
    op.drop_table("refund_links")
    op.drop_index("ix_transaction_revisions_transaction_id", table_name="transaction_revisions")
    op.drop_table("transaction_revisions")
    op.drop_table("audit_events")
    op.drop_index("ix_ledger_entries_account_id", table_name="ledger_entries")
    op.drop_index("ix_ledger_entries_transaction_id", table_name="ledger_entries")
    op.drop_table("ledger_entries")
    op.drop_index("ix_transactions_transfer_id", table_name="transactions")
    op.drop_table("transactions")
    op.drop_table("categories")
    op.drop_table("accounts")
