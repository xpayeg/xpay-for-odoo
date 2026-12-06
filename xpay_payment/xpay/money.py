"""Decimal-only conversions between Odoo's presentation amounts and XPay's
integer minor units.

All arithmetic goes through `decimal.Decimal` — a float silently corrupts
piasters (0.1 + 0.2 territory), and a hardcoded 2-decimal assumption breaks
the 3-decimal currencies (KWD, JOD, OMR, BHD, LYD, IQD, TND) and the
0-decimal ones (JPY, KRW, ...) alike.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# Minor-unit exponents for currencies that are not 2 decimals. Everything
# else defaults to 2 (see `decimals`).
DECIMALS: dict[str, int] = {
    # 0-decimal ISO 4217 currencies.
    "BIF": 0,
    "CLP": 0,
    "DJF": 0,
    "GNF": 0,
    "ISK": 0,
    "JPY": 0,
    "KMF": 0,
    "KRW": 0,
    "MGA": 0,
    "PYG": 0,
    "RWF": 0,
    "UGX": 0,
    "UYI": 0,
    "VND": 0,
    "VUV": 0,
    "XAF": 0,
    "XOF": 0,
    "XPF": 0,
    # 3-decimal ISO 4217 currencies.
    "BHD": 3,
    "IQD": 3,
    "JOD": 3,
    "KWD": 3,
    "LYD": 3,
    "OMR": 3,
    "TND": 3,
    # 4-decimal ISO 4217 currencies.
    "CLF": 4,
    "UYW": 4,
}

_PLAIN_DECIMAL = re.compile(r"^-?\d*(\.\d+)?$")


def decimals(currency: str) -> int:
    """The minor-unit exponent for `currency`, defaulting to 2."""
    return DECIMALS.get(currency.upper(), 2)


_WHOLE_NUMBER = re.compile(r"^\s*[+-]?\d+(?:\.0+)?\s*$")


def parse_minor(value: object) -> int | None:
    """An integer minor amount out of what the platform sends: an int, or
    the same number serialised as text (`POST /refunds` answers with the
    amount as a string while `GET /refunds/{id}` answers with a number).
    Never a bool, a fraction, or anything else: `None` then, and the
    caller treats it as "no usable amount"."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str) and _WHOLE_NUMBER.match(value):
        return int(Decimal(value.strip()))
    return None


def to_minor(amount: str | Decimal | int, currency: str) -> int:
    """Convert a presentment amount to integer minor units.

    Exact quantization: `ROUND_HALF_UP` on the currency's own exponent — the
    canonical trap is `'1.005'` EGP, which must become `101`, not `100`.
    Floats are refused outright (a float has already lost precision before
    it reaches here); a string that is not a plain decimal number (thousands
    separators, scientific notation, ...) is refused the same way, since a
    malformed total must never silently reach the API as a real amount.
    """
    if isinstance(amount, (bool, float)):
        raise TypeError("Amount must be a str, Decimal, or int, never a float")

    if isinstance(amount, str):
        text = amount.strip()
        if text in ("", "-") or not _PLAIN_DECIMAL.match(text):
            raise TypeError(f"Amount is not a plain decimal number: {amount!r}")
        value = Decimal(text)
    elif isinstance(amount, Decimal):
        value = amount
    elif isinstance(amount, int):
        value = Decimal(amount)
    else:
        raise TypeError(f"Amount must be a str, Decimal, or int, got {type(amount).__name__}")

    exponent = decimals(currency)
    try:
        quantized = value.quantize(Decimal(1).scaleb(-exponent), rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise TypeError(f"Amount is not a valid decimal number: {amount!r}") from exc
    return int(quantized.scaleb(exponent))


def from_minor(minor: int, currency: str) -> Decimal:
    """Integer minor units back to a `Decimal` amount."""
    exponent = decimals(currency)
    return (Decimal(minor) / (Decimal(10) ** exponent)).quantize(Decimal(1).scaleb(-exponent))


def to_odoo_amount(minor: int, currency: str) -> float:
    """Integer minor units to the float Odoo's Monetary fields take. The one
    place the integration turns money into a float, and it is the last step
    before the value is handed to Odoo."""
    return float(from_minor(minor, currency))


def session_price(session: dict) -> tuple[int, str]:
    """What a checkout session is priced at: `(amount_minor, currency)`.

    Every amount on a session is in its price currency, the currency the
    order was placed in. When the card is charged in another currency,
    `presentmentDetails` says what it is charged; that figure is never the
    order's, so it is not read here.

    Reads `amountSubtotal`, never `amountTotal`: `amountTotal` adds the
    platform fee and collected VAT on fee/VAT-passthrough accounts, so it is
    not the figure that corresponds to what the shopper was shown.

    Raises `ValueError` when the session does not state both fields: an
    absent amount must never silently pass as zero.
    """
    amount = session.get("amountSubtotal")
    currency = session.get("currency")
    if (
        isinstance(amount, int)
        and not isinstance(amount, bool)
        and isinstance(currency, str)
        and currency
    ):
        return amount, currency.upper()

    raise ValueError("Session carries no usable amountSubtotal/currency pair")


def account_currencies(account: dict) -> list[dict]:
    """The `supportedCurrencies` rows of a `GET /account` body this module
    can charge in: each a dict with a string `code`, minus any whose
    `decimals` disagree with `decimals()`. Every amount is converted with
    this module's own table, so a currency XPay states with other decimals
    would be charged ten or a hundred times off; it is treated as not
    offered at all. A row that states no decimals is taken as agreeing."""
    rows = account.get("supportedCurrencies") if isinstance(account, dict) else None
    return [
        row
        for row in rows or []
        if isinstance(row, dict)
        and isinstance(row.get("code"), str)
        and row["code"]
        and not _decimals_disagree(row)
    ]


def refused_currencies(account: dict) -> list[str]:
    """The uppercase codes `account_currencies` leaves out because XPay
    states their decimals differently from this module, for a log line."""
    rows = account.get("supportedCurrencies") if isinstance(account, dict) else None
    return sorted(
        {
            row["code"].upper()
            for row in rows or []
            if isinstance(row, dict)
            and isinstance(row.get("code"), str)
            and row["code"]
            and _decimals_disagree(row)
        }
    )


def _decimals_disagree(row: dict) -> bool:
    stated = row.get("decimals")
    if isinstance(stated, bool) or not isinstance(stated, (int, float)):
        return False
    return stated != decimals(row["code"])
