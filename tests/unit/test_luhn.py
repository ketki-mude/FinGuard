from __future__ import annotations

import pytest

from bank_data.luhn import aba_check_digit, is_aba_valid, is_luhn_valid, luhn_check_digit


@pytest.mark.parametrize(
    "pan",
    [
        "4111111111111111",
        "4242424242424242",
        "5555555555554444",
        "378282246310005",
        "6011111111111117",
    ],
)
def test_known_test_cards_are_luhn_valid(pan: str) -> None:
    assert is_luhn_valid(pan)
    assert luhn_check_digit(pan[:-1]) == int(pan[-1])


@pytest.mark.parametrize("bad", ["4111111111111112", "", "4", "4111-1111-1111-1111", "abcd"])
def test_invalid_numbers_rejected(bad: str) -> None:
    assert not is_luhn_valid(bad)


def test_aba_check_digit() -> None:
    # 011000015 is the textbook ABA checksum example.
    assert aba_check_digit("01100001") == 5
    assert is_aba_valid("011000015")
    assert not is_aba_valid("011000016")
    assert not is_aba_valid("12345")
