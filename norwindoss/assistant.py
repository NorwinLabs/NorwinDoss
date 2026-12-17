"""Conversation state with context-window trimming and on-disk history."""

import json
import os
from pathlib import Path
from typing import Iterator, List

from .backends import Backend, Message

# Roles a saved conversation may hold (the system prompt is kept separately).
ROLES = ("user", "assistant")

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
        path = Path(path)
        # Write beside the target, then swap it in, so a crash can't leave half a file.
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(self.history, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    def load(self, path: Path) -> None:
        """Replace the conversation with a saved one. Raises ValueError for a file
        that isn't a saved conversation (the current one is then kept)."""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, list) or not all(
            isinstance(m, dict) and m.get("role") in ROLES and isinstance(m.get("content"), str)
            for m in data
        ):
            raise ValueError(f"{path} is not a saved NorwinDoss conversation")
        self.history = [{"role": m["role"], "content": m["content"]} for m in data]
