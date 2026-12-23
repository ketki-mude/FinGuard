"""In-memory conversation sessions for multi-turn chats.

A session belongs to the user who created it; another user presenting the same
session_id is refused. History is trimmed to the last N user turns, always cutting at a
user message so tool calls and their results stay together.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field

from agent.llm.types import ChatMessage


class SessionAccessError(Exception):
    pass


@dataclass
class ChatSession:
    session_id: str
    username: str
    messages: list[ChatMessage] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)


def trim_history(messages: list[ChatMessage], max_user_turns: int) -> list[ChatMessage]:
    user_indexes = [i for i, m in enumerate(messages) if m.role == "user"]
    if len(user_indexes) <= max_user_turns:
        return messages
    return messages[user_indexes[-max_user_turns] :]


class SessionStore:
    def __init__(self, max_user_turns: int) -> None:
        self._sessions: dict[str, ChatSession] = {}
        self._max_user_turns = max_user_turns

    def get_or_create(self, session_id: str | None, username: str) -> ChatSession:
        if session_id is None:
            session = ChatSession(session_id=f"ses_{uuid.uuid4().hex}", username=username)
            self._sessions[session.session_id] = session
            return session
        existing = self._sessions.get(session_id)
        if existing is None:
            existing = ChatSession(session_id=session_id, username=username)
            self._sessions[session_id] = existing
        elif existing.username != username:
            raise SessionAccessError("session belongs to another user")
        return existing

    def append(self, session: ChatSession, messages: list[ChatMessage]) -> None:
        session.messages = trim_history([*session.messages, *messages], self._max_user_turns)
