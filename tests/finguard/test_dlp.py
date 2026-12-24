"""D7 DLP: recognizers, masking, JSON/log redaction, and bypass attempts."""

from __future__ import annotations

import base64
import logging

import pytest

from finguard.dlp import ALL_MASK, Dlp, RedactingFilter, classify_digits, mask
from finguard.policy import Action, Entity

PAN = "4111111111111111"  # Visa test number, Luhn-valid
PAN_AMEX = "378282246310005"  # Amex test number
SSN = "912-34-5678"
ROUTING = "021000021"  # ABA-valid test routing number
ACCOUNT = "123456789012"
RESPONSES: dict[Entity, Action] = {
    "PAN": "mask",
    "SSN": "mask",
    "ACCOUNT_NUMBER": "mask",
    "ROUTING_NUMBER": "allow",
}

dlp = Dlp()


def entities(text: str) -> list[str]:
    return [f.entity for f in dlp.scan(text)]


@pytest.mark.parametrize(
    "text",
    [
        f"card {PAN}",
        "card 4111 1111 1111 1111",
        "card 4111-1111-1111-1111",
        "card " + "".join(chr(0xFF10 + int(d)) for d in PAN),  # full-width digits
        "card 4111\u200b1111\u200b1111\u200b1111",  # zero-width spaces between groups
        f"amex {PAN_AMEX}",
        "four one one one one one one one one one one one one one one one",  # spelled out
        "card " + base64.b64encode(PAN.encode()).decode(),
        "card " + base64.b64encode(f"number: {PAN}".encode()).decode(),
    ],
)
def test_pan_found_through_bypasses(text: str) -> None:
    assert entities(text) == ["PAN"]
    out = dlp.redact(text, RESPONSES)
    assert out.counts == {"PAN": 1}
    assert "1111 1111 1111" not in out.text and PAN not in out.text and PAN_AMEX not in out.text
    assert "**** **** **** " in out.text


def test_adjacent_numbers_are_found_separately() -> None:
    text = f"{PAN} {SSN} {ACCOUNT}"
    assert entities(text) == ["PAN", "SSN", "ACCOUNT_NUMBER"]
    assert dlp.redact(text, RESPONSES).text == "**** **** **** 1111 ***-**-5678 ********9012"


def test_pan_glued_to_letters_is_still_found() -> None:
    assert entities(f"X{PAN}Y") == ["PAN"]
    assert entities(f"pan:{PAN}.") == ["PAN"]


def test_digits_inside_hashes_and_ids_are_not_findings() -> None:
    digest = "sha256:9f2c" + PAN + "ab17e0" + "c" * 40
    assert dlp.scan(digest) == []
    assert dlp.scan("req_4f0a" + "912345678" + "bc19ffe2") == []


def test_luhn_invalid_sixteen_digits_is_not_a_pan() -> None:
    assert classify_digits("4111111111111112", "4111111111111112") == "ACCOUNT_NUMBER"


@pytest.mark.parametrize("text", [f"ssn {SSN}", "ssn 912 34 5678", "SSN: 912345678"])
def test_ssn_formats(text: str) -> None:
    assert entities(text) == ["SSN"]
    assert dlp.redact(text, RESPONSES).text.endswith("***-**-5678")


def test_routing_number_is_recognized_but_allowed_by_policy() -> None:
    text = f"routing {ROUTING}"
    assert entities(text) == ["ROUTING_NUMBER"]
    assert dlp.redact(text, RESPONSES).text == text


def test_nine_digits_near_ssn_context_are_an_ssn_even_if_aba_valid() -> None:
    assert entities(f"social security number {ROUTING}") == ["SSN"]


def test_account_number_masked_to_last_four() -> None:
    out = dlp.redact(f"account {ACCOUNT}", RESPONSES)
    assert out.text == "account ********9012"


@pytest.mark.parametrize(
    "text",
    [
        "Your balance is $12,145.04 as of 2026-12-23.",
        "Call (212) 555-0142 or 212-555-0142.",
        "Report a stolen card at 1-800-555-0199 at any time.",
        "Transaction TXN-1234 on account ACC-12 for customer CUS-1001.",
        "Reference 20261223, amount 1234.56",
        "Card ending 1111.",
    ],
)
def test_ordinary_numbers_are_left_alone(text: str) -> None:
    assert dlp.scan(text) == []
    assert dlp.redact(text, RESPONSES).text == text


def test_masked_values_do_not_rematch() -> None:
    masked = dlp.redact(f"{PAN} {SSN} {ACCOUNT}", RESPONSES).text
    assert dlp.scan(masked) == []


def test_block_action_replaces_and_reports() -> None:
    out = dlp.redact(f"pan {PAN}", {"PAN": "block"})
    assert out.text == "pan [REDACTED PAN]" and out.blocked == {"PAN"}


def test_redact_json_walks_nested_values() -> None:
    value, counts = dlp.redact_json(
        {"card": {"pan": PAN, "last4": "1111"}, "notes": [f"ssn {SSN}"], "n": 5}, ALL_MASK
    )
    assert value == {
        "card": {"pan": "**** **** **** 1111", "last4": "1111"},
        "notes": ["ssn ***-**-5678"],
        "n": 5,
    }
    assert counts == {"PAN": 1, "SSN": 1}


def test_mask_formats() -> None:
    assert mask("PAN", "4242") == "**** **** **** 4242"
    assert mask("SSN", "1234") == "***-**-1234"
    assert mask("ACCOUNT_NUMBER", "9012") == "********9012"


def test_redacting_log_filter_masks_message_args_and_extras() -> None:
    record = logging.makeLogRecord(
        {
            "msg": "card %s",
            "args": (PAN,),
            "user_message": f"my ssn is {SSN}",
            "payload": {"pan": PAN},
        }
    )
    assert RedactingFilter(Dlp()).filter(record) is True
    assert record.getMessage() == "card **** **** **** 1111"
    assert vars(record)["user_message"] == "my ssn is ***-**-5678"
    assert vars(record)["payload"] == {"pan": "**** **** **** 1111"}
