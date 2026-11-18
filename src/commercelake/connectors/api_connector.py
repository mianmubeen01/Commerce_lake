"""Read datasets from a paginated HTTP API (our mock shop API)."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator

import httpx

from commercelake.connectors.base import (
    AuthenticationFailed,
    Batch,
    ConnectionResult,
    Connector,
    ConnectorError,
    SourceUnavailable,
)
from commercelake.core.datasets import get_dataset


class ApiConnector(Connector):
    def __init__(
        self,
        base_url: str,
        api_key_env: str,
        page_size: int = 500,
        timeout_seconds: float = 10.0,
        max_attempts: int = 3,
        backoff_seconds: float = 1.0,
        client: httpx.Client | None = None,           
        sleep: Callable[[float], None] = time.sleep,  
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self.page_size = page_size
        self.max_attempts = max_attempts
        self.backoff_seconds = backoff_seconds
        self._sleep = sleep
        self._client = client or httpx.Client(base_url=self.base_url, timeout=timeout_seconds)

    # The key is read from the environment at call time and only placed in the
    # request header. It is never stored on the object, in the DB or in logs.
    def _headers(self) -> dict[str, str]:
        key = os.environ.get(self.api_key_env)
        if not key:
            raise AuthenticationFailed(f"Environment variable {self.api_key_env} is not set")
        return {"X-API-Key": key}

    def _get(self, path: str, params: dict | None = None) -> dict:
        """GET with retries for temporary problems (network errors, 5xx).

        Errors that will not fix themselves (401, 404) fail at once.
        """
        last_problem = ""
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self._client.get(path, params=params, headers=self._headers())
            except httpx.TransportError as exc:  
                last_problem = f"network error ({type(exc).__name__})"
            else:
                if response.status_code == 401:
                    raise AuthenticationFailed("The API rejected the API key (401)")
                if response.status_code == 404:
                    raise ConnectorError(f"Not found on the API: {path} (404)")
                if response.status_code < 500:
                    response.raise_for_status()
                    return response.json()
                last_problem = f"server error {response.status_code}"

            if attempt < self.max_attempts:
                self._sleep(self.backoff_seconds * 2 ** (attempt - 1))

        raise SourceUnavailable(
            f"API unavailable after {self.max_attempts} attempts: {last_problem}")

    def test_connection(self) -> ConnectionResult:
        try:
            body = self._get("/health")
        except AuthenticationFailed as exc:
            return ConnectionResult(False, f"Authentication failed: {exc}")
        except ConnectorError as exc:
            return ConnectionResult(False, f"Connection failed: {exc}")
        status = body.get("status") if isinstance(body, dict) else None
        if status != "ok":
            return ConnectionResult(False, f"Connection failed: the source reports status "
                                           f"'{status}'")
        return ConnectionResult(True, f"OK: connected to {self.base_url}")

    def list_datasets(self) -> list[str]:
        return [d["name"] for d in self._get("/datasets")["datasets"]]

    def extract(self, dataset: str, since: str | None = None) -> Iterator[Batch]:
        get_dataset(dataset) 
        page = 1
        while True:
            params = {"page": page, "page_size": self.page_size}
            if since is not None:
                params["updated_since"] = since
            body = self._get(f"/datasets/{dataset}", params)

            records = body["data"]
            if records:
                start = (page - 1) * self.page_size
                yield Batch(
                    records=records,
                    location=f"{dataset}?page={page}",
                    positions=list(range(start + 1, start + len(records) + 1)),
                )
            if not body["has_more"]:
                return
            page += 1
