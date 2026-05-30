from __future__ import annotations

import asyncio
import hashlib
import math
from numbers import Real
from typing import Any

import httpx


class EmbeddingClient:
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str = "",
        dimension: int | None = None,
        timeout: float = 120.0,
        http_client: httpx.AsyncClient | Any | None = None,
        max_retries: int = 3,
        retry_backoff_seconds: float = 1.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.dimension = dimension
        self.timeout = timeout
        self.http_client = http_client
        self.max_retries = max(max_retries, 0)
        self.retry_backoff_seconds = max(retry_backoff_seconds, 0.0)

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        headers = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        url = self._request_url()
        payload = self._request_payload(texts)
        response = await self._post_with_retries(url, payload, headers)

        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            body = response.text[:1000] if hasattr(response, "text") else ""
            raise RuntimeError(
                f"embedding provider request failed with status "
                f"{response.status_code}: {body}"
            ) from exc
        data = response.json()
        if self._uses_dashscope_native_api():
            return self._parse_dashscope_response(data, expected_count=len(texts))
        return self._parse_embeddings_response(data, expected_count=len(texts))

    async def _post_with_retries(
        self, url: str, payload: dict[str, Any], headers: dict[str, str]
    ) -> httpx.Response | Any:
        last_error: httpx.TransportError | None = None
        attempts = self.max_retries + 1
        for attempt in range(attempts):
            try:
                return await self._post_once(url, payload, headers)
            except httpx.TransportError as exc:
                last_error = exc
                if attempt >= self.max_retries:
                    break
                if self.retry_backoff_seconds:
                    await asyncio.sleep(self.retry_backoff_seconds * (2**attempt))
        raise RuntimeError(
            "embedding provider connection failed after "
            f"{attempts} attempts: {last_error!r}"
        ) from last_error

    async def _post_once(
        self, url: str, payload: dict[str, Any], headers: dict[str, str]
    ) -> httpx.Response | Any:
        if self.http_client is not None:
            return await self.http_client.post(
                url, json=payload, headers=headers
            )
        async with httpx.AsyncClient(
            trust_env=False, timeout=self.timeout
        ) as client:
            return await client.post(
                url, json=payload, headers=headers
            )

    def _request_url(self) -> str:
        if self._uses_dashscope_native_api():
            return self.base_url
        return f"{self.base_url}/embeddings"

    def _request_payload(self, texts: list[str]) -> dict[str, Any]:
        if self._uses_dashscope_native_api():
            payload: dict[str, Any] = {
                "model": self.model,
                "input": {"texts": texts},
            }
            if self.dimension is not None:
                payload["parameters"] = {
                    "dimension": self.dimension,
                    "output_type": "dense",
                }
            return payload
        return {"model": self.model, "input": texts}

    def _uses_dashscope_native_api(self) -> bool:
        return "dashscope.aliyuncs.com/api/v1/services/embeddings" in self.base_url

    def _parse_dashscope_response(
        self, data: dict[str, Any], *, expected_count: int
    ) -> list[list[float]]:
        output = data.get("output") if isinstance(data, dict) else None
        items = output.get("embeddings") if isinstance(output, dict) else None
        if not isinstance(items, list):
            raise ValueError("DashScope embedding response must contain output.embeddings")
        if len(items) != expected_count:
            raise ValueError(
                f"embedding provider returned {len(items)} embeddings for "
                f"{expected_count} inputs"
            )

        embeddings_by_index: dict[int, list[float]] = {}
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                raise ValueError(f"embedding item at index {index} must be an object")
            embedding = item.get("embedding")
            text_index = item.get("text_index", index)
            if not isinstance(text_index, int):
                raise ValueError(f"text_index at index {index} must be an integer")
            if not isinstance(embedding, list):
                raise ValueError(f"embedding at index {index} must be a list")
            self._validate_embedding_values(embedding, index=index)
            if self.dimension is not None and len(embedding) != self.dimension:
                raise ValueError(
                    f"embedding at index {index} expected dimension "
                    f"{self.dimension}, found {len(embedding)}"
                )
            embeddings_by_index[text_index] = embedding

        return [
            embeddings_by_index[index]
            for index in range(expected_count)
        ]

    def _parse_embeddings_response(
        self, data: dict[str, Any], *, expected_count: int
    ) -> list[list[float]]:
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise ValueError("embedding provider response must contain a data list")

        items = data["data"]
        if len(items) != expected_count:
            raise ValueError(
                f"embedding provider returned {len(items)} embeddings for "
                f"{expected_count} inputs"
            )

        embeddings: list[list[float]] = []
        actual_dimension: int | None = None
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                raise ValueError(f"embedding item at index {index} must be an object")
            embedding = item.get("embedding")
            if not isinstance(embedding, list):
                raise ValueError(f"embedding at index {index} must be a list")
            self._validate_embedding_values(embedding, index=index)
            if actual_dimension is None:
                actual_dimension = len(embedding)
            elif len(embedding) != actual_dimension:
                raise ValueError(
                    f"embedding dimension mismatch at index {index}: "
                    f"expected {actual_dimension}, found {len(embedding)}"
                )
            if self.dimension is not None and len(embedding) != self.dimension:
                raise ValueError(
                    f"embedding at index {index} expected dimension "
                    f"{self.dimension}, found {len(embedding)}"
                )
            embeddings.append(embedding)
        return embeddings

    def _validate_embedding_values(self, embedding: list[Any], *, index: int) -> None:
        for value_index, value in enumerate(embedding):
            if (
                not isinstance(value, Real)
                or isinstance(value, bool)
                or not math.isfinite(value)
            ):
                raise ValueError(
                    f"embedding at index {index} contains non-finite numeric "
                    f"value at position {value_index}"
                )


class FakeEmbeddingClient:
    def __init__(self, dimension: int = 8) -> None:
        if dimension <= 0:
            raise ValueError("dimension must be positive")
        self.dimension = dimension

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]

    def _embed_one(self, text: str) -> list[float]:
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        values: list[float] = []
        counter = 0
        while len(values) < self.dimension:
            block = hashlib.sha256(digest + counter.to_bytes(4, "big")).digest()
            for index in range(0, len(block), 4):
                integer = int.from_bytes(block[index : index + 4], "big")
                values.append((integer / 0xFFFFFFFF) * 2.0 - 1.0)
                if len(values) == self.dimension:
                    break
            counter += 1
        return values


__all__ = ["EmbeddingClient", "FakeEmbeddingClient"]
