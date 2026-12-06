from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN


class MoneyError(ValueError):
    pass


_CURRENCY_SCALE = {"JPY": 0, "KRW": 0, "KWD": 3, "BHD": 3, "OMR": 3, "TND": 3}


def currency_scale(currency: str) -> int:
    return _CURRENCY_SCALE.get(currency.upper(), 2)


def parse_amount(value: str | Decimal, *, scale: int = 2) -> Decimal:
    """Parse and quantize an amount without binary floating-point conversion."""
    if isinstance(value, float):
        raise MoneyError("Floating-point amounts are not accepted")
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise MoneyError("Invalid decimal amount") from exc
    if not amount.is_finite():
        raise MoneyError("Amount must be finite")
    quantum = Decimal(1).scaleb(-scale)
    rounded = amount.quantize(quantum, rounding=ROUND_HALF_EVEN)
    if rounded != amount:
        raise MoneyError(f"Amount has more than {scale} decimal places")
    return rounded


def signed_flow(kind: str, amount: Decimal) -> Decimal:
    """Balance delta for a single-account cash flow; transfers are handled as pairs."""
    if amount <= 0:
        raise MoneyError("Amount must be greater than zero")
    if kind == "income":
        return amount
    if kind in {"expense", "refund_out"}:
        return -amount
    if kind == "refund":
        return amount
    if kind == "adjustment":
        return amount
    raise MoneyError(f"Unsupported single-account transaction kind: {kind}")
