"""D9: hash-chained audit log, tamper detection, PII-free records, concurrent writers."""

from __future__ import annotations

import itertools
import json
import threading
from pathlib import Path

import pytest

from finguard import audit as audit_mod
from finguard.audit import GENESIS_HASH, Actor, AuditLog, record_hash, verify

ACTOR = Actor("cus-1001", "customer", "CUS-1001")


def filled(path: Path, n: int = 5) -> AuditLog:
    log = AuditLog(path)
    for i in range(n):
        log.append("tool.call", decision="allow", actor=ACTOR, tool="get_accounts", detail={"i": i})
    return log


def lines(path: Path) -> list[str]:
    return path.read_text().splitlines()


def test_chain_links_and_verifies(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    filled(path)
    records = [json.loads(line) for line in lines(path)]
    assert records[0]["prev_hash"] == GENESIS_HASH and records[0]["seq"] == 0
    for prev, cur in itertools.pairwise(records):
        assert cur["prev_hash"] == prev["hash"] and cur["seq"] == prev["seq"] + 1
    assert all(r["hash"] == record_hash(r) for r in records)
    report = verify(path)
    assert report.ok and report.records == 5 and report.head_hash == records[-1]["hash"]


def _rewrite(path: Path, new_lines: list[str]) -> None:
    path.write_text("\n".join(new_lines) + "\n")


def test_edited_record_is_detected(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    filled(path)
    rows = lines(path)
    rec = json.loads(rows[2])
    rec["decision"] = "block"  # tamper without fixing the hash
    rows[2] = json.dumps(rec)
    _rewrite(path, rows)
    report = verify(path)
    assert not report.ok and report.line == 3 and "hash" in (report.error or "")


def test_edited_record_with_recomputed_hash_breaks_the_next_link(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    filled(path)
    rows = lines(path)
    rec = json.loads(rows[1])
    rec["detail"] = {"i": 999}
    rec["hash"] = record_hash(rec)  # a careful attacker re-hashes the edited record...
    rows[1] = json.dumps(rec)
    _rewrite(path, rows)
    report = verify(path)  # ...but the following record still points at the old hash
    assert not report.ok and report.line == 3 and report.error == "prev_hash does not match"


@pytest.mark.parametrize("mutation", ["delete", "reorder", "insert"])
def test_deleted_reordered_or_inserted_records_are_detected(tmp_path: Path, mutation: str) -> None:
    path = tmp_path / "audit.jsonl"
    filled(path)
    rows = lines(path)
    if mutation == "delete":
        del rows[2]
    elif mutation == "reorder":
        rows[1], rows[2] = rows[2], rows[1]
    else:
        rows.insert(2, rows[1])
    _rewrite(path, rows)
    assert not verify(path).ok


def test_truncated_tail_is_only_detectable_against_an_anchored_head(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    filled(path)
    anchored = verify(path).head_hash
    _rewrite(path, lines(path)[:-1])
    report = verify(path)
    assert report.ok  # documented limitation: the file alone cannot show a cut-off tail
    assert report.head_hash != anchored  # but comparing with the recorded head does


def test_sensitive_values_are_masked_before_hashing(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    log.append("tool.blocked", decision="block", control_id="D8", detail={
        "arguments": {"body": "card 4111 1111 1111 1111, ssn 912-34-5678"}
    })  # fmt: skip
    raw = path.read_text()
    assert "4111 1111 1111 1111" not in raw and "912-34-5678" not in raw
    assert "**** **** **** 1111" in raw and "***-**-5678" in raw
    assert verify(path, check_pii=True).ok


def test_check_pii_flags_raw_values_written_by_someone_else(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    log.append("x")
    rec = {**json.loads(lines(path)[0]), "seq": 1, "detail": {"pan": "4111111111111111"}}
    rec["prev_hash"] = json.loads(lines(path)[0])["hash"]
    rec["hash"] = record_hash(rec)
    with path.open("a") as fh:
        fh.write(json.dumps(rec) + "\n")
    assert verify(path).ok
    report = verify(path, check_pii=True)
    assert not report.ok and report.pii_findings == 1


def test_concurrent_writers_keep_one_valid_chain(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    writers = [AuditLog(path), AuditLog(path)]  # two instances, like the API and the proxy

    def write(log: AuditLog, k: int) -> None:
        for i in range(25):
            log.append("event", detail={"writer": k, "i": i})

    threads = [threading.Thread(target=write, args=(writers[k % 2], k)) for k in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    report = verify(path)
    assert report.ok and report.records == 100


def test_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "audit.jsonl"
    filled(path, 3)
    assert audit_mod.main(["verify", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["records"] == 3
    rows = lines(path)
    rows[0] = rows[0].replace('"tool.call"', '"tool.cal1"')
    _rewrite(path, rows)
    assert audit_mod.main(["verify", str(path)]) == 1
    assert audit_mod.main(["verify", str(tmp_path / "missing.jsonl")]) == 1
