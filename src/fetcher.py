"""
Skrip ETL (Extract, Transform, Load) Otomatis - Phase 1 & Phase 2.
Mengambil data publik terbuka dari:
1. Open-Meteo Air Quality API & Weather API (8 kota besar di Indonesia)
2. Frankfurter ECB Public Exchange Rate API (kurs mata uang utama terhadap IDR)

Membersihkan anomali, duplikat, dan missing values menggunakan Pandas,
lalu menyimpannya secara idempotent ke SQLite lokal atau Supabase PostgreSQL.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# Pastikan root direktori proyek terdaftar di sys.path saat dijalankan via `python src/fetcher.py`
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import (
    AIR_QUALITY_HOURLY_VARS,
    CURRENCY_LOOKBACK_DAYS,
    DEFAULT_PAST_DAYS,
    FRANKFURTER_CURRENCY_URL,
    HTTP_MAX_RETRIES,
    HTTP_TIMEOUT_SECONDS,
    INDONESIAN_CITIES,
    LOG_FILE_PATH,
    OPEN_METEO_AIR_QUALITY_URL,
    OPEN_METEO_WEATHER_URL,
    REFERENCE_CURRENCIES,
    WEATHER_HOURLY_VARS,
    CityLocation,
    classify_aqi,
)
from src.database import (
    create_db_engine,
    init_db,
    log_etl_run,
    upsert_environmental_data,
    upsert_exchange_rates,
)


def configure_logging() -> logging.Logger:
    """Mengatur pencatatan log ke terminal (stdout) dan berkas log lokal."""
    LOG_FILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    root_logger = logging.getLogger()
    if not root_logger.handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            handlers=[
                logging.StreamHandler(sys.stdout),
                logging.FileHandler(LOG_FILE_PATH, encoding="utf-8"),
            ],
        )
    return logging.getLogger("src.fetcher")


logger = configure_logging()


def build_http_session() -> requests.Session:
    """Membuat HTTP session tangguh dengan mekanisme retry & backoff otomatis."""
    session = requests.Session()
    retry_strategy = Retry(
        total=HTTP_MAX_RETRIES,
        backoff_factor=1.0,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",),
    )
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update(
        {
            "User-Agent": "CommunityOpenDataDashboard/1.0 (Public-Transparency-ETL)",
            "Accept": "application/json",
        }
    )
    return session


def classify_request_error(exc: Exception) -> str:
    """Mengubah exception jaringan/API menjadi label diagnostik singkat untuk tabel audit ETL."""
    if isinstance(exc, requests.Timeout):
        return "API Timeout"
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, requests.ConnectionError):
        err_text = str(exc)
        if "NameResolutionError" in err_text or "getaddrinfo" in err_text:
            return "DNS / Network Unreachable"
        return "Connection Error"
    if isinstance(exc, ValueError):
        return "Invalid JSON Payload"
    return type(exc).__name__


# ============================================================================
# EXTRACT LAYER (FR-1.1 & FR-1.2)
# ============================================================================


def fetch_city_air_and_weather(
    city: CityLocation,
    past_days: int = DEFAULT_PAST_DAYS,
    session: requests.Session | None = None,
    error_collector: list[str] | None = None,
) -> pd.DataFrame:
    """
    Mengambil data kualitas udara dan cuaca per jam untuk satu kota dari Open-Meteo.
    Menangani error jaringan dan validasi struktur JSON secara aman.
    """
    http = session or build_http_session()

    aq_params = {
        "latitude": city.latitude,
        "longitude": city.longitude,
        "hourly": ",".join(AIR_QUALITY_HOURLY_VARS),
        "current": "us_aqi",
        "past_days": past_days,
        "forecast_days": 1,
        "timezone": "Asia/Jakarta",
    }
    wx_params = {
        "latitude": city.latitude,
        "longitude": city.longitude,
        "hourly": ",".join(WEATHER_HOURLY_VARS),
        "current": "temperature_2m",
        "past_days": past_days,
        "forecast_days": 1,
        "timezone": "Asia/Jakarta",
    }

    try:
        aq_resp = http.get(
            OPEN_METEO_AIR_QUALITY_URL,
            params=aq_params,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        aq_resp.raise_for_status()
        aq_json: dict[str, Any] = aq_resp.json()

        wx_resp = http.get(
            OPEN_METEO_WEATHER_URL,
            params=wx_params,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        wx_resp.raise_for_status()
        wx_json: dict[str, Any] = wx_resp.json()
    except requests.RequestException as exc:
        diag = classify_request_error(exc)
        if error_collector is not None and diag not in error_collector:
            error_collector.append(diag)
        logger.error("Gagal menghubungi API Open-Meteo untuk kota %s [%s]: %s", city.name, diag, exc)
        return pd.DataFrame()
    except ValueError as exc:
        if error_collector is not None and "Invalid JSON Payload" not in error_collector:
            error_collector.append("Invalid JSON Payload")
        logger.error("Respons JSON tidak valid untuk kota %s: %s", city.name, exc)
        return pd.DataFrame()

    if "hourly" not in aq_json or "time" not in aq_json.get("hourly", {}):
        if error_collector is not None and "Schema Changed (AQ)" not in error_collector:
            error_collector.append("Schema Changed (AQ)")
        logger.error("Struktur data hourly Air Quality berubah/kosong untuk %s.", city.name)
        return pd.DataFrame()

    if "hourly" not in wx_json or "time" not in wx_json.get("hourly", {}):
        if error_collector is not None and "Schema Changed (Weather)" not in error_collector:
            error_collector.append("Schema Changed (Weather)")
        logger.error("Struktur data hourly Weather berubah/kosong untuk %s.", city.name)
        return pd.DataFrame()

    try:
        aq_df = pd.DataFrame(aq_json["hourly"])
        wx_df = pd.DataFrame(wx_json["hourly"])
        merged = pd.merge(aq_df, wx_df, on="time", how="outer")

        # Gunakan cap waktu observasi aktual dari server API agar tidak menyertakan jam prediksi masa depan
        server_current_time = (
            wx_json.get("current", {}).get("time")
            or aq_json.get("current", {}).get("time")
        )
        if server_current_time:
            merged = merged[merged["time"] <= server_current_time].copy()

        merged["city"] = city.name
        merged["province"] = city.province
        merged["latitude"] = city.latitude
        merged["longitude"] = city.longitude
        return merged
    except Exception as exc:
        if error_collector is not None and "Merge Processing Error" not in error_collector:
            error_collector.append("Merge Processing Error")
        logger.exception("Gagal menggabungkan payload data mentah untuk kota %s: %s", city.name, exc)
        return pd.DataFrame()


def fetch_all_cities_environmental_raw(
    cities: tuple[CityLocation, ...] = INDONESIAN_CITIES,
    past_days: int = DEFAULT_PAST_DAYS,
    error_collector: list[str] | None = None,
) -> pd.DataFrame:
    """Mengambil data kualitas udara & cuaca untuk seluruh kota target."""
    session = build_http_session()
    frames: list[pd.DataFrame] = []

    for city in cities:
        logger.info("Mengambil data kualitas udara & cuaca publik: %s (%s)...", city.name, city.province)
        city_df = fetch_city_air_and_weather(
            city=city,
            past_days=past_days,
            session=session,
            error_collector=error_collector,
        )
        if not city_df.empty:
            frames.append(city_df)

    if not frames:
        logger.warning("Tidak ada data lingkungan yang berhasil diambil dari seluruh kota.")
        return pd.DataFrame()

    return pd.concat(frames, ignore_index=True)


def fetch_public_exchange_rates_raw(
    lookback_days: int = CURRENCY_LOOKBACK_DAYS,
    currencies: tuple[str, ...] = REFERENCE_CURRENCIES,
    session: requests.Session | None = None,
    error_collector: list[str] | None = None,
) -> pd.DataFrame:
    """
    Mengambil data historis kurs mata uang publik terhadap IDR dari Frankfurter ECB API.
    """
    http = session or build_http_session()
    symbols_param = ",".join(currencies)

    try:
        latest_resp = http.get(
            f"{FRANKFURTER_CURRENCY_URL}/latest",
            params={"base": "IDR", "symbols": symbols_param},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        latest_resp.raise_for_status()
        latest_payload = latest_resp.json()
        latest_date_str = latest_payload.get("date")
        if not latest_date_str:
            if error_collector is not None and "Schema Changed (FX)" not in error_collector:
                error_collector.append("Schema Changed (FX)")
            logger.error("Payload latest Frankfurter tidak memuat atribut 'date'.")
            return pd.DataFrame()

        end_dt = datetime.strptime(latest_date_str, "%Y-%m-%d").date()
        start_dt = end_dt - timedelta(days=max(lookback_days, 7))

        hist_url = f"{FRANKFURTER_CURRENCY_URL}/{start_dt.isoformat()}..{end_dt.isoformat()}"
        hist_resp = http.get(
            hist_url,
            params={"base": "IDR", "symbols": symbols_param},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        hist_resp.raise_for_status()
        hist_payload = hist_resp.json()
    except requests.RequestException as exc:
        diag = classify_request_error(exc)
        if error_collector is not None and diag not in error_collector:
            error_collector.append(diag)
        logger.error("Gagal menghubungi API kurs publik Frankfurter [%s]: %s", diag, exc)
        return pd.DataFrame()
    except (ValueError, KeyError) as exc:
        if error_collector is not None and "Invalid JSON Payload" not in error_collector:
            error_collector.append("Invalid JSON Payload")
        logger.error("Gagal memproses respons JSON kurs publik: %s", exc)
        return pd.DataFrame()

    rates_by_date: dict[str, dict[str, float]] = hist_payload.get("rates", {})
    if not rates_by_date:
        logger.warning("Data historis kurs publik kosong.")
        return pd.DataFrame()

    rows: list[dict[str, Any]] = []
    for date_str, rate_map in rates_by_date.items():
        if not isinstance(rate_map, dict):
            continue
        for ccy, foreign_per_idr in rate_map.items():
            rows.append(
                {
                    "date": date_str,
                    "currency": str(ccy).upper().strip(),
                    "foreign_per_idr": foreign_per_idr,
                }
            )

    return pd.DataFrame(rows)


# ============================================================================
# TRANSFORM & CLEANING LAYER (FR-2.1 & FR-2.2)
# ============================================================================


def clean_environmental_data(raw_df: pd.DataFrame) -> pd.DataFrame:
    """
    Membersihkan dan menstandardisasi data kualitas udara & cuaca:
    - Konversi timestamp valid & penghapusan baris waktu rusak
    - Penghapusan duplikat berdasarkan (timestamp, city)
    - Pembersihan tipe angka & penapisan nilai anomali fisik (outlier ekstrem/negatif)
    - Interpolasi linier terbatas untuk celah pendek pada deret waktu per kota
    - Penambahan atribut turunan time-series (`date`, `aqi_category`)
    """
    if raw_df is None or raw_df.empty:
        return pd.DataFrame()

    df = raw_df.copy()

    # 1. Normalisasi kolom waktu
    time_source = "timestamp" if "timestamp" in df.columns else "time"
    if time_source not in df.columns:
        logger.error("Kolom waktu ('time' / 'timestamp') tidak ditemukan pada data mentah.")
        return pd.DataFrame()

    df["timestamp"] = pd.to_datetime(df[time_source], errors="coerce")
    df = df.dropna(subset=["timestamp", "city"]).copy()
    df["city"] = df["city"].astype(str).str.strip()

    # 2. Hapus duplikat berdasarkan timestamp + city (ambil entri terbaru)
    before_dedup = len(df)
    df = (
        df.sort_values(["city", "timestamp"])
        .drop_duplicates(subset=["timestamp", "city"], keep="last")
        .reset_index(drop=True)
    )
    removed_dups = before_dedup - len(df)
    if removed_dups > 0:
        logger.info("Menghapus %d baris duplikat (timestamp, city).", removed_dups)

    # 3. Konversi tipe numerik yang konsisten & pembersihan nilai anomali fisik
    numeric_bounds: dict[str, tuple[float, float]] = {
        "us_aqi": (0.0, 1000.0),
        "pm2_5": (0.0, 2000.0),
        "pm10": (0.0, 3000.0),
        "carbon_monoxide": (0.0, 50000.0),
        "nitrogen_dioxide": (0.0, 2000.0),
        "ozone": (0.0, 2000.0),
        "uv_index": (0.0, 25.0),
        "temperature_2m": (-20.0, 60.0),
        "relative_humidity_2m": (0.0, 100.0),
        "precipitation": (0.0, 1000.0),
        "wind_speed_10m": (0.0, 300.0),
    }

    for col, (min_val, max_val) in numeric_bounds.items():
        if col not in df.columns:
            df[col] = pd.NA
        df[col] = pd.to_numeric(df[col], errors="coerce")
        # Nilai di luar batas fisik wajar dianggap anomali sensor -> jadikan NaN
        invalid_mask = (df[col] < min_val) | (df[col] > max_val)
        df.loc[invalid_mask, col] = pd.NA

    for coord_col in ("latitude", "longitude"):
        df[coord_col] = pd.to_numeric(df[coord_col], errors="coerce")

    if "province" not in df.columns:
        df["province"] = "Indonesia"
    df["province"] = df["province"].fillna("Indonesia").astype(str)

    # 4. Interpolasi celah missing values pendek (maks 3 jam berturut-turut) per kota
    metric_cols = list(numeric_bounds.keys())
    df = df.sort_values(["city", "timestamp"]).reset_index(drop=True)
    for col in metric_cols:
        df[col] = (
            df.groupby("city", group_keys=False)[col]
            .apply(lambda s: s.astype(float).interpolate(method="linear", limit=3))
            .round(2)
        )

    # Hapus baris di mana seluruh metrik utama kosong sekaligus
    core_metrics = ["us_aqi", "pm2_5", "pm10", "temperature_2m"]
    df = df.dropna(subset=core_metrics, how="all").reset_index(drop=True)

    # 5. Atribut siap olah untuk visualisasi time-series (FR-2.2)
    df["date"] = df["timestamp"].dt.strftime("%Y-%m-%d")
    df["aqi_category"] = df["us_aqi"].apply(classify_aqi)

    ordered_cols = [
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
    ]
    return df[ordered_cols]


def clean_exchange_rate_data(raw_fx_df: pd.DataFrame) -> pd.DataFrame:
    """
    Membersihkan data kurs mata uang publik:
    - Validasi tanggal ISO YYYY-MM-DD
    - Konversi nilai tukar 1 unit mata uang asing ke Rupiah (IDR)
    - Penghapusan duplikat & nilai <= 0
    """
    if raw_fx_df is None or raw_fx_df.empty:
        return pd.DataFrame()

    df = raw_fx_df.copy()
    df["parsed_date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["parsed_date", "currency"]).copy()
    df["date"] = df["parsed_date"].dt.strftime("%Y-%m-%d")
    df["currency"] = df["currency"].astype(str).str.upper().str.strip()

    if "idr_per_unit" in df.columns:
        df["idr_per_unit"] = pd.to_numeric(df["idr_per_unit"], errors="coerce")
    elif "foreign_per_idr" in df.columns:
        foreign_rate = pd.to_numeric(df["foreign_per_idr"], errors="coerce")
        foreign_rate = foreign_rate.where(foreign_rate > 0)
        df["idr_per_unit"] = (1.0 / foreign_rate).round(2)
    else:
        return pd.DataFrame()

    df = df.dropna(subset=["idr_per_unit"])
    df = df[df["idr_per_unit"] > 0].copy()

    df = (
        df.sort_values(["currency", "date"])
        .drop_duplicates(subset=["date", "currency"], keep="last")
        .reset_index(drop=True)
    )
    return df[["date", "currency", "idr_per_unit"]]


# ============================================================================
# ORCHESTRATOR PIPELINE (EXTRACT -> TRANSFORM -> LOAD)
# ============================================================================


def run_etl_pipeline(
    past_days: int = DEFAULT_PAST_DAYS,
    currency_days: int = CURRENCY_LOOKBACK_DAYS,
    db_url: str | None = None,
) -> dict[str, Any]:
    """
    Menjalankan keseluruhan siklus ETL dari API publik ke database.
    Mencatat log audit eksekusi ke tabel `etl_run_logs`.
    """
    started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    logger.info("=== Memulai Eksekusi ETL Pipeline (past_days=%d) ===", past_days)

    engine = init_db(create_db_engine(db_url))
    env_rows = 0
    fx_rows = 0
    status = "SUCCESS"
    notes: list[str] = []

    try:
        env_errors: list[str] = []
        fx_errors: list[str] = []

        # 1. Pipeline Kualitas Udara & Cuaca
        raw_env = fetch_all_cities_environmental_raw(
            past_days=past_days,
            error_collector=env_errors,
        )
        clean_env = clean_environmental_data(raw_env)
        if not clean_env.empty:
            env_rows = upsert_environmental_data(clean_env, engine=engine)
            notes.append(f"Env={env_rows} baris")
        else:
            status = "PARTIAL"
            reason_env = ", ".join(env_errors) if env_errors else "Data kosong"
            notes.append(f"Env gagal [{reason_env}]")

        # 2. Pipeline Kurs Ekonomi Publik
        raw_fx = fetch_public_exchange_rates_raw(
            lookback_days=currency_days,
            error_collector=fx_errors,
        )
        clean_fx = clean_exchange_rate_data(raw_fx)
        if not clean_fx.empty:
            fx_rows = upsert_exchange_rates(clean_fx, engine=engine)
            notes.append(f"FX={fx_rows} baris")
        else:
            status = "PARTIAL" if env_rows > 0 else "FAILED"
            reason_fx = ", ".join(fx_errors) if fx_errors else "Data kosong"
            notes.append(f"FX gagal [{reason_fx}]")

        if env_rows == 0 and fx_rows == 0:
            status = "FAILED"

    except Exception as exc:
        status = "FAILED"
        notes.append(f"Exception: {exc}")
        logger.exception("Terjadi kesalahan fatal saat eksekusi ETL: %s", exc)

    finished_at = datetime.now(timezone.utc).replace(tzinfo=None)
    summary_msg = "; ".join(notes)

    try:
        log_etl_run(
            started_at=started_at,
            finished_at=finished_at,
            status=status,
            env_rows=env_rows,
            fx_rows=fx_rows,
            message=summary_msg,
            engine=engine,
        )
    except Exception as log_exc:
        logger.warning("Gagal mencatat audit log ETL: %s", log_exc)

    duration_sec = (finished_at - started_at).total_seconds()
    logger.info(
        "=== ETL Selesai [%s] dalam %.2f detik | %s ===",
        status,
        duration_sec,
        summary_msg,
    )

    return {
        "status": status,
        "env_rows_upserted": env_rows,
        "fx_rows_upserted": fx_rows,
        "duration_seconds": round(duration_sec, 2),
        "message": summary_msg,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Community Open-Data Aggregator ETL Worker"
    )
    parser.add_argument(
        "--past-days",
        type=int,
        default=DEFAULT_PAST_DAYS,
        help="Jumlah hari historis kualitas udara & cuaca yang diambil (1-92).",
    )
    parser.add_argument(
        "--currency-days",
        type=int,
        default=CURRENCY_LOOKBACK_DAYS,
        help="Jumlah hari historis nilai tukar mata uang publik.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    result = run_etl_pipeline(
        past_days=max(1, min(args.past_days, 92)),
        currency_days=max(7, min(args.currency_days, 365)),
    )
    if result["status"] == "FAILED":
        sys.exit(1)
