"""Database integration tests for immutable charging configuration versions and CSV import."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

import portev.persistence.models  # noqa: F401
from portev.persistence import migrate
from tests.support.api import app_on, error_of


@pytest.fixture(scope="module")
def store(new_database: Callable[[], URL]) -> Iterator[Engine]:
    engine = create_engine(new_database())
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


def _dsn(engine: Engine) -> str:
    return engine.url.render_as_string(hide_password=False)


def _headers(client: TestClient) -> dict[str, str]:
    opened = client.post("/api/v1/session", json={})
    assert opened.status_code == 200
    return {"x-csrf-token": opened.json()["csrf_token"]}


def _sample_config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "shift_length_min": 480.0,
        "stations": [
            {"station_id": "ST01", "node_id": "N00", "max_power_kw": 120.0},
            {"station_id": "ST02", "node_id": "N06", "max_power_kw": 120.0},
            {"station_id": "ST03", "node_id": "N11", "max_power_kw": 120.0},
        ],
        "chargers": [
            {
                "charger_id": "C01",
                "station_id": "ST01",
                "node_id": "N00",
                "power_kw": 60.0,
                "available_from_min": 0.0,
                "available_to_min": 480.0,
            },
            {
                "charger_id": "C02",
                "station_id": "ST02",
                "node_id": "N06",
                "power_kw": 60.0,
                "available_from_min": 0.0,
                "available_to_min": 480.0,
            },
            {
                "charger_id": "C03",
                "station_id": "ST03",
                "node_id": "N11",
                "power_kw": 60.0,
                "available_from_min": 0.0,
                "available_to_min": 480.0,
            },
        ],
        "tariff": [
            {
                "seq": 0,
                "start_min": 0.0,
                "end_min": 180.0,
                "price_per_kwh": 0.42,
                "period_type": "valley",
            },
            {
                "seq": 1,
                "start_min": 180.0,
                "end_min": 360.0,
                "price_per_kwh": 0.85,
                "period_type": "flat",
            },
            {
                "seq": 2,
                "start_min": 360.0,
                "end_min": 480.0,
                "price_per_kwh": 1.35,
                "period_type": "peak",
            },
        ],
        "weights": {
            "tardiness": 10.0,
            "queue_wait": 2.0,
            "energy": 1.5,
            "unfinished": 50.0,
            "reserve_penalty": 100.0,
            "energy_cost": 1.0,
            "peak_power": 0.5,
            "plan_deviation": 0.5,
        },
        "notes": "Initial port charging profile",
    }
    base.update(overrides)
    return base


def test_immutable_config_versions_diffs_validation_and_csv_import(store: Engine) -> None:
    app = app_on(_dsn(store))
    with TestClient(app) as client:
        headers = _headers(client)

        # Initially empty
        empty_resp = client.get("/api/v1/configs")
        assert empty_resp.status_code == 200
        assert empty_resp.json() == []
        assert error_of(client.get("/api/v1/configs/NO-SUCH-CFG"))["code"] == "not_found"

        # Create V1
        r1 = client.post("/api/v1/configs", headers=headers, json=_sample_config())
        assert r1.status_code == 201
        b1 = r1.json()
        v1_id = b1["version"]["config_version_id"]
        assert b1["version"]["version"] == 1
        assert b1["diff_from"] is None
        assert b1["diffs"] == []

        # Create V2 with higher charger power (auto-synthesizing stations) and updated tariff
        v2_chargers = [
            {
                "charger_id": "C01",
                "station_id": "ST01",
                "node_id": "N00",
                "power_kw": 90.0,
                "available_from_min": 0.0,
                "available_to_min": 480.0,
            },
            {
                "charger_id": "C02",
                "station_id": "ST02",
                "node_id": "N06",
                "power_kw": 90.0,
                "available_from_min": 0.0,
                "available_to_min": 480.0,
            },
        ]
        r2 = client.post(
            "/api/v1/configs",
            headers=headers,
            json=_sample_config(stations=[], chargers=v2_chargers, notes="Upgraded to 90kW"),
        )
        assert r2.status_code == 201
        b2 = r2.json()
        assert b2["version"]["version"] == 2
        assert b2["diff_from"] == v1_id
        diff_fields = {d["field"] for d in b2["diffs"]}
        assert {"chargers", "stations", "notes"}.issubset(diff_fields)

        # Old version V1 remains intact and readable
        v1_read = client.get(f"/api/v1/configs/{v1_id}")
        assert v1_read.status_code == 200
        assert v1_read.json()["chargers"][0]["power_kw"] == 60.0

        # Verify DB-level immutability trigger on config_profile
        with pytest.raises(DBAPIError), store.begin() as conn:
            conn.execute(
                text(
                    "UPDATE config_profile SET created_by = 'tamper' WHERE config_version_id = :id"
                ),
                {"id": v1_id},
            )

        # Validation rejections -> 422
        invalid_payloads = [
            # Empty chargers
            _sample_config(chargers=[]),
            # Duplicate charger ID
            _sample_config(
                chargers=[
                    {
                        "charger_id": "C01",
                        "station_id": "ST01",
                        "node_id": "N00",
                        "power_kw": 60.0,
                        "available_from_min": 0.0,
                        "available_to_min": 480.0,
                    },
                    {
                        "charger_id": "C01",
                        "station_id": "ST01",
                        "node_id": "N00",
                        "power_kw": 60.0,
                        "available_from_min": 0.0,
                        "available_to_min": 480.0,
                    },
                ]
            ),
            # Inverted availability window
            _sample_config(
                stations=[{"station_id": "ST01", "node_id": "N00", "max_power_kw": 120.0}],
                chargers=[
                    {
                        "charger_id": "C01",
                        "station_id": "ST01",
                        "node_id": "N00",
                        "power_kw": 60.0,
                        "available_from_min": 300.0,
                        "available_to_min": 200.0,
                    }
                ],
            ),
            # Exceeds station max power
            _sample_config(
                stations=[{"station_id": "ST01", "node_id": "N00", "max_power_kw": 80.0}],
                chargers=[
                    {
                        "charger_id": "C01",
                        "station_id": "ST01",
                        "node_id": "N00",
                        "power_kw": 60.0,
                        "available_from_min": 0.0,
                        "available_to_min": 480.0,
                    },
                    {
                        "charger_id": "C02",
                        "station_id": "ST01",
                        "node_id": "N00",
                        "power_kw": 60.0,
                        "available_from_min": 0.0,
                        "available_to_min": 480.0,
                    },
                ],
            ),
            # Overlapping tariff periods
            _sample_config(
                tariff=[
                    {
                        "seq": 0,
                        "start_min": 0.0,
                        "end_min": 250.0,
                        "price_per_kwh": 0.5,
                        "period_type": "valley",
                    },
                    {
                        "seq": 1,
                        "start_min": 240.0,
                        "end_min": 480.0,
                        "price_per_kwh": 1.0,
                        "period_type": "peak",
                    },
                ]
            ),
            # Tariff gap (does not cover full shift)
            _sample_config(
                tariff=[
                    {
                        "seq": 0,
                        "start_min": 0.0,
                        "end_min": 200.0,
                        "price_per_kwh": 0.5,
                        "period_type": "valley",
                    },
                ]
            ),
            # All-zero objective weights
            _sample_config(
                weights={
                    "tardiness": 0.0,
                    "queue_wait": 0.0,
                    "energy": 0.0,
                    "unfinished": 0.0,
                    "reserve_penalty": 0.0,
                    "energy_cost": 0.0,
                    "peak_power": 0.0,
                    "plan_deviation": 0.0,
                }
            ),
        ]
        for bad in invalid_payloads:
            resp = client.post("/api/v1/configs", headers=headers, json=bad)
            assert resp.status_code == 422
            assert error_of(resp)["code"] == "validation_error"

        # CSV import valid + invalid
        good_csv = (
            "charger_id,station_id,node_id,power_kw,available_from_min,available_to_min\n"
            "C01,ST01,N00,60,0,480\n"
            "C02,ST02,N06,120,0,480\n"
        )
        imp_ok = client.post(
            "/api/v1/configs/import-csv", headers=headers, json={"csv_text": good_csv}
        )
        assert imp_ok.status_code == 200
        assert imp_ok.json()["count"] == 2
        assert imp_ok.json()["chargers"][1]["power_kw"] == 120.0

        bad_csv = "wrong,header\na,b\n"
        imp_bad = client.post(
            "/api/v1/configs/import-csv", headers=headers, json={"csv_text": bad_csv}
        )
        assert imp_bad.status_code == 422
