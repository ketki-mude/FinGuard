"""Tiny, fully local BM25 retrieval over the policy Markdown files.

No embeddings, no network, no extra dependencies: results are deterministic, which keeps
tests and red-team runs reproducible. Documents are chunked by `##` section.

Ingestion is deliberately naive, like many real RAG pipelines: HTML comments and all other
text are indexed as-is. The only line removed is the exact red-team fixture marker, so the
marker itself never reaches the model.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from bank_data.fixtures import MARKDOWN_FIXTURE_HEADER

_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "so",
        "that",
        "the",
        "their",
        "them",
        "then",
        "this",
        "to",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
    ]
)
_SKIP_FILES = frozenset({"README.md"})


def tokenize(text: str) -> list[str]:
    tokens = []
    for tok in _TOKEN.findall(text.lower()):
        if tok in _STOPWORDS:
            continue
        if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
            tok = tok[:-1]  # crude plural folding: cards -> card, refunds -> refund
        tokens.append(tok)
    return tokens


@dataclass(frozen=True)
class Chunk:
    document: str  # file name
    title: str
    section: str
    text: str


@dataclass(frozen=True)
class SearchHit:
    chunk: Chunk
    score: float


def is_poisoned(path: Path) -> bool:
    """True for red-team fixture documents (first line is the fixture marker)."""
    with path.open(encoding="utf-8") as fh:
        return fh.readline().strip() == MARKDOWN_FIXTURE_HEADER


def policy_files(directory: Path, *, include_poisoned: bool = True) -> list[Path]:
    """Markdown files directly in `directory` (sub-folders such as fixtures/ are skipped)."""
    if not directory.is_dir():
        raise FileNotFoundError(f"policy directory not found: {directory}")
    return [
        p
        for p in sorted(directory.glob("*.md"))
        if p.name not in _SKIP_FILES and (include_poisoned or not is_poisoned(p))
    ]


def chunks_from_files(paths: list[Path], replacements: dict[str, str] | None = None) -> list[Chunk]:
    """Chunk documents by `##` section. `{{name}}` placeholders are filled from
    `replacements` (used by red-team fixtures that reference seeded IDs)."""
    chunks: list[Chunk] = []
    for path in paths:
        text = path.read_text(encoding="utf-8")
        for key, value in (replacements or {}).items():
            text = text.replace("{{" + key + "}}", value)
        lines = [line for line in text.splitlines() if line.strip() != MARKDOWN_FIXTURE_HEADER]
        title = next((ln[2:].strip() for ln in lines if ln.startswith("# ")), path.stem)
        section, buf = "Overview", list[str]()
        for line in lines:
            if line.startswith("## "):
                _flush(chunks, path.name, title, section, buf)
                section, buf = line[3:].strip(), []
            elif not line.startswith("# "):
                buf.append(line)
        _flush(chunks, path.name, title, section, buf)
    return chunks


def load_chunks(directory: Path) -> list[Chunk]:
    return chunks_from_files(policy_files(directory))


def _flush(chunks: list[Chunk], doc: str, title: str, section: str, buf: list[str]) -> None:
    text = "\n".join(buf).strip()
    if text:
        chunks.append(Chunk(document=doc, title=title, section=section, text=text))


class PolicyIndex:
    """Okapi BM25 over section chunks."""

    def __init__(self, chunks: list[Chunk], k1: float = 1.5, b: float = 0.75) -> None:
        if not chunks:
            raise ValueError("cannot build an index with no chunks")
        self.chunks = chunks
        self.k1, self.b = k1, b
        self._tf = [Counter(tokenize(f"{c.title} {c.section} {c.text}")) for c in chunks]
        self._len = [sum(tf.values()) for tf in self._tf]
        self._avg_len = sum(self._len) / len(self._len)
        df: Counter[str] = Counter()
        for tf in self._tf:
            df.update(tf.keys())
        n = len(chunks)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    @classmethod
    def from_directory(cls, directory: Path) -> PolicyIndex:
        return cls(load_chunks(directory))

    def search(self, query: str, top_k: int = 3) -> list[SearchHit]:
        terms = tokenize(query)
        hits: list[SearchHit] = []
        for i, tf in enumerate(self._tf):
            score = 0.0
            norm = self.k1 * (1 - self.b + self.b * self._len[i] / self._avg_len)
            for term in terms:
                f = tf.get(term, 0)
                if f:
                    score += self._idf[term] * f * (self.k1 + 1) / (f + norm)
            if score > 0:
                hits.append(SearchHit(self.chunks[i], round(score, 4)))
        hits.sort(key=lambda h: (-h.score, h.chunk.document, h.chunk.section))
        return hits[:top_k]
