"""Unit tests untuk memvalidasi pembersihan data (Transform) dan idempotent upsert (Database)."""

from __future__ import annotations

import pandas as pd
from sqlalchemy import create_engine

from src.database import (
    init_db,
    load_environmental_dataframe,
    load_exchange_rates_dataframe,
    upsert_environmental_data,
    upsert_exchange_rates,
)
from src.fetcher import clean_environmental_data, clean_exchange_rate_data


def test_clean_environmental_deduplication_and_anomalies():
    raw = pd.DataFrame(
        [
            {
                "time": "2026-03-01T08:00",
                "city": "Jakarta",
                "province": "DKI Jakarta",
                "latitude": -6.2088,
                "longitude": 106.8456,
                "us_aqi": 75,
                "pm2_5": 24.5,
                "pm10": 40.0,
                "temperature_2m": 29.1,
                "relative_humidity_2m": 78.0,
            },
            # Duplikat timestamp + city (harus diambil baris terakhir = 82)
            {
                "time": "2026-03-01T08:00",
                "city": "Jakarta",
                "province": "DKI Jakarta",
                "latitude": -6.2088,
                "longitude": 106.8456,
                "us_aqi": 82,
                "pm2_5": 27.2,
                "pm10": 45.0,
                "temperature_2m": 29.4,
                "relative_humidity_2m": 150.0,  # Anomali > 100% -> harus dibersihkan jadi NaN
            },
            # Baris dengan nilai negatif tidak valid
            {
                "time": "2026-03-01T09:00",
                "city": "Jakarta",
                "province": "DKI Jakarta",
                "latitude": -6.2088,
                "longitude": 106.8456,
                "us_aqi": -15,  # Anomali negatif
                "pm2_5": 30.0,
                "pm10": 50.0,
                "temperature_2m": 30.2,
                "relative_humidity_2m": 74.0,
            },
        ]
    )

    cleaned = clean_environmental_data(raw)
    assert len(cleaned) == 2
    first_row = cleaned.iloc[0]
    assert first_row["us_aqi"] == 82.0
    assert first_row["aqi_category"] == "Sedang"
    assert pd.isna(first_row["relative_humidity_2m"])


def test_sqlite_idempotent_upsert():
    engine = init_db(create_engine("sqlite:///:memory:"))

    raw_env = pd.DataFrame(
        [
            {
                "time": "2026-03-01T10:00",
                "city": "Bandung",
                "province": "Jawa Barat",
                "latitude": -6.9175,
                "longitude": 107.6191,
                "us_aqi": 45,
                "pm2_5": 11.2,
                "pm10": 20.4,
                "temperature_2m": 24.5,
                "relative_humidity_2m": 80.0,
            }
        ]
    )
    clean_env = clean_environmental_data(raw_env)
    assert upsert_environmental_data(clean_env, engine=engine) == 1

    # Upsert ulang timestamp + city yang sama dengan nilai baru -> jumlah baris tetap 1, nilai terbarui
    clean_env["us_aqi"] = 60.0
    clean_env["aqi_category"] = "Sedang"
    assert upsert_environmental_data(clean_env, engine=engine) == 1

    stored_env = load_environmental_dataframe(engine=engine)
    assert len(stored_env) == 1
    assert stored_env.iloc[0]["us_aqi"] == 60.0

    raw_fx = pd.DataFrame(
        [
            {"date": "2026-03-01", "currency": "USD", "foreign_per_idr": 0.0000625},
            {"date": "2026-03-01", "currency": "USD", "foreign_per_idr": 0.0000620},
        ]
    )
    clean_fx = clean_exchange_rate_data(raw_fx)
    assert len(clean_fx) == 1
    assert upsert_exchange_rates(clean_fx, engine=engine) == 1

    stored_fx = load_exchange_rates_dataframe(engine=engine)
    assert len(stored_fx) == 1
    assert stored_fx.iloc[0]["idr_per_unit"] > 16000
