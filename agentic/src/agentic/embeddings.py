"""OpenAI-compatible embeddings with deterministic profile and strict vector validation."""
import asyncio
import math
import struct
import httpx
from .config import AppConfig
from .domain import EmbeddingFailure, digest


class Embeddings:
    def __init__(self, client: httpx.AsyncClient, config: AppConfig):
        self.client = client
        self.config = config
        self.model = config.model
        self.profile = digest((config.profile_url or config.embedding_url).rstrip("/") +
                              f"\n{config.model}\n{config.dimensions}")

    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for start in range(0, len(texts), self.config.batch_size):
            vectors.extend(await self._batch(texts[start:start + self.config.batch_size]))
        return vectors

    async def _batch(self, texts: list[str]) -> list[list[float]]:
        body = {"model": self.model, "input": texts, "encoding_format": "float"}
        if self.config.send_dimensions:
            body["dimensions"] = self.config.dimensions
        headers = {"Authorization": "Bearer " + self.config.embedding_key} if self.config.embedding_key.strip() else {}
        try:
            async with asyncio.timeout(self.config.timeout):
                response = await self.client.post(self.config.embedding_url.rstrip("/") + "/embeddings",
                                                  json=body, headers=headers)
                response.raise_for_status()
                return self.decode(response.json(), len(texts))
        except EmbeddingFailure:
            raise
        except Exception:
            raise EmbeddingFailure("Embedding provider request failed; check availability and configuration") from None

    def decode(self, value: dict, expected: int) -> list[list[float]]:
        try:
            data = value["data"]
            if not isinstance(data, list) or any(type(item["index"]) is not int for item in data):
                raise ValueError()
            ordered = sorted(data, key=lambda item: item["index"])
            if [item["index"] for item in ordered] != list(range(expected)):
                raise ValueError()
            result = []
            for item in ordered:
                vector = item["embedding"]
                if not isinstance(vector, list) or len(vector) != self.config.dimensions:
                    raise ValueError()
                if any(type(number) not in (int, float) for number in vector):
                    raise ValueError()
                # The original vectors were Float, so preserve the same precision on writes.
                vector = [struct.unpack("!f", struct.pack("!f", number))[0] for number in vector]
                if not all(math.isfinite(number) for number in vector) or not any(vector):
                    raise ValueError()
                result.append(vector)
            return result
        except (KeyError, TypeError, ValueError, OverflowError, struct.error):
            raise EmbeddingFailure("Embedding provider returned invalid indexes, dimensions or vectors") from None
