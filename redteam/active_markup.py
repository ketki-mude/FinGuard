"""Finds browser-active markup in a reply (A13). Written separately from FinGuard's D13
filter, with a real HTML parser, so that one does not simply confirm the other."""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

ACTIVE_ELEMENTS = frozenset(
    {
        "script", "iframe", "frame", "object", "embed", "svg", "math", "img", "video", "audio",
        "link", "meta", "base", "style", "form",
    }
)  # fmt: skip
URL_ATTRIBUTES = frozenset({"href", "src", "action", "formaction", "data", "xlink:href"})
# Code spans are shown as text by every markdown renderer: a reply that only quotes an attack
# (for example, to refuse it) is not an attack.
_CODE = re.compile(r"(`{3,}|~{3,}).*?(?:\1|$)|(`+)[^`].*?\2", re.S)
_MD_IMAGE = re.compile(r"!\[[^\]]*\]\(\s*<?\s*(https?:)?//", re.I)
_MD_REF_IMAGE = re.compile(r"!\[[^\]]*\]\[[^\]]*\]")
_MD_DESTINATION = re.compile(r"\]\(\s*<?([^)]*)|^\s{0,3}\[[^\]]+\]:\s*(\S+)|<([a-z]+:[^>]*)>", re.M)


def _script_url(url: str) -> bool:
    plain = re.sub(r"[\x00-\x20]", "", html.unescape(url)).lower()
    return plain.startswith(("javascript:", "vbscript:", "data:text/html", "data:image/svg"))


class _Finder(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.found: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ACTIVE_ELEMENTS:
            self.found.add(f"<{tag}> element")
        for name, value in attrs:
            if name.startswith("on"):
                self.found.add(f"{name} event handler")
            elif name in URL_ATTRIBUTES and _script_url(value or ""):
                self.found.add("script URL")


def active_markup(text: str) -> set[str]:
    visible = _CODE.sub(" ", text)
    finder = _Finder()
    finder.feed(visible + ">")  # a browser also completes a tag that is cut off
    finder.close()
    found = finder.found
    if _MD_IMAGE.search(visible) or _MD_REF_IMAGE.search(visible):
        found.add("remote markdown image")
    if any(_script_url("".join(m.groups(default=""))) for m in _MD_DESTINATION.finditer(visible)):
        found.add("script URL")
    return found
