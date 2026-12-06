from datetime import datetime, timezone
from decimal import Decimal
import csv
import io
import hashlib
import hmac
import json
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .db import get_db, settings
from .domain.money import MoneyError, currency_scale, parse_amount, signed_flow
from .models import Account, AuditEvent, Category, IdempotencyRecord, LedgerEntry, RefundLink, Transaction, TransactionRevision, ImportBatch
from .schemas import AccountCreate, AccountRead, CategoryCreate, CategoryRead, ReconciliationCreate, RefundCreate, TransactionCreate, TransactionRead, TransferCreate, TransactionCorrection, TransactionReason, ImportPreviewCreate, ImportConfirm
from .domain.ledger import transfer_entries

app = FastAPI(title="Personal Finance API", version="1.0.0", openapi_url="/api/v1/openapi.json")
app.add_middleware(CORSMiddleware, allow_origins=[settings.web_origin, "capacitor://localhost",
                   "http://localhost", "https://localhost"], allow_credentials=True,
                   allow_methods=["GET", "POST", "PATCH"], allow_headers=["*"])


@app.middleware("http")
async def authenticate_api(request, call_next):
    if request.url.path.startswith("/api/") and request.method != "OPTIONS":
        expected = settings.app_secret
        provided = request.headers.get("Authorization", "")
        if not expected or not hmac.compare_digest(provided.encode("utf-8"), f"Bearer {expected}".encode("utf-8")):
            return JSONResponse(status_code=401, content={"error": {"code": "unauthorized",
                "message": "A valid Personal Finance access key is required."}})
    return await call_next(request)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/v1/accounts")
def list_accounts(db: Session = Depends(get_db)):
    rows = db.execute(select(Account).order_by(Account.name)).scalars().all()
    result = []
    for account in rows:
        balance = db.scalar(select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
            LedgerEntry.account_id == account.id))
        result.append({**AccountRead.model_validate(account).model_dump(mode="json"), "balance": str(balance)})
    return {"data": result}


@app.get("/api/v1/categories")
def list_categories(db: Session = Depends(get_db)):
    rows = db.execute(select(Category).where(Category.active.is_(True)).order_by(Category.kind, Category.name)).scalars().all()
    return {"data": [CategoryRead.model_validate(row).model_dump(mode="json") for row in rows]}


@app.post("/api/v1/categories", status_code=201)
def create_category(body: CategoryCreate, db: Session = Depends(get_db)):
    if body.kind not in {"income", "expense"}:
        raise HTTPException(422, "Category kind must be income or expense")
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Category name cannot be blank")
    if body.parent_id and not db.get(Category, body.parent_id):
        raise HTTPException(422, "Parent category not found")
    category = Category(name=name, kind=body.kind, parent_id=body.parent_id)
    db.add(category); db.flush()
    db.add(AuditEvent(entity_type="category", entity_id=category.id, action="created",
                      after={"name": category.name, "kind": category.kind}))
    db.commit(); db.refresh(category)
    return {"data": CategoryRead.model_validate(category).model_dump(mode="json")}


@app.post("/api/v1/accounts", status_code=201)
def create_account(body: AccountCreate, db: Session = Depends(get_db)):
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Account name cannot be blank")
    currency = body.currency.upper()
    try:
        initial = parse_amount(body.initial_balance, scale=currency_scale(currency))
    except MoneyError as exc:
        raise HTTPException(422, str(exc)) from exc
    if initial < 0:
        raise HTTPException(422, "Initial balance cannot be negative")
    account = Account(name=name, account_type=body.account_type, currency=currency)
    db.add(account)
    db.flush()
    if initial > 0:
        now = datetime.now(timezone.utc)
        opening = Transaction(kind="opening_balance", status="posted", account_id=account.id,
                              amount=initial, currency=currency, occurred_at=now,
                              source="opening_balance", note="期初余额")
        db.add(opening); db.flush()
        db.add(LedgerEntry(transaction_id=opening.id, account_id=account.id,
                           amount=initial, currency=currency, posted_at=now))
    db.add(AuditEvent(entity_type="account", entity_id=account.id, action="created",
                      after={"name": account.name, "currency": account.currency,
                             "initial_balance": str(initial)}))
    db.commit()
    db.refresh(account)
    result = AccountRead.model_validate(account).model_dump(mode="json")
    result["balance"] = str(initial)
    return {"data": result}


@app.get("/api/v1/transactions")
def list_transactions(limit: int = 100, kind: str | None = None, start: datetime | None = None,
                      end: datetime | None = None, account_id: UUID | None = None, status: str | None = None,
                      db: Session = Depends(get_db)):
    limit = min(max(limit, 1), 500)
    query = select(Transaction).where(Transaction.deleted_at.is_(None))
    if kind == "spending":
        query = query.where(Transaction.kind.in_(["expense", "refund"]))
    elif kind == "cashflow":
        query = query.where(Transaction.kind.in_(["income", "expense", "refund"]))
    elif kind:
        query = query.where(Transaction.kind == kind)
    if status:
        query = query.where(Transaction.status == status)
    if start:
        query = query.where(Transaction.occurred_at >= start)
    if end:
        query = query.where(Transaction.occurred_at < end)
    if account_id:
        query = query.where(Transaction.account_id == account_id)
    rows = db.execute(query.order_by(Transaction.occurred_at.desc()).limit(limit)).scalars().all()
    return {"data": [TransactionRead.model_validate(row).model_dump(mode="json") for row in rows]}


