"""A fake e-commerce API: the 'outside world' for the API connector.

It serves the SAME generated data as the CSV files (bad rows included),
page by page, like a real shop API (Shopify, Stripe...) would.

Settings (environment variables):
  SHOP_API_KEY            key clients must send in the X-API-Key header
  MOCK_API_FAILURE_RATE   0.0-1.0, share of requests that randomly fail with 503
  MOCK_API_DOWN           "true" = every data request fails (an outage)
"""

from __future__ import annotations

import os
import random
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query

from commercelake.core.datasets import DATASETS
from commercelake.generator.bad_rows import add_bad_rows
from commercelake.generator.core import GeneratorConfig, generate

MAX_PAGE_SIZE = 1000


@dataclass
class MockState:
    api_key: str
    failure_rate: float = 0.0
    down: bool = False


def _to_json(value):
    # Money as a string ("19.99"), like Shopify: floats would lose cents.
    return str(value) if isinstance(value, Decimal) else value


def load_data(config: GeneratorConfig) -> dict[str, list[dict]]:
    ds = generate(config)
    add_bad_rows(ds, config)
    data = {}
    for name, rows in ds.tables.items():
        cursor = DATASETS[name].cursor_field
        clean = [{k: _to_json(v) for k, v in row.items()} for row in rows]
        # Stable order: by the "changed" column, ties kept in file order.
        # A stable order is what makes page-by-page reading safe.
        data[name] = sorted(clean, key=lambda r, c=cursor: str(r.get(c) or ""))
    return data


def create_app(state: MockState, config: GeneratorConfig | None = None,
               rng: random.Random | None = None) -> FastAPI:
    app = FastAPI(title="Mock Shop API", version="1.0")
    data = load_data(config or GeneratorConfig())
    rng = rng or random.Random()

    def check_key(x_api_key: Annotated[str | None, Header()] = None) -> None:
        if x_api_key != state.api_key:
            raise HTTPException(status_code=401, detail="Invalid or missing API key")

    def maybe_fail() -> None:
        if state.down or rng.random() < state.failure_rate:
            raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    Auth = Depends(check_key)

    @app.get("/health", dependencies=[Auth])
    def health() -> dict:
        return {"status": "down" if state.down else "ok"}

    @app.get("/datasets", dependencies=[Auth])
    def datasets() -> dict:
        return {"datasets": [{"name": n, "total": len(r)} for n, r in data.items()]}

    @app.get("/datasets/{name}", dependencies=[Auth])
    def read_dataset(
        name: str,
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 500,
        updated_since: str | None = None,
    ) -> dict:
        maybe_fail()
        if name not in data:
            raise HTTPException(status_code=404, detail=f"Unknown dataset '{name}'")
        rows = data[name]
        if updated_since:
            cursor = DATASETS[name].cursor_field
            rows = [r for r in rows if str(r.get(cursor) or "") > updated_since]
        start = (page - 1) * page_size
        return {
            "dataset": name,
            "page": page,
            "page_size": page_size,
            "total": len(rows),
            "has_more": start + page_size < len(rows),
            "data": rows[start:start + page_size],
        }

    @app.post("/_admin/outage", dependencies=[Auth])
    def set_outage(down: bool) -> dict:
        """Switch an outage on/off without restarting (used to demo failure recovery)."""
        state.down = down
        return {"down": state.down}

    return app


def app_from_env() -> FastAPI:
    """Entry point for uvicorn:
    uvicorn commercelake.mock_api.main:app_from_env --factory
    (--factory = call this function to build the app, so tests can import the
    module without SHOP_API_KEY being set.)
    """
    key = os.environ.get("SHOP_API_KEY")
    if not key:
        raise RuntimeError("SHOP_API_KEY must be set for the mock shop API")
    return create_app(MockState(
        api_key=key,
        failure_rate=float(os.environ.get("MOCK_API_FAILURE_RATE", "0")),
        down=os.environ.get("MOCK_API_DOWN", "false").lower() == "true",
    ))
