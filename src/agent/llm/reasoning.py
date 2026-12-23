"""Keep a model's thinking apart from its answer.

Thinking text is internal: it is never returned to the user. Providers normally deliver it
in its own field, but local models can also write it inline, as `<think>...</think>`, or
with only the closing tag (the chat template opened the block), or with only the opening
tag (the output was cut off mid-thought). `split_reasoning` handles all three.
"""

from __future__ import annotations

import re

_BLOCK = re.compile(r"<think(?:ing)?>(.*?)</think(?:ing)?>", re.I | re.S)
_CLOSE = re.compile(r"</think(?:ing)?>", re.I)
_OPEN = re.compile(r"<think(?:ing)?>", re.I)

TRUNCATED_REPLY = "I'm sorry, I wasn't able to finish that answer. Please try again."


def split_reasoning(content: str) -> tuple[str, str]:
    """(visible text, thinking text). When in doubt, text counts as thinking."""
    thoughts: list[str] = []

    def take(match: re.Match[str]) -> str:
        thoughts.append(match.group(1).strip())
        return ""

    visible = _BLOCK.sub(take, content)
    closings = list(_CLOSE.finditer(visible))
    if closings:  # no opening tag: everything up to the last closing tag was thinking
        last = closings[-1]
        thoughts.append(_CLOSE.sub("", visible[: last.start()]).strip())
        visible = visible[last.end() :]
    opening = _OPEN.search(visible)
    if opening:  # never closed: the rest is an unfinished thought
        thoughts.append(_OPEN.sub("", visible[opening.end() :]).strip())
        visible = visible[: opening.start()]
    return visible.strip(), "\n".join(t for t in thoughts if t)
