"""
Modul integrasi database (Phase 2) menggunakan SQLAlchemy 2.0.
Mendukung SQLite lokal (pengembangan / Git-backed) maupun Supabase PostgreSQL (Cloud Free Tier)
dengan mekanisme idempotent upsert agar aman dijalankan berulang oleh cron.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import pandas as pd
from sqlalchemy import (
    Column,
    DateTime,
    Float,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    create_engine,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine

from src.config import get_database_url

logger = logging.getLogger(__name__)

metadata = MetaData()

# Tabel 1: Data deret waktu kualitas udara & cuaca per jam di kota-kota Indonesia
environmental_metrics = Table(
    "environmental_metrics",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("timestamp", DateTime, nullable=False),
    Column("date", String(10), nullable=False),
    Column("city", String(64), nullable=False),
    Column("province", String(64), nullable=False),
    Column("latitude", Float, nullable=False),
    Column("longitude", Float, nullable=False),
    Column("us_aqi", Float, nullable=True),
    Column("aqi_category", String(48), nullable=False),
    Column("pm2_5", Float, nullable=True),
    Column("pm10", Float, nullable=True),
    Column("carbon_monoxide", Float, nullable=True),
    Column("nitrogen_dioxide", Float, nullable=True),
    Column("ozone", Float, nullable=True),
    Column("uv_index", Float, nullable=True),
    Column("temperature_2m", Float, nullable=True),
    Column("relative_humidity_2m", Float, nullable=True),
    Column("precipitation", Float, nullable=True),
    Column("wind_speed_10m", Float, nullable=True),
    Column("updated_at", DateTime, nullable=False),
    UniqueConstraint("timestamp", "city", name="uq_env_timestamp_city"),
    Index("ix_env_timestamp", "timestamp"),
    Index("ix_env_city_date", "city", "date"),
)

# Tabel 2: Data nilai tukar mata uang publik terhadap Rupiah (IDR)
exchange_rates = Table(
    "exchange_rates",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("date", String(10), nullable=False),
    Column("currency", String(10), nullable=False),
    Column("idr_per_unit", Float, nullable=False),
    Column("updated_at", DateTime, nullable=False),
    UniqueConstraint("date", "currency", name="uq_fx_date_currency"),
    Index("ix_fx_date", "date"),
)

# Tabel 3: Audit log eksekusi ETL untuk transparansi pipeline
etl_run_logs = Table(
    "etl_run_logs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_started_at", DateTime, nullable=False),
    Column("run_finished_at", DateTime, nullable=False),
    Column("status", String(24), nullable=False),
    Column("env_rows_upserted", Integer, nullable=False, default=0),
    Column("fx_rows_upserted", Integer, nullable=False, default=0),
    Column("message", String(512), nullable=True),
)


def create_db_engine(db_url: str | None = None) -> Engine:
    """Membuat instance SQLAlchemy Engine yang dioptimalkan untuk SQLite maupun PostgreSQL."""
    resolved_url = db_url or get_database_url()
    connect_args: dict[str, Any] = {}
    engine_kwargs: dict[str, Any] = {"pool_pre_ping": True}

    if resolved_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    else:
        engine_kwargs["pool_size"] = 5
        engine_kwargs["max_overflow"] = 10

    return create_engine(resolved_url, connect_args=connect_args, **engine_kwargs)


def init_db(engine: Engine | None = None) -> Engine:
    """Memastikan seluruh tabel dan indeks database telah tersedia."""
    eng = engine or create_db_engine()
    metadata.create_all(eng)
    return eng


def _chunked_records(records: list[dict[str, Any]], chunk_size: int = 400):
    """Memecah list dictionary menjadi batch agar aman dari batas parameter SQLite/Postgres."""
    for idx in range(0, len(records), chunk_size):
        yield records[idx : idx + chunk_size]


def _clean_nan_in_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Mengubah NaN/NaT Pandas menjadi None agar kompatibel dengan SQL NULL."""
    cleaned: list[dict[str, Any]] = []
    for row in records:
        cleaned_row = {}
        for k, v in row.items():
            if pd.isna(v):
                cleaned_row[k] = None
            elif isinstance(v, pd.Timestamp):
                cleaned_row[k] = v.to_pydatetime()
            else:
                cleaned_row[k] = v
        cleaned.append(cleaned_row)
    return cleaned


def upsert_environmental_data(df: pd.DataFrame, engine: Engine | None = None) -> int:
    """
    Menyimpan DataFrame kualitas udara & cuaca ke database menggunakan idempotent upsert.
    Mengembalikan jumlah baris yang berhasil diproses.
    """
    if df.empty:
        return 0

    eng = init_db(engine)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

    working_df = df.copy()
    working_df["updated_at"] = now_utc

    expected_cols = [
        "timestamp",
        "date",
        "city",
        "province",
        "latitude",
        "longitude",
        "us_aqi",
        "aqi_category",
        "pm2_5",
        "pm10",
        "carbon_monoxide",
        "nitrogen_dioxide",
        "ozone",
        "uv_index",
        "temperature_2m",
        "relative_humidity_2m",
        "precipitation",
        "wind_speed_10m",
        "updated_at",
    ]
    records = _clean_nan_in_records(working_df[expected_cols].to_dict(orient="records"))

    dialect_name = eng.dialect.name
    update_cols = [c for c in expected_cols if c not in ("timestamp", "city")]

    total = 0
    with eng.begin() as conn:
        for batch in _chunked_records(records, chunk_size=300):
            if dialect_name == "sqlite":
                stmt = sqlite_insert(environmental_metrics).values(batch)
                stmt = stmt.on_conflict_do_update(
                    index_elements=["timestamp", "city"],
                    set_={col: getattr(stmt.excluded, col) for col in update_cols},
                )
            elif dialect_name == "postgresql":
                stmt = pg_insert(environmental_metrics).values(batch)
                stmt = stmt.on_conflict_do_update(
                    constraint="uq_env_timestamp_city",
                    set_={col: getattr(stmt.excluded, col) for col in update_cols},
                )
            else:
                stmt = environmental_metrics.insert().values(batch)

            conn.execute(stmt)
            total += len(batch)

    logger.info("Berhasil melakukan upsert %d baris ke tabel environmental_metrics.", total)
    return total


