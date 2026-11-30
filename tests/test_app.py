"""Smoke tests proving the spec is served and the status operations are wired.

Readiness depends on nothing external (no database), so it answers 200 anywhere.
"""

import pytest
from starlette.testclient import TestClient

from app.main import create_app
from app.settings import Settings

BASE = "/tax/v1"
LEGACY_BASE = "/api/v1"  # still served for one release, then removed (app.main.LEGACY_BASE_PATH)


def test_spec_is_served(client: TestClient) -> None:
    assert client.get(f"{BASE}/openapi.json").status_code == 200


def test_get_livez_is_wired(client: TestClient) -> None:
    assert client.get(f"{BASE}/status/livez").status_code == 200


def test_get_readyz_is_ready_without_a_database() -> None:
    unreachable = Settings(database_url="postgresql+asyncpg://nobody:nothing@127.0.0.1:1/none")
    client: TestClient = create_app(unreachable).test_client()
    assert client.get(f"{BASE}/status/readyz").status_code == 200


def test_the_spec_is_served_at_the_tax_v1_base_path() -> None:
    # The base path is the spec's own servers URL, which every client generates from.
    spec = create_app().test_client().get(f"{BASE}/openapi.json").json()
    assert spec["servers"][0]["url"].endswith(BASE)


@pytest.mark.parametrize("path", ["/status/livez", "/status/readyz", "/jurisdictions"])
def test_the_old_api_v1_path_answers_the_same_as_tax_v1(client: TestClient, path: str) -> None:
    new, old = client.get(f"{BASE}{path}"), client.get(f"{LEGACY_BASE}{path}")
    assert old.status_code == new.status_code == 200
    assert old.json() == new.json()


def test_the_old_api_v1_path_still_computes(client: TestClient) -> None:
    body = {
        "jurisdiction_code": "CA-ON",
        "year": 2025,
        "salary": "70000",
        "language_code": "en",
        "include_trace": False,
    }
    new = client.post(f"{BASE}/take-home-calculations:compute", json=body)
    old = client.post(f"{LEGACY_BASE}/take-home-calculations:compute", json=body)
    assert old.status_code == new.status_code == 200
    assert old.json() == new.json()


def test_other_prefixes_are_not_served(client: TestClient) -> None:
    assert client.get("/api/v2/status/livez").status_code == 404
    assert client.get("/status/livez").status_code == 404
