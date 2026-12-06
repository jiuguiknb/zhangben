from decimal import Decimal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db, settings
from app.main import app


@pytest.fixture
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def override_db():
        with TestingSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as test_client:
        test_client.headers.update({"Authorization": f"Bearer {settings.app_secret}"})
        yield test_client
    app.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


def create_account(client: TestClient, name: str, initial: str = "0") -> str:
    response = client.post("/api/v1/accounts", json={"name": name, "account_type": "bank",
        "currency": "CNY", "initial_balance": initial})
    assert response.status_code == 201, response.text
    return response.json()["data"]["id"]


def balance(client: TestClient, account_id: str) -> Decimal:
    rows = client.get("/api/v1/accounts").json()["data"]
    return Decimal(next(row["balance"] for row in rows if row["id"] == account_id))


def test_correction_reversal_restore_preserve_auditable_ledger(client: TestClient):
    account_id = create_account(client, "日常账户", "100.00")
    created = client.post("/api/v1/transactions", headers={"Idempotency-Key": "expense-1"}, json={
        "kind": "expense", "account_id": account_id, "amount": "20.00", "occurred_at": "2026-12-01T12:00:00Z"})
    assert created.status_code == 201, created.text
    original_id = created.json()["data"]["id"]
    assert balance(client, account_id) == Decimal("80.00")

    corrected = client.post(f"/api/v1/transactions/{original_id}/correct",
        headers={"Idempotency-Key": "correct-1"}, json={"reason": "商户小票为 12 元", "amount": "12.00"})
    assert corrected.status_code == 201, corrected.text
    data = corrected.json()["data"]
    assert balance(client, account_id) == Decimal("88.00")
    history = client.get(f"/api/v1/transactions/{original_id}/history").json()["data"]
    assert Decimal(history["current"]["amount"]) == Decimal("20.00")
    assert history["current"]["status"] == "reversed"
    assert len(history["revisions"]) == 1
    assert len(history["related_transactions"]) == 2
    replay = client.post(f"/api/v1/transactions/{original_id}/correct",
        headers={"Idempotency-Key": "correct-1"}, json={"reason": "商户小票为 12 元", "amount": "12.00"})
    assert replay.json()["data"]["replacement"] == data["replacement"]

    reversed_response = client.post(f"/api/v1/transactions/{data['replacement']}/reverse",
        headers={"Idempotency-Key": "reverse-1"}, json={"reason": "撤销错误记录"})
    assert reversed_response.status_code == 201, reversed_response.text
    assert balance(client, account_id) == Decimal("100.00")
    restored = client.post(f"/api/v1/transactions/{data['replacement']}/restore",
        headers={"Idempotency-Key": "restore-1"}, json={"reason": "恢复该支出"})
    assert restored.status_code == 201, restored.text
    assert balance(client, account_id) == Decimal("88.00")


def test_csv_import_preview_confirm_and_undo(client: TestClient):
    account_id = create_account(client, "导入账户", "50.00")
    csv_content = "日期,金额,收支,备注,交易号\n2026-12-02,10.50,支出,午餐,txn-1\n2026-12-02,10.50,支出,午餐,txn-1\n"
    preview = client.post("/api/v1/imports/preview", json={"filename": "statement.csv", "content": csv_content,
        "account_id": account_id, "columns": {"date": "日期", "amount": "金额", "type": "收支",
            "note": "备注", "external_id": "交易号"}})
    assert preview.status_code == 201, preview.text
    preview_data = preview.json()["data"]
    assert preview_data["summary"] == {"total": 2, "valid": 2, "duplicates": 1, "errors": 0}
    batch_id = preview_data["batch_id"]
    confirmed = client.post(f"/api/v1/imports/{batch_id}/confirm", json={})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["data"]["imported"] == 1
    assert balance(client, account_id) == Decimal("39.50")
    replay = client.post(f"/api/v1/imports/{batch_id}/confirm", json={})
    assert replay.json()["data"]["imported"] == 1
    undone = client.post(f"/api/v1/imports/{batch_id}/undo", json={"reason": "误导入"})
    assert undone.status_code == 200, undone.text
    assert balance(client, account_id) == Decimal("50.00")


def test_transfer_reverse_and_restore_is_atomic_pair(client: TestClient):
    source = create_account(client, "转出", "100.00")
    destination = create_account(client, "转入", "0.00")
    response = client.post("/api/v1/transfers", headers={"Idempotency-Key": "transfer-1"}, json={
        "source_account_id": source, "destination_account_id": destination,
        "source_amount": "25.00", "destination_amount": "25.00", "occurred_at": "2026-12-03T12:00:00Z"})
    assert response.status_code == 201, response.text
    transfer_id = response.json()["data"]["transfer_id"]
    assert balance(client, source) == Decimal("75.00")
    assert balance(client, destination) == Decimal("25.00")
    reversed_response = client.post(f"/api/v1/transfers/{transfer_id}/reverse",
        headers={"Idempotency-Key": "transfer-reverse-1"}, json={"reason": "转错账户"})
    assert reversed_response.status_code == 201, reversed_response.text
    assert balance(client, source) == Decimal("100.00")
    assert balance(client, destination) == Decimal("0.00")
    restored = client.post(f"/api/v1/transfers/{transfer_id}/restore",
        headers={"Idempotency-Key": "transfer-restore-1"}, json={"reason": "重新执行转账"})
    assert restored.status_code == 201, restored.text
    assert balance(client, source) == Decimal("75.00")
    assert balance(client, destination) == Decimal("25.00")
