"""Alert service tests (in-memory fake dataset context; no dataset files needed)."""

from __future__ import annotations

import numpy as np
import pytest

from app.core.errors import AppError
from app.domains.base import ServiceStatus
from app.domains.operations import AlertLevel
from app.services.alerts import build_alert_service, level_of_ratio
from tests.test_prediction_service import IPD, FakeContext

T0 = IPD + 10


def speed(t: int, e: int) -> float:
    if e == 0:
        return 6.0 if T0 <= t < T0 + 10 else 25.0           # ratio 0.2 (Warning) for 10 intervals
    if e == 2 and t in (T0 + 3, T0 + 4):
        return np.nan                                      # missing observations
    if e == 2:
        return 6.0 if T0 + 2 <= t < T0 + 8 else 25.0
    return 25.0


class FakePrediction:
    def __init__(self) -> None:
        self.low: dict[int, set[int]] = {}   # horizon -> intervals at which road 1 is forecast congested

    def status(self):
        return ServiceStatus.AVAILABLE

    def predict_interval(self, t: int, h: int) -> dict:
        sp = np.full(4, 25.0)
        if t in self.low.get(h, set()):
            sp[1] = 3.0                                    # ratio 0.1 -> Critical
            sp[3] = 3.0                                    # connector: must be ignored
        if h == 30:
            sp[0] = 3.0                                    # road 0 is also forecast; dedup with its current alert
        return {"speed": sp, "lower": sp - 2, "upper": sp + 2, "source": np.array(["xgboost"] * 4, dtype=object)}


@pytest.fixture
def ctx(tmp_path):
    return FakeContext(tmp_path, speed_fn=speed)


def test_levels():
    assert level_of_ratio(np.array([0.6, 0.4, 0.2, 0.1, np.nan])).tolist() == [0, 1, 2, 3, -1]


def test_two_interval_enter_and_exit(ctx):
    svc = build_alert_service(ctx, None)
    assert svc.status() == ServiceStatus.DEGRADED            # no prediction service
    assert [a for a in svc.alerts_at(T0) if a.road_id == "1_2_0"] == []
    a = [a for a in svc.alerts_at(T0 + 1) if a.road_id == "1_2_0"]
    assert len(a) == 1 and a[0].kind == "current" and a[0].level == AlertLevel.WARNING
    assert a[0].alert_id == f"1_2_0:event:{T0}" and a[0].horizon_min == 0 and a[0].confidence == 1.0
    assert any(x.road_id == "1_2_0" for x in svc.alerts_at(T0 + 10))     # one good interval: still on
    assert not any(x.road_id == "1_2_0" for x in svc.alerts_at(T0 + 11))  # two good intervals: ended
    assert all(x.issued_at <= ctx.timestamp_of(T0 + 11).to_pydatetime() for x in svc.alerts_at(T0 + 11))


def test_missing_observation_keeps_state(ctx):
    svc = build_alert_service(ctx, None)
    for t in range(T0, T0 + 6):
        alerts = {a.road_id: a for a in svc.alerts_at(t)}
    # road 2: bad at T0+2, missing T0+3/T0+4, bad at T0+5 -> run counter held -> event at T0+5
    assert "3_4_0" in alerts and alerts["3_4_0"].kind == "current"


def test_forecast_dedup_expiry_and_connector(ctx):
    pred = FakePrediction()
    pred.low = {5: {T0 + 1}, 15: {T0 + 1, T0 + 2}}
    svc = build_alert_service(ctx, pred)
    assert svc.status() == ServiceStatus.AVAILABLE
    alerts = svc.alerts_at(T0 + 1)
    by_road = {}
    for a in alerts:
        by_road.setdefault(a.road_id, []).append(a)
    assert all(len(v) == 1 for v in by_road.values())         # one alert per road
    assert "4_5_0" not in by_road                              # junction connector excluded
    f = by_road["2_3_0"][0]
    assert f.kind == "forecast" and f.level == AlertLevel.CRITICAL and f.horizon_min == 5
    assert 0 <= f.confidence <= 1 and f.source == "xgboost"
    assert by_road["1_2_0"][0].kind == "current"               # current wins over the 30-min forecast
    fid = f.alert_id
    a2 = {a.road_id: a for a in svc.alerts_at(T0 + 2)}
    assert a2["2_3_0"].alert_id == fid and a2["2_3_0"].horizon_min == 15   # stable id while confirmed
    a3 = {a.road_id: a for a in svc.alerts_at(T0 + 3)}       # not confirmed: kept until expiry (T0+2 + 3)
    assert a3["2_3_0"].alert_id == fid
    a6 = {a.road_id: a for a in svc.alerts_at(T0 + 6)}
    assert "2_3_0" not in a6                                   # expired


def test_acknowledge_and_filter(ctx):
    svc = build_alert_service(ctx, None)
    alerts = svc.alerts_at(T0 + 2)
    aid = next(a.alert_id for a in alerts if a.road_id == "1_2_0")
    assert svc.acknowledge(aid, "operator").acknowledged is True
    assert next(a for a in svc.alerts_at(T0 + 3) if a.alert_id == aid).acknowledged is True
    with pytest.raises(AppError) as e:
        svc.acknowledge("nope", "operator")
    assert e.value.status_code == 404
    assert svc.alerts_at(T0 + 3, AlertLevel.CRITICAL) == []
    assert svc.alerts_at(T0 + 3, AlertLevel.WARNING)


def test_active_alerts_uses_replay_clock_and_freshness(ctx):
    svc = build_alert_service(ctx, None)
    ctx.clock.interval = T0 + 2
    alerts = svc.active_alerts(None)
    assert alerts and all(a.stale is False and a.data_age_s == 0 for a in alerts)
    assert all(a.expires_at is not None for a in alerts)