def upsert_exchange_rates(df: pd.DataFrame, engine: Engine | None = None) -> int:
    """
    Menyimpan DataFrame kurs mata uang publik terhadap IDR menggunakan idempotent upsert.
    """
    if df.empty:
        return 0

    eng = init_db(engine)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

    working_df = df.copy()
    working_df["updated_at"] = now_utc

    expected_cols = ["date", "currency", "idr_per_unit", "updated_at"]
    records = _clean_nan_in_records(working_df[expected_cols].to_dict(orient="records"))

    dialect_name = eng.dialect.name
    total = 0

    with eng.begin() as conn:
        for batch in _chunked_records(records, chunk_size=400):
            if dialect_name == "sqlite":
                stmt = sqlite_insert(exchange_rates).values(batch)
                stmt = stmt.on_conflict_do_update(
                    index_elements=["date", "currency"],
                    set_={
                        "idr_per_unit": stmt.excluded.idr_per_unit,
                        "updated_at": stmt.excluded.updated_at,
                    },
                )
            elif dialect_name == "postgresql":
                stmt = pg_insert(exchange_rates).values(batch)
                stmt = stmt.on_conflict_do_update(
                    constraint="uq_fx_date_currency",
                    set_={
                        "idr_per_unit": stmt.excluded.idr_per_unit,
                        "updated_at": stmt.excluded.updated_at,
                    },
                )
            else:
                stmt = exchange_rates.insert().values(batch)

            conn.execute(stmt)
            total += len(batch)

    logger.info("Berhasil melakukan upsert %d baris ke tabel exchange_rates.", total)
    return total


def log_etl_run(
    started_at: datetime,
    finished_at: datetime,
    status: str,
    env_rows: int,
    fx_rows: int,
    message: str = "",
    engine: Engine | None = None,
) -> None:
    """Mencatat riwayat eksekusi ETL ke tabel etl_run_logs."""
    eng = init_db(engine)
    with eng.begin() as conn:
        conn.execute(
            etl_run_logs.insert().values(
                run_started_at=started_at,
                run_finished_at=finished_at,
                status=status[:24],
                env_rows_upserted=env_rows,
                fx_rows_upserted=fx_rows,
                message=message[:512] if message else None,
            )
        )


def load_environmental_dataframe(
    engine: Engine | None = None,
    start_timestamp: datetime | None = None,
    cities: list[str] | None = None,
) -> pd.DataFrame:
    """Membaca data kualitas udara & cuaca dari database menjadi DataFrame terurut."""
    eng = init_db(engine)
    stmt = select(environmental_metrics)
    if start_timestamp is not None:
        stmt = stmt.where(environmental_metrics.c.timestamp >= start_timestamp)
    if cities:
        stmt = stmt.where(environmental_metrics.c.city.in_(cities))
    stmt = stmt.order_by(environmental_metrics.c.timestamp.asc())

    with eng.connect() as conn:
        df = pd.read_sql(stmt, conn)

    if not df.empty:
        df["timestamp"] = pd.to_datetime(df["timestamp"])
    return df


def load_exchange_rates_dataframe(
    engine: Engine | None = None,
    start_date: str | None = None,
) -> pd.DataFrame:
    """Membaca data historis kurs IDR dari database menjadi DataFrame."""
    eng = init_db(engine)
    stmt = select(exchange_rates)
    if start_date:
        stmt = stmt.where(exchange_rates.c.date >= start_date)
    stmt = stmt.order_by(exchange_rates.c.date.asc())

    with eng.connect() as conn:
        df = pd.read_sql(stmt, conn)

    if not df.empty:
        df["date_dt"] = pd.to_datetime(df["date"])
    return df


def load_recent_etl_logs(limit: int = 10, engine: Engine | None = None) -> pd.DataFrame:
    """Mengambil riwayat eksekusi ETL terbaru untuk indikator transparansi sistem."""
    eng = init_db(engine)
    stmt = (
        select(etl_run_logs)
        .order_by(etl_run_logs.c.run_finished_at.desc())
        .limit(limit)
    )
    with eng.connect() as conn:
        return pd.read_sql(stmt, conn)


def get_database_backend_label(engine: Engine | None = None) -> str:
    """Mengembalikan label jenis penyimpanan aktif untuk informasi status di UI."""
    eng = engine or create_db_engine()
    if eng.dialect.name == "postgresql":
        return "Supabase PostgreSQL (Cloud)"
    return "SQLite (Local / Git-Backed)"
