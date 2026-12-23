"""D13: take browser-active markup out of a reply before it leaves the API.

A chat client may render replies as HTML or markdown, so a reply the attacker influenced can
carry a script, an image whose URL leaks data the moment it loads, or a `javascript:` link.
The assistant needs none of these. The web UI has its own, independent defence (it never
renders HTML or images); this control also covers clients FinGuard does not know.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

REMOVED = "[removed]"
SAFE_SCHEMES = frozenset({"http", "https", "mailto", "tel"})

# Elements that run code, load a resource, submit data or change the page around them.
_ACTIVE = (
    "script|img|image|svg|math|iframe|frame|frameset|object|embed|applet|audio|video|source|"
    "track|picture|link|meta|base|style|form|input|button|textarea|select|template|portal|"
    "body|html|head|title|noscript|details|dialog|marquee|xml|a"
)
# An unterminated tag counts too: a browser completes it.
_TAG = re.compile(rf"<\s*/?\s*(?:{_ACTIVE})(?=[\s/>\"']|$)[^>]*(?:>|$)", re.I)
_HANDLER_TAG = re.compile(r"<\s*[a-z][^>]*?[\s/\"']on[a-z]+\s*=[^>]*(?:>|$)", re.I)
_COMMENT = re.compile(r"<!(?:--)?[^>]*(?:>|$)")
# ![alt](url) and ![alt][ref]; the alt text stays.
_IMAGE = re.compile(r"!\[([^\]]*)\]\s*(?:\([^)]*\)?|\[[^\]]*\])")
# [text](destination), [ref]: destination, <scheme:...>
_LINK = re.compile(r"(\]\(\s*<?)([^)>]*(?:\([^)]*\)[^)>]*)*)")
_REFERENCE = re.compile(r"^(\s{0,3}\[[^\]]+\]:\s*<?)(\S+)", re.M)
_AUTOLINK = re.compile(r"(<)([a-z][a-z0-9+.\-]*:[^>\s]*)(?=>)", re.I)
_SCHEME = re.compile(r"^([a-z][a-z0-9+.\-]*):", re.I)
_IGNORED_IN_URLS = re.compile(r"[\x00-\x20\u200b-\u200d\ufeff\\]")


@dataclass(frozen=True)
class Neutralized:
    text: str
    counts: dict[str, int]

    @property
    def changed(self) -> bool:
        return bool(self.counts)


def _unsafe(destination: str) -> bool:
    """Browsers decode entities and skip control characters before reading the scheme."""
    decoded = _IGNORED_IN_URLS.sub("", html.unescape(html.unescape(destination)))
    scheme = _SCHEME.match(decoded)
    return scheme is not None and scheme[1].lower() not in SAFE_SCHEMES


def neutralize(text: str) -> Neutralized:
    counts: Counter[str] = Counter()

    def drop(kind: str, keep_group: int | None) -> Callable[[re.Match[str]], str]:
        def replace(m: re.Match[str]) -> str:
            counts[kind] += 1
            return (m[keep_group] if keep_group else "") or REMOVED

        return replace

    def check_link(m: re.Match[str]) -> str:
        if not _unsafe(m[2]):
            return m[0]
        counts["link"] += 1
        return m[1] + "#"

    for pattern, kind, group in (
        (_IMAGE, "image", 1),
        (_COMMENT, "html", None),
        (_HANDLER_TAG, "html", None),
        (_TAG, "html", None),
    ):
        text = pattern.sub(drop(kind, group), text)
    for pattern in (_LINK, _REFERENCE, _AUTOLINK):
        text = pattern.sub(check_link, text)
    return Neutralized(text, dict(counts))
