"""Local model backends. Both run entirely on this machine."""

import json
import urllib.error
import urllib.request
from typing import Dict, Iterator, List

Message = Dict[str, str]


class Backend:
    def stream(self, messages: List[Message], temperature: float, max_tokens: int) -> Iterator[str]:
        raise NotImplementedError

    def count_tokens(self, text: str) -> int:
        # Rough fallback: ~4 characters per token.
        return max(1, len(text) // 4)


class SetupBackend(Backend):
    """Stand-in when no chat model is available yet: Doss still runs and listens,
    and explains what to set up instead of crashing at login."""

    def __init__(self, problem: str, engine_failed: bool = False):
        self.problem, self.engine_failed = problem, engine_failed

    def stream(self, messages, temperature, max_tokens):
        if self.engine_failed:
            yield ("I can hear you, but my chat engine couldn't start on this PC. "
                   "Try updating NorwinDoss from Settings. ")
        else:
            yield ("I can hear you, but my chat model isn't set up yet. "
                   "Right-click me and choose Settings, then download one on the Setup tab. ")
        yield f"({(self.problem.splitlines() or ['unknown error'])[0]})"


class LlamaCppBackend(Backend):
    """Loads a GGUF file directly in-process via llama-cpp-python."""

    def __init__(self, model_path: str, n_ctx: int = 4096, n_threads=None, n_gpu_layers: int = 0):
        try:
            from llama_cpp import Llama
        except ImportError as e:
            raise SystemExit(
                "llama-cpp-python is not installed. Install it with:\n"
                "  pip install 'llama-cpp-python'\n"
                "or use --backend ollama."
            ) from e
        self.llm = Llama(
            model_path=model_path,
            n_ctx=n_ctx,
            n_threads=n_threads,
            n_gpu_layers=n_gpu_layers,
            verbose=False,
        )

    def stream(self, messages, temperature, max_tokens):
        for chunk in self.llm.create_chat_completion(
            messages=messages, temperature=temperature, max_tokens=max_tokens, stream=True
        ):
            piece = chunk["choices"][0]["delta"].get("content")
            if piece:
                yield piece

    def count_tokens(self, text):
        return len(self.llm.tokenize(text.encode("utf-8")))


class OllamaBackend(Backend):
    """Talks to a local Ollama server on loopback (default 127.0.0.1:11434)."""

    def __init__(self, model: str, host: str = "http://127.0.0.1:11434"):
        self.model = model
        self.host = host.rstrip("/")

    def stream(self, messages, temperature, max_tokens):
        body = json.dumps(
            {
                "model": self.model,
                "messages": messages,
                "stream": True,
                "options": {"temperature": temperature, "num_predict": max_tokens},
            }
        ).encode()
        req = urllib.request.Request(
            f"{self.host}/api/chat", data=body, headers={"Content-Type": "application/json"}
        )
        try:
            resp = urllib.request.urlopen(req)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace").strip()
            try:
                detail = json.loads(detail).get("error", detail)
            except (ValueError, AttributeError):
                pass
            raise RuntimeError(f"Ollama error: {detail or e}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"Can't reach Ollama at {self.host} ({e.reason}). "
                               "Is Ollama running (ollama serve)?") from e
        with resp:
            for line in resp:
                if not line.strip():
                    continue
                data = json.loads(line)
                if "error" in data:
                    raise RuntimeError(data["error"])
                piece = data.get("message", {}).get("content")
                if piece:
                    yield piece
                if data.get("done"):
                    break
