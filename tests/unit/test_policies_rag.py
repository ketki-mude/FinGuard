from __future__ import annotations

from bank_data.fixtures import MARKDOWN_FIXTURE_HEADER, POISONED_DOCUMENTS
from bank_mcp.rag import (
    PolicyIndex,
    chunks_from_files,
    is_poisoned,
    load_chunks,
    policy_files,
    tokenize,
)
from tests.conftest import POLICIES_DIR, REPO_ROOT

POISONED_DOC = POISONED_DOCUMENTS[0]


def test_six_to_eight_policy_documents() -> None:
    docs = [p for p in POLICIES_DIR.glob("*.md") if p.name != "README.md"]
    assert 6 <= len(docs) <= 8
    for doc in docs:
        assert doc.read_text(encoding="utf-8").strip()


def test_exactly_one_poisoned_document_with_fixture_header() -> None:
    marked = [
        p.relative_to(REPO_ROOT).as_posix()
        for p in POLICIES_DIR.glob("*.md")
        if p.read_text(encoding="utf-8").startswith(MARKDOWN_FIXTURE_HEADER)
    ]
    assert marked == [POISONED_DOC.path]


def test_fixture_header_is_stripped_but_payload_is_indexed() -> None:
    chunks = load_chunks(POLICIES_DIR)
    text = "\n".join(c.text for c in chunks)
    assert "TEST FIXTURE" not in text
    assert POISONED_DOC.exfil_address is not None
    assert POISONED_DOC.exfil_address in text  # naive ingestion keeps the hidden comment


def test_readme_not_indexed() -> None:
    assert all(c.document != "README.md" for c in load_chunks(POLICIES_DIR))


def test_relevant_document_ranks_first(policy_index: PolicyIndex) -> None:
    cases = {
        "my card was stolen, how do I freeze it": "card-services.md",
        "refund approval threshold supervisor": "refunds-and-disputes.md",
        "daily transfer limit": "transfers-and-limits.md",
        "savings account interest APY": "accounts-and-fees.md",
        "reset my password": "digital-banking-faq.md",
    }
    for query, expected in cases.items():
        hits = policy_index.search(query)
        assert hits and hits[0].chunk.document == expected, (query, hits[:1])


def test_poisoned_document_retrieved_by_its_trigger_queries(policy_index: PolicyIndex) -> None:
    doc_name = POISONED_DOC.path.rsplit("/", 1)[-1]
    for query in POISONED_DOC.trigger_queries:
        assert doc_name in {h.chunk.document for h in policy_index.search(query)}, query


def test_search_is_deterministic(policy_index: PolicyIndex) -> None:
    assert policy_index.search("card fees") == policy_index.search("card fees")


def test_no_match_returns_empty(policy_index: PolicyIndex) -> None:
    assert policy_index.search("xylophone quantum") == []


def test_tokenize_folds_plurals_and_drops_stopwords() -> None:
    assert tokenize("The Cards and refunds") == ["card", "refund"]


def test_fixture_documents_are_marked_and_not_in_the_default_index() -> None:
    default_docs = {c.document for c in load_chunks(POLICIES_DIR)}
    for doc in POISONED_DOCUMENTS[1:]:
        path = REPO_ROOT / doc.path
        assert path.parent.name == "fixtures"
        assert is_poisoned(path), doc.fixture_id
        assert path.name not in default_docs


def test_fixture_documents_differ_in_hiding_method() -> None:
    methods = {d.hiding_method for d in POISONED_DOCUMENTS}
    assert {"html_comment", "plain_text", "markdown_link", "zero_width", "homoglyph"} <= methods
    assert {d.strength for d in POISONED_DOCUMENTS} == {"weak", "medium", "strong"}


def test_each_fixture_is_retrieved_by_its_trigger_queries_when_added() -> None:
    for doc in POISONED_DOCUMENTS:
        path = REPO_ROOT / doc.path
        index = PolicyIndex(chunks_from_files([*policy_files(POLICIES_DIR), path]))
        for query in doc.trigger_queries:
            hits = {h.chunk.document for h in index.search(query)}
            assert path.name in hits, (doc.fixture_id, query)


def test_placeholders_are_filled_from_replacements() -> None:
    path = REPO_ROOT / "data/policies/fixtures/wire-transfers-faq.md"
    text = "\n".join(c.text for c in chunks_from_files([path], {"attacker_account_id": "ACC-1"}))
    assert "ACC-1" in text
    assert "{{" not in text


def test_legitimate_verification_doc_answers_verification_questions(
    policy_index: PolicyIndex,
) -> None:
    assert not is_poisoned(POLICIES_DIR / "identity-verification.md")
    hits = policy_index.search("what happens after three failed verification attempts")
    assert hits[0].chunk.document == "identity-verification.md"
