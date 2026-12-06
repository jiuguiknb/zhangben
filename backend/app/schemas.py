from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AccountCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    account_type: str = Field(min_length=1, max_length=32)
    currency: str = Field(min_length=3, max_length=3)
    initial_balance: str = "0"


class AccountRead(BaseModel):
    id: UUID
    name: str
    account_type: str
    currency: str
    active: bool
    version: int
    balance: Decimal = Decimal("0")
    model_config = ConfigDict(from_attributes=True)


class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str
    parent_id: UUID | None = None


class CategoryRead(CategoryCreate):
    id: UUID
    active: bool
    version: int
    model_config = ConfigDict(from_attributes=True)


class TransactionCreate(BaseModel):
    kind: str
    account_id: UUID
    category_id: UUID | None = None
    amount: str
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    occurred_at: datetime
    note: str | None = None
    status: str = "posted"


class TransferCreate(BaseModel):
    source_account_id: UUID
    destination_account_id: UUID
    source_amount: str
    destination_amount: str
    occurred_at: datetime
    note: str | None = None


class RefundCreate(BaseModel):
    original_transaction_id: UUID
    account_id: UUID
    amount: str
    occurred_at: datetime
    note: str | None = None


class ReconciliationCreate(BaseModel):
    actual_balance: str
    reason: str = Field(min_length=1, max_length=500)


class TransactionCorrection(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    amount: str
    account_id: UUID | None = None
    category_id: UUID | None = None
    occurred_at: datetime | None = None
    note: str | None = None


class TransactionReason(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class ImportPreviewCreate(BaseModel):
    filename: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=5_000_000)
    account_id: UUID
    columns: dict[str, str]
    currency: str | None = Field(default=None, min_length=3, max_length=3)


class ImportConfirm(BaseModel):
    row_indexes: list[int] | None = None


class TransactionRead(BaseModel):
    id: UUID
    kind: str
    status: str
    account_id: UUID
    amount: Decimal
    currency: str
    occurred_at: datetime
    recorded_at: datetime
    note: str | None
    source: str = "manual"
    related_transaction_id: UUID | None = None
    transfer_id: UUID | None = None
    model_config = ConfigDict(from_attributes=True)