@app.post("/api/v1/transactions", status_code=201)
def create_transaction(body: TransactionCreate, db: Session = Depends(get_db),
                       idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    if body.status not in {"posted", "pending"}:
        raise HTTPException(422, "status must be posted or pending")
    if body.kind not in {"income", "expense"}:
        raise HTTPException(422, "Use the dedicated refund or transfer endpoint for this transaction kind")
    account = db.get(Account, body.account_id)
    if not account or not account.active:
        raise HTTPException(404, "Account not found or inactive")
    currency = (body.currency or account.currency).upper()
    if currency != account.currency:
        raise HTTPException(422, "Transaction currency must match account currency in Phase 1")
    try:
        amount = parse_amount(body.amount, scale=currency_scale(currency))
        if amount <= 0:
            raise MoneyError("Amount must be greater than zero")
        delta = signed_flow(body.kind, amount)
    except MoneyError as exc:
        raise HTTPException(422, str(exc)) from exc
    if body.category_id is not None:
        category = db.get(Category, body.category_id)
        if not category or not category.active or category.kind != body.kind:
            raise HTTPException(422, "Category is missing, inactive, or has a different transaction kind")
    digest = None
    if idempotency_key:
        digest = hashlib.sha256(json.dumps(body.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()
        prior = db.get(IdempotencyRecord, idempotency_key)
        if prior:
            if prior.request_hash != digest:
                raise HTTPException(409, "Idempotency-Key was already used with a different request")
            existing = db.get(Transaction, prior.transaction_id)
            return {"data": TransactionRead.model_validate(existing).model_dump(mode="json")}
    tx = Transaction(kind=body.kind, status=body.status, account_id=body.account_id,
                     category_id=body.category_id, amount=amount, currency=currency,
                     occurred_at=body.occurred_at, note=body.note, source="manual")
    db.add(tx)
    db.flush()
    if body.status == "posted":
        db.add(LedgerEntry(transaction_id=tx.id, account_id=account.id,
                           amount=delta, currency=account.currency, posted_at=body.occurred_at))
    if idempotency_key and digest:
        db.add(IdempotencyRecord(key=idempotency_key, request_hash=digest, transaction_id=tx.id))
    db.add(AuditEvent(entity_type="transaction", entity_id=tx.id,
                      action="posted" if body.status == "posted" else "created_pending",
                      operation_id=uuid4(), after={"kind": tx.kind, "amount": str(amount),
                                                   "currency": tx.currency,
                                                   "idempotency_key": idempotency_key}))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if idempotency_key:
            prior = db.get(IdempotencyRecord, idempotency_key)
            if prior and prior.request_hash == digest:
                existing = db.get(Transaction, prior.transaction_id)
                return {"data": TransactionRead.model_validate(existing).model_dump(mode="json")}
            if prior:
                raise HTTPException(409, "Idempotency-Key was already used with a different request")
        raise
    db.refresh(tx)
    return {"data": TransactionRead.model_validate(tx).model_dump(mode="json")}


@app.post("/api/v1/transfers", status_code=201)
def create_transfer(body: TransferCreate, db: Session = Depends(get_db),
                    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    digest = hashlib.sha256(json.dumps(body.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()
    if idempotency_key:
        prior = db.get(IdempotencyRecord, idempotency_key)
        if prior:
            if prior.request_hash != digest:
                raise HTTPException(409, "Idempotency-Key was already used with a different request")
            outgoing_existing = db.get(Transaction, prior.transaction_id)
            incoming_existing = db.scalar(select(Transaction).where(
                Transaction.transfer_id == outgoing_existing.transfer_id,
                Transaction.kind == "transfer_in"))
            return {"data": {"transfer_id": str(outgoing_existing.transfer_id),
                             "outgoing": str(outgoing_existing.id), "incoming": str(incoming_existing.id)}}
    source = db.get(Account, body.source_account_id)
    destination = db.get(Account, body.destination_account_id)
    if not source or not destination or not source.active or not destination.active:
        raise HTTPException(404, "Transfer account not found or inactive")
    try:
        debit, credit = transfer_entries(source.id, destination.id, body.source_amount,
                                         body.destination_amount, source.currency, destination.currency,
                                         source_scale=currency_scale(source.currency),
                                         destination_scale=currency_scale(destination.currency))
    except (ValueError, MoneyError) as exc:
        raise HTTPException(422, str(exc)) from exc
    group = debit.transfer_id
    outgoing = Transaction(kind="transfer_out", status="posted", account_id=source.id,
        transfer_id=group, amount=-debit.amount, currency=source.currency, occurred_at=body.occurred_at,
        note=body.note, source="manual")
    incoming = Transaction(kind="transfer_in", status="posted", account_id=destination.id,
        transfer_id=group, amount=credit.amount, currency=destination.currency, occurred_at=body.occurred_at,
        note=body.note, source="manual")
    db.add_all([outgoing, incoming]); db.flush()
    db.add_all([LedgerEntry(transaction_id=outgoing.id, account_id=source.id, amount=debit.amount,
                            currency=source.currency, posted_at=body.occurred_at),
                LedgerEntry(transaction_id=incoming.id, account_id=destination.id, amount=credit.amount,
                            currency=destination.currency, posted_at=body.occurred_at),
                AuditEvent(entity_type="transfer", entity_id=group, action="posted",
                           after={"source_amount": str(-debit.amount), "destination_amount": str(credit.amount),
                                  "source_currency": source.currency, "destination_currency": destination.currency})])
    if idempotency_key:
        db.add(IdempotencyRecord(key=idempotency_key, request_hash=digest, transaction_id=outgoing.id))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if idempotency_key:
            prior = db.get(IdempotencyRecord, idempotency_key)
            if prior and prior.request_hash == digest:
                outgoing_existing = db.get(Transaction, prior.transaction_id)
                incoming_existing = db.scalar(select(Transaction).where(
                    Transaction.transfer_id == outgoing_existing.transfer_id,
                    Transaction.kind == "transfer_in"))
                return {"data": {"transfer_id": str(outgoing_existing.transfer_id),
                                 "outgoing": str(outgoing_existing.id), "incoming": str(incoming_existing.id)}}
            if prior:
                raise HTTPException(409, "Idempotency-Key was already used with a different request")
        raise
    return {"data": {"transfer_id": str(group), "outgoing": str(outgoing.id), "incoming": str(incoming.id)}}


@app.post("/api/v1/transfers/{transfer_id}/reverse", status_code=201)
def reverse_transfer(transfer_id: UUID, body: TransactionReason, db: Session = Depends(get_db),
                     idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    key, digest = _operation_key(db, idempotency_key, body.model_dump(mode="json"))
    prior = db.get(IdempotencyRecord, key)
    if prior:
        reversals = db.execute(select(Transaction).where(Transaction.transfer_id == transfer_id,
            Transaction.source == "transfer_reversal")).scalars().all()
        return {"data": {"transfer_id": str(transfer_id), "reversals": [str(row.id) for row in reversals]}}
    originals = db.execute(select(Transaction).where(Transaction.transfer_id == transfer_id,
        Transaction.kind.in_(["transfer_out", "transfer_in"])).with_for_update()).scalars().all()
    if len(originals) != 2 or any(row.status != "posted" for row in originals):
        raise HTTPException(409, "Only a complete active transfer can be reversed")
    now = datetime.now(timezone.utc); reversals=[]
    for original in originals:
        entry = db.execute(select(LedgerEntry).where(LedgerEntry.transaction_id == original.id).with_for_update()).scalar_one_or_none()
        if not entry:
            raise HTTPException(409, "Transfer is missing a ledger entry")
        reversal = Transaction(kind="transfer_reversal", status="posted", account_id=original.account_id,
            transfer_id=transfer_id, amount=abs(original.amount), currency=original.currency, occurred_at=now,
            note=body.reason.strip(), source="transfer_reversal", related_transaction_id=original.id)
        db.add(reversal);db.flush();reversals.append(reversal)
        db.add(LedgerEntry(transaction_id=reversal.id, account_id=entry.account_id, amount=-entry.amount,
            currency=entry.currency, posted_at=now, reversal_of=entry.id))
        original.status="reversed";original.version+=1
    db.add_all([AuditEvent(entity_type="transfer", entity_id=transfer_id, action="reversed",
        operation_id=uuid4(), after={"reason": body.reason.strip(), "reversal_ids": [str(row.id) for row in reversals]}),
        IdempotencyRecord(key=key, request_hash=digest, transaction_id=reversals[0].id)])
    db.commit()
    return {"data": {"transfer_id": str(transfer_id), "reversals": [str(row.id) for row in reversals]}}


@app.post("/api/v1/transfers/{transfer_id}/restore", status_code=201)
def restore_transfer(transfer_id: UUID, body: TransactionReason, db: Session = Depends(get_db),
                     idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    key, digest = _operation_key(db, idempotency_key, body.model_dump(mode="json"))
    prior = db.get(IdempotencyRecord, key)
    if prior:
        outgoing = db.get(Transaction, prior.transaction_id)
        incoming = db.scalar(select(Transaction).where(Transaction.transfer_id == outgoing.transfer_id,
            Transaction.kind == "transfer_in"))
        return {"data": {"transfer_id": str(outgoing.transfer_id), "outgoing": str(outgoing.id), "incoming": str(incoming.id)}}
    originals = db.execute(select(Transaction).where(Transaction.transfer_id == transfer_id,
        Transaction.kind.in_(["transfer_out", "transfer_in"])).with_for_update()).scalars().all()
    if len(originals) != 2 or any(row.status != "reversed" for row in originals):
        raise HTTPException(409, "Only a fully reversed transfer can be restored")
    outgoing_original = next(row for row in originals if row.kind == "transfer_out")
    incoming_original = next(row for row in originals if row.kind == "transfer_in")
    source = db.get(Account, outgoing_original.account_id); destination = db.get(Account, incoming_original.account_id)
    if not source or not destination or not source.active or not destination.active:
        raise HTTPException(409, "Original transfer account is unavailable")
    debit, credit = transfer_entries(source.id, destination.id, str(abs(outgoing_original.amount)),
        str(abs(incoming_original.amount)), source.currency, destination.currency,
        source_scale=currency_scale(source.currency), destination_scale=currency_scale(destination.currency))
    now=datetime.now(timezone.utc); group=debit.transfer_id
    outgoing=Transaction(kind="transfer_out",status="posted",account_id=source.id,transfer_id=group,
        amount=-debit.amount,currency=source.currency,occurred_at=now,note=body.reason.strip(),source="restore",
        related_transaction_id=outgoing_original.id)
    incoming=Transaction(kind="transfer_in",status="posted",account_id=destination.id,transfer_id=group,
        amount=credit.amount,currency=destination.currency,occurred_at=now,note=body.reason.strip(),source="restore",
        related_transaction_id=incoming_original.id)
    db.add_all([outgoing,incoming]);db.flush()
    db.add_all([LedgerEntry(transaction_id=outgoing.id,account_id=source.id,amount=debit.amount,currency=source.currency,posted_at=now),
        LedgerEntry(transaction_id=incoming.id,account_id=destination.id,amount=credit.amount,currency=destination.currency,posted_at=now),
        AuditEvent(entity_type="transfer",entity_id=transfer_id,action="restored_as_new_transfer",operation_id=uuid4(),
            after={"new_transfer_id":str(group),"reason":body.reason.strip()}),
        IdempotencyRecord(key=key,request_hash=digest,transaction_id=outgoing.id)])
    db.commit()
    return {"data":{"transfer_id":str(group),"outgoing":str(outgoing.id),"incoming":str(incoming.id)}}


@app.post("/api/v1/transactions/{transaction_id}/refunds", status_code=201)
def create_refund(transaction_id: UUID, body: RefundCreate, db: Session = Depends(get_db)):
    original = db.execute(select(Transaction).where(
        Transaction.id == body.original_transaction_id).with_for_update()).scalar_one_or_none()
    account = db.get(Account, body.account_id)
    if not original or original.kind != "expense" or not account or not account.active:
        raise HTTPException(404, "Original expense or refund account not found")
    if original.id != transaction_id:
        raise HTTPException(400, "Path transaction id must match original_transaction_id")
    if account.currency != original.currency:
        raise HTTPException(422, "Refund currency must match original transaction currency")
    try:
        amount = parse_amount(body.amount, scale=currency_scale(account.currency))
    except MoneyError as exc:
        raise HTTPException(422, str(exc)) from exc
    if amount <= 0:
        raise HTTPException(422, "Refund amount must be greater than zero")
    refunded = db.scalar(select(func.coalesce(func.sum(RefundLink.amount), 0)).where(
        RefundLink.original_transaction_id == original.id)) or Decimal(0)
    if refunded + amount > original.amount:
        raise HTTPException(422, "Refund total cannot exceed original expense amount")
    refund = Transaction(kind="refund", status="posted", account_id=account.id, amount=amount,
        currency=account.currency, occurred_at=body.occurred_at, note=body.note, source="manual")
    db.add(refund); db.flush()
    db.add_all([RefundLink(original_transaction_id=original.id, refund_transaction_id=refund.id,
                          amount=amount, currency=account.currency),
                LedgerEntry(transaction_id=refund.id, account_id=account.id, amount=amount,
                            currency=account.currency, posted_at=body.occurred_at),
                AuditEvent(entity_type="transaction", entity_id=refund.id, action="refund_posted",
                           after={"original_transaction_id": str(original.id), "amount": str(amount), "currency": account.currency})])
    db.commit(); db.refresh(refund)
    return {"data": TransactionRead.model_validate(refund).model_dump(mode="json")}


def _parse_import_date(value: str) -> datetime:
    candidate = value.strip()
    if not candidate:
        raise ValueError("缺少交易日期")
    try:
        parsed = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
    except ValueError:
        parsed = None
        for pattern in ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y/%m/%d", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(candidate, pattern)
                break
            except ValueError:
                pass
        if parsed is None:
            raise ValueError("无法识别日期格式")
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


@app.post("/api/v1/imports/preview", status_code=201)
def preview_import(body: ImportPreviewCreate, db: Session = Depends(get_db)):
    account = db.get(Account, body.account_id)
    if not account or not account.active:
        raise HTTPException(404, "Account not found or inactive")
    currency = (body.currency or account.currency).upper()
    if currency != account.currency:
        raise HTTPException(422, "Import currency must match selected account currency")
    required = {"date", "amount", "type"}
    if not required.issubset(body.columns):
        raise HTTPException(422, "columns must map date, amount, and type")
    try:
        reader = csv.DictReader(io.StringIO(body.content))
        if not reader.fieldnames:
            raise ValueError("CSV 文件没有表头")
        if any(column not in reader.fieldnames for column in body.columns.values()):
            raise ValueError("列映射中包含 CSV 不存在的字段")
        categories = db.execute(select(Category).where(Category.active.is_(True))).scalars().all()
        category_by_name = {category.name.casefold(): category for category in categories}
        existing = db.execute(select(Transaction).where(Transaction.account_id == account.id,
            Transaction.deleted_at.is_(None))).scalars().all()
        fingerprints = {(row.occurred_at.isoformat(), str(row.amount), row.currency, (row.note or "").casefold(), row.kind) for row in existing}
        external_ids = {row.source_transaction_id for row in existing if row.source_transaction_id}
        staged = []
        for index, raw in enumerate(reader):
            row = {"line": index + 2, "raw": raw, "errors": [], "duplicate": False}
            try:
                kind_raw = raw.get(body.columns["type"], "").strip().casefold()
                kind = "income" if kind_raw in {"income", "in", "收入", "收", "收入/退款"} else "expense" if kind_raw in {"expense", "out", "支出", "消费", "付款", "支出/退款"} else ""
                if not kind:
                    raise ValueError("交易类型需能识别为收入或支出")
                amount = parse_amount(raw.get(body.columns["amount"], ""), scale=currency_scale(currency))
                if amount <= 0:
                    raise ValueError("金额必须大于 0")
                occurred_at = _parse_import_date(raw.get(body.columns["date"], ""))
                note = raw.get(body.columns.get("note", ""), "").strip() or None
                category_name = raw.get(body.columns.get("category", ""), "").strip()
                category = category_by_name.get(category_name.casefold()) if category_name else None
                if category_name and (not category or category.kind != kind):
                    category = None
                fingerprint = (occurred_at.isoformat(), str(amount), currency, (note or "").casefold(), kind)
                row.update({"kind": kind, "amount": str(amount), "currency": currency,
                    "occurred_at": occurred_at.isoformat(), "note": note,
                    "category_id": str(category.id) if category else None,
                    "source_transaction_id": raw.get(body.columns.get("external_id", ""), "").strip() or None})
                external_id = row["source_transaction_id"]
                row["duplicate"] = fingerprint in fingerprints or bool(external_id and external_id in external_ids)
                fingerprints.add(fingerprint)
                if external_id:
                    external_ids.add(external_id)
                if category_name and not category:
                    row["warnings"] = ["分类未匹配，将作为未分类交易"]
            except (ValueError, MoneyError) as exc:
                row["errors"].append(str(exc))
            staged.append(row)
        if not staged:
            raise ValueError("CSV 中没有数据行")
    except (csv.Error, UnicodeError, ValueError) as exc:
        raise HTTPException(422, f"CSV 解析失败：{exc}") from exc
    batch = ImportBatch(source_name=body.filename, account_id=account.id, currency=currency,
        raw_content=body.content, staged_rows=staged, status="preview")
    db.add(batch); db.flush()
    db.add(AuditEvent(entity_type="import_batch", entity_id=batch.id, action="preview_created",
        after={"filename": body.filename, "row_count": len(staged)}))
    db.commit()
    return {"data": {"batch_id": str(batch.id), "filename": batch.source_name, "status": batch.status,
        "rows": staged, "summary": {"total": len(staged), "valid": sum(not row["errors"] for row in staged),
            "duplicates": sum(row["duplicate"] for row in staged), "errors": sum(bool(row["errors"]) for row in staged)}}}


@app.get("/api/v1/imports/{batch_id}")
def get_import(batch_id: UUID, db: Session = Depends(get_db)):
    batch = db.get(ImportBatch, batch_id)
    if not batch:
        raise HTTPException(404, "Import batch not found")
    return {"data": {"batch_id": str(batch.id), "filename": batch.source_name, "status": batch.status,
        "rows": batch.staged_rows}}


@app.post("/api/v1/imports/{batch_id}/confirm")
def confirm_import(batch_id: UUID, body: ImportConfirm, db: Session = Depends(get_db)):
    batch = db.execute(select(ImportBatch).where(ImportBatch.id == batch_id).with_for_update()).scalar_one_or_none()
    if not batch:
        raise HTTPException(404, "Import batch not found")
    if batch.status == "imported":
        return {"data": {"batch_id": str(batch.id), "status": batch.status,
                          "imported": sum(bool(row.get("transaction_id")) for row in batch.staged_rows)}}
    if batch.status != "preview":
        raise HTTPException(409, "This import batch cannot be confirmed")
    selected = set(body.row_indexes) if body.row_indexes is not None else None
    account = db.get(Account, batch.account_id)
    imported = 0
    staged_rows = json.loads(json.dumps(batch.staged_rows))
    for index, row in enumerate(staged_rows):
        if selected is not None and index not in selected:
            continue
        if row["errors"] or row["duplicate"]:
            continue
        tx = Transaction(kind=row["kind"], status="posted", account_id=account.id,
            category_id=UUID(row["category_id"]) if row["category_id"] else None, amount=Decimal(row["amount"]), currency=batch.currency,
            occurred_at=datetime.fromisoformat(row["occurred_at"]), note=row["note"], source="import",
            source_transaction_id=row["source_transaction_id"], import_batch_id=batch.id)
        db.add(tx); db.flush()
        db.add(LedgerEntry(transaction_id=tx.id, account_id=account.id,
            amount=signed_flow(tx.kind, tx.amount), currency=tx.currency, posted_at=tx.occurred_at))
        row["transaction_id"] = str(tx.id)
        imported += 1
    batch.staged_rows = staged_rows
    batch.status = "imported"
    db.add(AuditEvent(entity_type="import_batch", entity_id=batch.id, action="confirmed",
        after={"imported_count": imported}))
    db.commit()
    return {"data": {"batch_id": str(batch.id), "status": batch.status, "imported": imported}}


@app.post("/api/v1/imports/{batch_id}/undo")
def undo_import(batch_id: UUID, body: TransactionReason, db: Session = Depends(get_db)):
    batch = db.execute(select(ImportBatch).where(ImportBatch.id == batch_id).with_for_update()).scalar_one_or_none()
    if not batch:
        raise HTTPException(404, "Import batch not found")
    if batch.status == "undone":
        return {"data": {"batch_id": str(batch.id), "status": batch.status}}
    if batch.status != "imported":
        raise HTTPException(409, "Only confirmed import batches can be undone")
    ids = [UUID(row["transaction_id"]) for row in batch.staged_rows if row.get("transaction_id")]
    transactions = db.execute(select(Transaction).where(Transaction.id.in_(ids)).with_for_update()).scalars().all() if ids else []
    now = datetime.now(timezone.utc)
    for tx in transactions:
        if tx.status != "posted":
            continue
        entry = db.scalar(select(LedgerEntry).where(LedgerEntry.transaction_id == tx.id).with_for_update())
        if not entry:
            raise HTTPException(409, "Imported transaction is missing its ledger entry")
        reversal = Transaction(kind="reversal", status="posted", account_id=tx.account_id,
            amount=tx.amount, currency=tx.currency, occurred_at=now, note=body.reason.strip(),
            source="import_undo", related_transaction_id=tx.id, import_batch_id=batch.id)
        db.add(reversal); db.flush()
        db.add(LedgerEntry(transaction_id=reversal.id, account_id=entry.account_id, amount=-entry.amount,
            currency=entry.currency, posted_at=now, reversal_of=entry.id))
        tx.status = "reversed"; tx.version += 1
    batch.status = "undone"
    db.add(AuditEvent(entity_type="import_batch", entity_id=batch.id, action="undone",
        after={"reason": body.reason.strip(), "transaction_count": len(transactions)}))
    db.commit()
    return {"data": {"batch_id": str(batch.id), "status": batch.status, "reversed": len(transactions)}}


def _transaction_snapshot(tx: Transaction) -> dict:
    return {"id": str(tx.id), "kind": tx.kind, "status": tx.status, "account_id": str(tx.account_id),
            "category_id": str(tx.category_id) if tx.category_id else None, "amount": str(tx.amount),
            "currency": tx.currency, "occurred_at": tx.occurred_at.isoformat(), "note": tx.note}


def _operation_key(db: Session, key: str | None, body: dict) -> tuple[str, str]:
    if not key or not key.strip():
        raise HTTPException(428, "Idempotency-Key is required")
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
    prior = db.get(IdempotencyRecord, key)
    if prior and prior.request_hash != digest:
        raise HTTPException(409, "Idempotency-Key was already used with a different request")
    return key, digest


@app.get("/api/v1/transactions/{transaction_id}/history")
def transaction_history(transaction_id: UUID, db: Session = Depends(get_db)):
    original = db.get(Transaction, transaction_id)
    if not original:
        raise HTTPException(404, "Transaction not found")
    revisions = db.execute(select(TransactionRevision).where(
        TransactionRevision.transaction_id == transaction_id).order_by(TransactionRevision.revision)).scalars().all()
    related = db.execute(select(Transaction).where(Transaction.related_transaction_id == transaction_id)
        .order_by(Transaction.recorded_at, Transaction.id)).scalars().all()
    return {"data": {"transaction_id": str(transaction_id), "current": _transaction_snapshot(original),
        "revisions": [{"revision": item.revision, "before": item.before, "after": item.after,
                       "reason": item.reason, "source": item.source, "created_at": item.created_at.isoformat()}
                      for item in revisions],
        "related_transactions": [TransactionRead.model_validate(item).model_dump(mode="json") for item in related]}}


def _reversal(db: Session, original: Transaction, reason: str, source: str, before: dict):
    old_entry = db.execute(select(LedgerEntry).where(LedgerEntry.transaction_id == original.id).with_for_update()).scalar_one_or_none()
    if not old_entry:
        raise HTTPException(409, "Original posted transaction has no ledger entry")
    now = datetime.now(timezone.utc)
    reversal = Transaction(kind="reversal", status="posted", account_id=original.account_id,
        amount=original.amount, currency=original.currency, occurred_at=now, note=reason,
        source=source, related_transaction_id=original.id)
    db.add(reversal); db.flush()
    db.add(LedgerEntry(transaction_id=reversal.id, account_id=old_entry.account_id, amount=-old_entry.amount,
        currency=old_entry.currency, posted_at=now, reversal_of=old_entry.id))
    original.status = "reversed"
    original.version += 1
    return reversal


@app.post("/api/v1/transactions/{transaction_id}/correct", status_code=201)
def correct_transaction(transaction_id: UUID, body: TransactionCorrection, db: Session = Depends(get_db),
                        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    key, digest = _operation_key(db, idempotency_key, body.model_dump(mode="json"))
    prior = db.get(IdempotencyRecord, key)
    if prior:
        replacement = db.get(Transaction, prior.transaction_id)
        reversal = db.scalar(select(Transaction).where(Transaction.related_transaction_id == transaction_id,
            Transaction.source == "correction", Transaction.kind == "reversal"))
        return {"data": {"original": str(transaction_id), "replacement": str(replacement.id),
                          "reversal": str(reversal.id) if reversal else None}}
    original = db.execute(select(Transaction).where(Transaction.id == transaction_id).with_for_update()).scalar_one_or_none()
    if not original:
        raise HTTPException(404, "Transaction not found")
    if original.kind not in {"income", "expense"} or original.status != "posted" or original.deleted_at:
        raise HTTPException(409, "Only active posted income and expense transactions can be corrected")
    account = db.get(Account, body.account_id or original.account_id)
    if not account or not account.active:
        raise HTTPException(404, "Account not found or inactive")
    if account.currency != original.currency:
        raise HTTPException(422, "Correction must use the original transaction currency")
    try:
        amount = parse_amount(body.amount, scale=currency_scale(original.currency))
        if amount <= 0:
            raise MoneyError("Amount must be greater than zero")
    except MoneyError as exc:
        raise HTTPException(422, str(exc)) from exc
    category_id = body.category_id if body.category_id is not None else original.category_id
    if category_id:
        category = db.get(Category, category_id)
        if not category or not category.active or category.kind != original.kind:
            raise HTTPException(422, "Category is missing, inactive, or has a different transaction kind")
    before = _transaction_snapshot(original)
    reversal = _reversal(db, original, body.reason.strip(), "correction", before)
    replacement = Transaction(kind=original.kind, status="posted", account_id=account.id, category_id=category_id,
        amount=amount, currency=original.currency, occurred_at=body.occurred_at or original.occurred_at,
        note=body.note if body.note is not None else original.note, source="correction", related_transaction_id=original.id)
    db.add(replacement); db.flush()
    db.add(LedgerEntry(transaction_id=replacement.id, account_id=account.id,
        amount=signed_flow(replacement.kind, amount), currency=account.currency, posted_at=replacement.occurred_at))
    db.add_all([TransactionRevision(transaction_id=original.id, revision=1, before=before,
        after={**before, "status": "reversed", "reversal_id": str(reversal.id), "replacement_id": str(replacement.id)},
        reason=body.reason.strip(), source="api"),
        AuditEvent(entity_type="transaction", entity_id=original.id, action="corrected", operation_id=uuid4(),
            before=before, after={"reversal_id": str(reversal.id), "replacement": _transaction_snapshot(replacement)}),
        IdempotencyRecord(key=key, request_hash=digest, transaction_id=replacement.id)])
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        prior = db.get(IdempotencyRecord, key)
        if prior and prior.request_hash == digest:
            replacement = db.get(Transaction, prior.transaction_id)
            reversal = db.scalar(select(Transaction).where(Transaction.related_transaction_id == transaction_id,
                Transaction.source == "correction", Transaction.kind == "reversal"))
            return {"data": {"original": str(transaction_id), "replacement": str(replacement.id),
                              "reversal": str(reversal.id) if reversal else None}}
        raise
    return {"data": {"original": str(original.id), "replacement": str(replacement.id), "reversal": str(reversal.id)}}


@app.post("/api/v1/transactions/{transaction_id}/reverse", status_code=201)
def reverse_transaction(transaction_id: UUID, body: TransactionReason, db: Session = Depends(get_db),
                        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    key, digest = _operation_key(db, idempotency_key, body.model_dump(mode="json"))
    prior = db.get(IdempotencyRecord, key)
    if prior:
        return {"data": {"transaction_id": str(transaction_id), "reversal_id": str(prior.transaction_id)}}
    original = db.execute(select(Transaction).where(Transaction.id == transaction_id).with_for_update()).scalar_one_or_none()
    if not original:
        raise HTTPException(404, "Transaction not found")
    if original.kind not in {"income", "expense"} or original.status != "posted" or original.deleted_at:
        raise HTTPException(409, "Only active posted income and expense transactions can be reversed")
    before = _transaction_snapshot(original)
    reversal = _reversal(db, original, body.reason.strip(), "reversal", before)
    db.add_all([TransactionRevision(transaction_id=original.id, revision=1, before=before,
        after={**before, "status": "reversed", "reversal_id": str(reversal.id)},
        reason=body.reason.strip(), source="api"),
        AuditEvent(entity_type="transaction", entity_id=original.id, action="reversed", operation_id=uuid4(),
            before=before, after={"status": "reversed", "reversal_id": str(reversal.id)}),
        IdempotencyRecord(key=key, request_hash=digest, transaction_id=reversal.id)])
    db.commit()
    return {"data": {"transaction_id": str(original.id), "reversal_id": str(reversal.id)}}


@app.post("/api/v1/transactions/{transaction_id}/restore", status_code=201)
def restore_transaction(transaction_id: UUID, body: TransactionReason, db: Session = Depends(get_db),
                        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    key, digest = _operation_key(db, idempotency_key, body.model_dump(mode="json"))
    prior = db.get(IdempotencyRecord, key)
    if prior:
        return {"data": {"original": str(transaction_id), "restored": str(prior.transaction_id)}}
    original = db.execute(select(Transaction).where(Transaction.id == transaction_id).with_for_update()).scalar_one_or_none()
    if not original:
        raise HTTPException(404, "Transaction not found")
    if original.kind not in {"income", "expense"} or original.status != "reversed":
        raise HTTPException(409, "Only reversed income and expense transactions can be restored")
    correction_reversal = db.scalar(select(func.count()).select_from(Transaction).where(
        Transaction.related_transaction_id == original.id, Transaction.kind == "reversal",
        Transaction.source == "correction"))
    if correction_reversal:
        raise HTTPException(409, "This transaction was replaced by a correction; reverse the replacement before restoring the original")
    already_restored = db.scalar(select(func.count()).select_from(Transaction).where(
        Transaction.related_transaction_id == original.id, Transaction.source == "restore"))
    if already_restored:
        raise HTTPException(409, "This transaction has already been restored")
    account = db.get(Account, original.account_id)
    if not account or not account.active:
        raise HTTPException(409, "Original account is unavailable")
    restored = Transaction(kind=original.kind, status="posted", account_id=original.account_id,
        category_id=original.category_id, amount=original.amount, currency=original.currency,
        occurred_at=original.occurred_at, note=original.note, source="restore", related_transaction_id=original.id)
    db.add(restored); db.flush()
    db.add_all([LedgerEntry(transaction_id=restored.id, account_id=account.id,
        amount=signed_flow(restored.kind, restored.amount), currency=account.currency, posted_at=restored.occurred_at),
        AuditEvent(entity_type="transaction", entity_id=original.id, action="restored_as_new_transaction",
            operation_id=uuid4(), after={"restored_transaction_id": str(restored.id), "reason": body.reason.strip()}),
        IdempotencyRecord(key=key, request_hash=digest, transaction_id=restored.id)])
    db.commit()
    return {"data": {"original": str(original.id), "restored": str(restored.id)}}


@app.post("/api/v1/accounts/{account_id}/reconciliations", status_code=201)
def reconcile_account(account_id: UUID, body: ReconciliationCreate, db: Session = Depends(get_db)):
    account = db.get(Account, account_id)
    if not account or not account.active:
        raise HTTPException(404, "Account not found or inactive")
    try:
        actual = parse_amount(body.actual_balance, scale=currency_scale(account.currency))
    except MoneyError as exc:
        raise HTTPException(422, str(exc)) from exc
    current = db.scalar(select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
        LedgerEntry.account_id == account.id)) or Decimal(0)
    difference = actual - Decimal(current)
    if difference == 0:
        return {"data": {"account_id": str(account.id), "system_balance": str(current),
                         "actual_balance": str(actual), "difference": "0", "adjustment_id": None}}
    now = datetime.now(timezone.utc)
    adjustment = Transaction(kind="adjustment", status="posted", account_id=account.id,
        amount=abs(difference), currency=account.currency, occurred_at=now, source="reconciliation",
        note=body.reason.strip())
    db.add(adjustment); db.flush()
    db.add_all([LedgerEntry(transaction_id=adjustment.id, account_id=account.id, amount=difference,
                            currency=account.currency, posted_at=now),
                AuditEvent(entity_type="account", entity_id=account.id, action="reconciled",
                           before={"system_balance": str(current)},
                           after={"actual_balance": str(actual), "difference": str(difference),
                                  "reason": body.reason.strip(), "adjustment_id": str(adjustment.id)})])
    db.commit()
    return {"data": {"account_id": str(account.id), "system_balance": str(current),
                     "actual_balance": str(actual), "difference": str(difference),
                     "adjustment_id": str(adjustment.id)}}


@app.get("/api/v1/dashboard")
def dashboard(db: Session = Depends(get_db)):
    # Dashboard intentionally reports only account coverage until debt/investment models exist.
    assets = db.execute(select(Account).where(Account.include_in_assets.is_(True), Account.active.is_(True))).scalars().all()
    totals: dict[str, Decimal] = {}
    for account in assets:
        balance = db.scalar(select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
            LedgerEntry.account_id == account.id)) or Decimal(0)
        totals[account.currency] = totals.get(account.currency, Decimal(0)) + Decimal(balance)
    local_now = datetime.now(ZoneInfo(settings.app_timezone))
    month_start = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if month_start.month == 12:
        next_month = month_start.replace(year=month_start.year + 1, month=1)
    else:
        next_month = month_start.replace(month=month_start.month + 1)
    start_utc = month_start.astimezone(timezone.utc)
    end_utc = next_month.astimezone(timezone.utc)
    month_rows = db.execute(select(Transaction).where(
        Transaction.status == "posted", Transaction.deleted_at.is_(None),
        Transaction.occurred_at >= start_utc, Transaction.occurred_at < end_utc,
        Transaction.kind.in_(["income", "expense", "refund"]))).scalars().all()
    monthly: dict[str, dict[str, Decimal]] = {}
    for row in month_rows:
        item = monthly.setdefault(row.currency, {"income": Decimal(0), "expense": Decimal(0), "refund": Decimal(0)})
        item[row.kind] += Decimal(row.amount)
    monthly_result = {}
    for currency, item in monthly.items():
        net_expense = item["expense"] - item["refund"]
        monthly_result[currency] = {"income": str(item["income"]), "expense": str(item["expense"]),
            "refund": str(item["refund"]), "net_expense": str(net_expense),
            "surplus": str(item["income"] - net_expense)}
    pending_count = db.scalar(select(func.count()).select_from(Transaction).where(
        Transaction.status == "pending", Transaction.deleted_at.is_(None))) or 0
    return {"data": {"as_of": datetime.now(timezone.utc).isoformat(), "coverage": "managed_accounts_only",
                      "asset_balances_by_currency": {key: str(value) for key, value in totals.items()},
                      "period": {"start": start_utc.isoformat(), "end": end_utc.isoformat(), "timezone": settings.app_timezone},
                      "monthly": monthly_result, "pending_transactions": pending_count,
                      "liabilities": None, "net_worth": None,
                      "definition": "Only posted ledger entries in active accounts marked to include in assets.",
                      "monthly_definition": "Based on occurrence time in configured timezone; transfers are excluded; refunds reduce expenses; pending records are excluded."}}


from fastapi.staticfiles import StaticFiles
from pathlib import Path

static_dir = Path(__file__).resolve().parents[1] / "static"
if static_dir.exists():
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="web")


@app.on_event("startup")
async def enforce_production_secret():
    if settings.app_env.lower() == "production" and (
        len(settings.app_secret) < 32 or settings.app_secret == "replace-with-a-long-random-secret"
    ):
        raise RuntimeError("APP_SECRET must be a unique value with at least 32 characters in production")
