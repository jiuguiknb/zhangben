"""Persist import previews and link imported transactions to their batch."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003_import_batches"
down_revision = "0002_transaction_relations"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("import_batches",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source_name", sa.String(120), nullable=False),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("raw_content", sa.Text(), nullable=False),
        sa.Column("staged_rows", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="preview"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.add_column("transactions", sa.Column("import_batch_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_transactions_import_batch", "transactions", "import_batches",
                          ["import_batch_id"], ["id"])
    op.create_index("ix_transactions_import_batch_id", "transactions", ["import_batch_id"])


def downgrade():
    op.drop_index("ix_transactions_import_batch_id", table_name="transactions")
    op.drop_constraint("fk_transactions_import_batch", "transactions", type_="foreignkey")
    op.drop_column("transactions", "import_batch_id")
    op.drop_table("import_batches")
