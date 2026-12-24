"""Services are resolved through the container / Depends accessors and can be replaced."""

from __future__ import annotations

from collections.abc import Callable

from fastapi.testclient import TestClient

from app.api.routes import domains
from app.core.config import Settings
from app.core.timeutils import now_dhaka
from app.domains.base import DomainInfo, ServiceStatus
from app.domains.registry import build_default_registry
from app.domains.traffic import TRAFFIC_INFO, TrafficSnapshot
from app.main import create_app


class FakeTrafficService:
    """Test double. Returns an empty snapshot: it proves wiring, not traffic behaviour."""

    implementation = "test-double"

    def __init__(self) -> None:
        self.info: DomainInfo = TRAFFIC_INFO
        self.calls: list[tuple] = []

    def status(self) -> ServiceStatus:
        return ServiceStatus.AVAILABLE

    def get_current(self, road_ids, include_missing) -> TrafficSnapshot:
        self.calls.append((road_ids, include_missing))
        return TrafficSnapshot(as_of=now_dhaka(), data_age_s=0, stale=False, edges=[])


def test_dependency_override_replaces_a_domain_service(
    make_settings: Callable[..., Settings]
) -> None:
    app = create_app(make_settings())
    fake = FakeTrafficService()
    app.dependency_overrides[domains.get_traffic_service] = lambda: fake
    with TestClient(app) as client:
        response = client.get("/api/v1/traffic?road_ids=1_2_0&include_missing=false")
    assert response.status_code == 200
    assert response.json()["edges"] == []
    assert response.json()["as_of"].endswith("+06:00")
    assert fake.calls == [(["1_2_0"], False)]


def test_registry_injection_changes_service_and_readiness_report(
    make_settings: Callable[..., Settings]
) -> None:
    registry = build_default_registry()
    registry.register(FakeTrafficService())
    app = create_app(make_settings(), registry=registry)
    with TestClient(app) as client:
        assert client.get("/api/v1/traffic").status_code == 200
        services = {row["name"]: row for row in client.get("/api/v1/system/services").json()}
    assert services["traffic_conditions"]["status"] == "available"
    assert services["traffic_conditions"]["implementation"] == "test-double"
    assert services["traffic_conditions"]["dependency"] is None
    assert services["routes"]["status"] == "not_implemented"


def test_broken_service_status_is_reported_as_error(make_settings: Callable[..., Settings]) -> None:
    class Broken(FakeTrafficService):
        def status(self) -> ServiceStatus:
            raise RuntimeError("status probe failed")

    registry = build_default_registry()
    registry.register(Broken())
    app = create_app(make_settings(), registry=registry)
    with TestClient(app) as client:
        services = {row["name"]: row for row in client.get("/api/v1/system/services").json()}
    assert services["traffic_conditions"]["status"] == "error"


def test_each_app_has_an_isolated_container(make_settings: Callable[..., Settings]) -> None:
    first = create_app(make_settings())
    second = create_app(make_settings())
    assert first.state.container is not second.state.container
    assert first.state.container.metrics is not second.state.container.metrics
