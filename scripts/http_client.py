from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass(slots=True)
class RetryConfig:
    attempts: int = 5
    base_delay_seconds: float = 0.5
    max_delay_seconds: float = 8.0
    retry_status_codes: tuple[int, ...] = (429, 500, 502, 503, 504)


class RetryingHttpClient:
    def __init__(
        self,
        *,
        timeout_seconds: float = 20.0,
        retry_config: RetryConfig | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(timeout=timeout_seconds)
        self._retry = retry_config or RetryConfig()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get_json(self, url: str) -> Any:
        for attempt in range(1, self._retry.attempts + 1):
            try:
                response = await self._client.get(url)

                if response.status_code in self._retry.retry_status_codes:
                    if attempt >= self._retry.attempts:
                        response.raise_for_status()
                    await asyncio.sleep(self._backoff_seconds(attempt))
                    continue

                response.raise_for_status()
                return response.json()
            except (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError):
                if attempt >= self._retry.attempts:
                    raise
                await asyncio.sleep(self._backoff_seconds(attempt))

        raise RuntimeError("Unexpected retry loop exit")

    def _backoff_seconds(self, attempt: int) -> float:
        exponential = self._retry.base_delay_seconds * (2 ** (attempt - 1))
        jitter = random.uniform(0, self._retry.base_delay_seconds)
        return min(exponential + jitter, self._retry.max_delay_seconds)
