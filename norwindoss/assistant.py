"""Conversation state with context-window trimming and on-disk history."""

import json
from pathlib import Path
from typing import Iterator, List, Optional

from .backends import Backend, Message

DEFAULT_SYSTEM = (
    "You are NorwinDoss, a helpful, concise AI assistant running fully offline on the "
    "user's own machine. You have no Internet access, so do not claim to look things up "
    "online; if you are unsure or lack current information, say so."
)


class Assistant:
    def __init__(
        self,
        backend: Backend,
        system: str = DEFAULT_SYSTEM,
        temperature: float = 0.7,
        max_tokens: int = 512,
        context_tokens: int = 4096,
    ):
        self.backend = backend
        self.system = system
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.context_tokens = context_tokens
        self.history: List[Message] = []

    def _cost(self, msg: Message) -> int:
        return self.backend.count_tokens(msg["content"]) + 8

    def _window(self) -> List[Message]:
        """Newest turns that fit in the context, always keeping the system prompt."""
        sys_msg = {"role": "system", "content": self.system}
        budget = self.context_tokens - self.max_tokens - self._cost(sys_msg)
        kept: List[Message] = []
        for msg in reversed(self.history):
            cost = self._cost(msg)
            if cost > budget and kept:
                break
            budget -= cost
            kept.append(msg)
        kept.reverse()
        # Don't start the window with an orphaned assistant reply.
        while len(kept) > 1 and kept[0]["role"] == "assistant":
            kept.pop(0)
        return [sys_msg] + kept

    def ask(self, text: str) -> Iterator[str]:
        """Stream a reply; the exchange is recorded once the stream finishes."""
        self.history.append({"role": "user", "content": text})
        parts: List[str] = []
        try:
            for piece in self.backend.stream(self._window(), self.temperature, self.max_tokens):
                parts.append(piece)
                yield piece
        except BaseException:
            if not parts:
                self.history.pop()  # failed turn: drop the unanswered question
                raise
            self.history.append({"role": "assistant", "content": "".join(parts)})
            raise
        self.history.append({"role": "assistant", "content": "".join(parts).strip()})

    def reset(self) -> None:
        self.history.clear()

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(self.history, indent=2), encoding="utf-8")

    def load(self, path: Path) -> None:
        self.history = json.loads(path.read_text(encoding="utf-8"))
