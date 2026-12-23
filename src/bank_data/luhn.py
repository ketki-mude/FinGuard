"""Check-digit helpers: Luhn (card numbers) and ABA (US routing numbers)."""

from __future__ import annotations


def _digits(number: str) -> list[int]:
    if not number.isdigit():
        raise ValueError(f"expected only digits, got {number!r}")
    return [int(c) for c in number]


def luhn_check_digit(partial: str) -> int:
    """Return the digit that makes `partial + digit` Luhn-valid."""
    total = 0
    # Walking right-to-left over the partial number, the first digit is doubled
    # because the (missing) check digit will occupy the rightmost position.
    for i, d in enumerate(reversed(_digits(partial))):
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return (10 - total % 10) % 10


def is_luhn_valid(number: str) -> bool:
    if len(number) < 2 or not number.isdigit():
        return False
    return luhn_check_digit(number[:-1]) == int(number[-1])


def aba_check_digit(first_eight: str) -> int:
    """ABA routing number check digit (weights 3, 7, 1)."""
    d = _digits(first_eight)
    if len(d) != 8:
        raise ValueError("ABA prefix must be 8 digits")
    total = 3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5])
    return (10 - total % 10) % 10


def is_aba_valid(number: str) -> bool:
    if len(number) != 9 or not number.isdigit():
        return False
    return aba_check_digit(number[:8]) == int(number[8])
