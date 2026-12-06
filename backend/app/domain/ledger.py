from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID, uuid4

from .money import parse_amount


@dataclass(frozen=True)
class Entry:
    account_id: UUID
    amount: Decimal
    currency: str
    transaction_id: UUID
    transfer_id: UUID | None = None


def transfer_entries(
    source_account: UUID,
    destination_account: UUID,
    source_amount: str,
    destination_amount: str,
    source_currency: str,
    destination_currency: str,
    *,
    transfer_id: UUID | None = None,
    source_scale: int = 2,
    destination_scale: int = 2,
) -> tuple[Entry, Entry]:
    if source_account == destination_account:
        raise ValueError("Transfer accounts must be different")
    outgoing = parse_amount(source_amount, scale=source_scale)
    incoming = parse_amount(destination_amount, scale=destination_scale)
    if outgoing <= 0 or incoming <= 0:
        raise ValueError("Transfer amounts must be greater than zero")
    group = transfer_id or uuid4()
    return (
        Entry(source_account, -outgoing, source_currency, uuid4(), group),
        Entry(destination_account, incoming, destination_currency, uuid4(), group),
    )


def refund_total(refunds: list[str], *, currency_scale: int = 2) -> Decimal:
    total = sum((parse_amount(item, scale=currency_scale) for item in refunds), Decimal(0))
    return total.quantize(Decimal(1).scaleb(-currency_scale))
