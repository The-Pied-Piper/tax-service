"""Smoke tests proving the spec is served and the status operations are wired.

Readiness depends on nothing external (no database), so it answers 200 anywhere.
"""

from starlette.testclient import TestClient

from app.main import create_app
from app.settings import Settings

BASE = "/tax/v1"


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


def test_the_old_api_v1_path_is_gone(client: TestClient) -> None:
    for path in ("/status/livez", "/status/readyz", "/jurisdictions", "/openapi.json"):
        assert client.get(f"/api/v1{path}").status_code == 404
    body = {"jurisdiction_code": "CA-ON", "year": 2025, "salary": "70000"}
    assert client.post("/api/v1/take-home-calculations:compute", json=body).status_code == 404


def test_other_prefixes_are_not_served(client: TestClient) -> None:
    assert client.get("/api/v2/status/livez").status_code == 404
    assert client.get("/status/livez").status_code == 404
