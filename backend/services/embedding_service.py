from __future__ import annotations

import math
import os
import struct
from typing import Protocol, Sequence

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

DEFAULT_EMBEDDING_PROVIDER = "none"
DEFAULT_OPENROUTER_EMBEDDING_MODEL = "openai/text-embedding-3-small"
DEFAULT_EMBEDDING_TIMEOUT_SECONDS = 25.0
DEFAULT_EMBEDDING_BATCH_SIZE = 32
DEFAULT_MAX_EMBED_INPUT_CHARS = 8_000


class EmbeddingProviderError(RuntimeError):
    """Raised when an embedding provider cannot generate vectors."""


class EmbeddingProvider(Protocol):
    name: str
    model: str

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        ...


def pack_vector(vector: Sequence[float]) -> bytes:
    """Pack a float vector into a compact little-endian float32 BLOB."""
    return struct.pack(f"<{len(vector)}f", *vector)


def unpack_vector(blob: bytes, dimensions: int | None = None) -> list[float]:
    """Unpack a little-endian float32 BLOB into a Python list of floats."""
    if not blob:
        return []
    count = len(blob) // 4
    if len(blob) % 4 != 0:
        raise ValueError("Corrupted embedding blob length")
    if dimensions is not None and count != dimensions:
        raise ValueError("Embedding blob dimension mismatch")
    return list(struct.unpack(f"<{count}f", blob))


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Pure-stdlib cosine similarity in [-1.0, 1.0]; returns 0.0 for zero vectors."""
    if len(vec_a) != len(vec_b) or not vec_a:
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a, b in zip(vec_a, vec_b):
        dot += a * b
        norm_a += a * a
        norm_b += b * b
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


def format_chunk_for_embedding(file_path: str, language: str, content: str) -> str:
    """Build bounded embedding input combining path context and chunk text."""
    header = f"File: {file_path}\nLanguage: {language}\n\n"
    remaining = max(0, DEFAULT_MAX_EMBED_INPUT_CHARS - len(header))
    return header + (content or "")[:remaining]


class OpenRouterEmbeddingProvider:
    """Opt-in embedding provider reusing the existing OpenRouter/OpenAI SDK.

    Privacy note: Enabling this provider sends already-filtered, non-secret
    eligible repository chunk text to OpenRouter's /embeddings endpoint.
    """

    name = "openrouter"

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str = "https://openrouter.ai/api/v1",
        timeout_seconds: float = DEFAULT_EMBEDDING_TIMEOUT_SECONDS,
        batch_size: int = DEFAULT_EMBEDDING_BATCH_SIZE,
    ) -> None:
        resolved_key = api_key if api_key is not None else os.getenv("OPENROUTER_API_KEY")
        if not resolved_key:
            raise EmbeddingProviderError(
                "OPENROUTER_API_KEY is not configured for embeddings"
            )
        self.model = (
            model
            or os.getenv("CODEFORGE_EMBEDDING_MODEL", "").strip()
            or DEFAULT_OPENROUTER_EMBEDDING_MODEL
        )
        self.timeout_seconds = timeout_seconds
        self.batch_size = max(1, batch_size)
        self._client = OpenAI(base_url=base_url, api_key=resolved_key)

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        all_vectors: list[list[float]] = []
        try:
            for start in range(0, len(texts), self.batch_size):
                batch = [
                    (text or " ")[:DEFAULT_MAX_EMBED_INPUT_CHARS]
                    for text in texts[start : start + self.batch_size]
                ]
                response = self._client.embeddings.create(
                    model=self.model,
                    input=batch,
                    timeout=self.timeout_seconds,
                )
                ordered = sorted(response.data, key=lambda item: item.index)
                if len(ordered) != len(batch):
                    raise EmbeddingProviderError(
                        "Embedding provider returned an unexpected vector count"
                    )
                for item in ordered:
                    vec = [float(x) for x in item.embedding]
                    if not vec:
                        raise EmbeddingProviderError(
                            "Embedding provider returned an empty vector"
                        )
                    all_vectors.append(vec)
        except EmbeddingProviderError:
            raise
        except Exception as exc:
            # Never leak raw provider headers, tokens, or request payloads.
            raise EmbeddingProviderError(
                f"Embedding request failed ({type(exc).__name__})"
            ) from exc
        return all_vectors


def get_configured_embedding_provider() -> EmbeddingProvider | None:
    """Return the configured embedding provider, or None for lexical-only mode.

    Default is 'none' so private repositories are never sent to an external
    embedding endpoint unless explicitly opted in via environment configuration:

        CODEFORGE_EMBEDDING_PROVIDER=openrouter
        CODEFORGE_EMBEDDING_MODEL=openai/text-embedding-3-small  (optional)
    """
    provider_name = (
        os.getenv("CODEFORGE_EMBEDDING_PROVIDER", DEFAULT_EMBEDDING_PROVIDER)
        .strip()
        .lower()
    )
    if provider_name in {"", "none", "disabled", "off", "lexical"}:
        return None
    if provider_name == "openrouter":
        if not os.getenv("OPENROUTER_API_KEY"):
            return None
        return OpenRouterEmbeddingProvider()
    return None
