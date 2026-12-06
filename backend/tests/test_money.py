from decimal import Decimal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from app.domain.money import MoneyError, currency_scale, parse_amount, signed_flow
from app.domain.ledger import transfer_entries
from uuid import uuid4


def test_decimal_amount_does_not_use_float():
    assert parse_amount("10.25") == Decimal("10.25")
    with pytest.raises(MoneyError):
        parse_amount(0.1)  # type: ignore[arg-type]


def test_rejects_excess_scale_and_non_positive():
    with pytest.raises(MoneyError):
        parse_amount("1.001")
    with pytest.raises(MoneyError):
        signed_flow("expense", Decimal("0"))


def test_currency_minor_unit_scales():
    assert currency_scale("CNY") == 2
    assert currency_scale("JPY") == 0
    assert currency_scale("KWD") == 3
    assert parse_amount("1200", scale=currency_scale("JPY")) == Decimal("1200")
    with pytest.raises(MoneyError):
        parse_amount("1200.50", scale=currency_scale("JPY"))


def test_income_expense_and_refund_flows():
    assert signed_flow("income", Decimal("5.00")) == Decimal("5.00")
    assert signed_flow("expense", Decimal("5.00")) == Decimal("-5.00")
    assert signed_flow("refund", Decimal("2.00")) == Decimal("2.00")


def test_transfer_creates_balanced_pair_and_rejects_same_account():
    source, destination = uuid4(), uuid4()
    out, incoming = transfer_entries(source, destination, "100.00", "100.00", "CNY", "CNY")
    assert out.amount == Decimal("-100.00")
    assert incoming.amount == Decimal("100.00")
    assert out.transfer_id == incoming.transfer_id
    assert out.amount + incoming.amount == Decimal("0.00")
    with pytest.raises(ValueError):
        transfer_entries(source, source, "1.00", "1.00", "CNY", "CNY")


def test_cross_currency_transfer_preserves_each_actual_amount():
    outgoing, incoming = transfer_entries(
        uuid4(), uuid4(), "100.00", "15000", "USD", "JPY",
        source_scale=2, destination_scale=0,
    )
    assert outgoing.amount == Decimal("-100.00")
    assert incoming.amount == Decimal("15000")
    assert outgoing.transfer_id == incoming.transfer_id
