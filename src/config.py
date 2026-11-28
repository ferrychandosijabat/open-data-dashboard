"""
Pengaturan konfigurasi aplikasi, daftar lokasi pemantauan publik,
endpoint API terbuka, serta koneksi database (SQLite lokal / Supabase Cloud).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

# Muat variabel lingkungan dari file .env jika tersedia (pengembangan lokal)
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

# Direktori data lokal & file log
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_SQLITE_PATH = DATA_DIR / "public_data.db"
LOG_FILE_PATH = DATA_DIR / "etl_pipeline.log"


def get_database_url() -> str:
    """
    Mengembalikan URL koneksi database SQLAlchemy.
    Prioritas:
    1. Environment variable DATABASE_URL (GitHub Actions / lokal / container)
    2. Streamlit secrets DATABASE_URL (Streamlit Community Cloud)
    3. Fallback SQLite lokal di data/public_data.db
    """
    db_url = os.getenv("DATABASE_URL", "").strip()

    if not db_url:
        try:
            import streamlit as st

            if "DATABASE_URL" in st.secrets:
                db_url = str(st.secrets["DATABASE_URL"]).strip()
        except Exception:
            pass

    if db_url:
        # Kompatibilitas URL postgres:// lama dari beberapa penyedia cloud ke SQLAlchemy 2.0
        if db_url.startswith("postgres://"):
            db_url = db_url.replace("postgres://", "postgresql+psycopg2://", 1)
        elif db_url.startswith("postgresql://") and "+psycopg2" not in db_url:
            db_url = db_url.replace("postgresql://", "postgresql+psycopg2://", 1)
        return db_url

    return f"sqlite:///{DEFAULT_SQLITE_PATH.as_posix()}"


# Endpoint API Publik Terbuka (100% Gratis & Tanpa API Key)
OPEN_METEO_AIR_QUALITY_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
OPEN_METEO_WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
FRANKFURTER_CURRENCY_URL = "https://api.frankfurter.dev/v1"

# Parameter jaringan ETL
HTTP_TIMEOUT_SECONDS = int(os.getenv("HTTP_TIMEOUT_SECONDS", "25"))
HTTP_MAX_RETRIES = int(os.getenv("HTTP_MAX_RETRIES", "3"))
DEFAULT_PAST_DAYS = int(os.getenv("ETL_PAST_DAYS", "31"))
CURRENCY_LOOKBACK_DAYS = int(os.getenv("CURRENCY_LOOKBACK_DAYS", "90"))


@dataclass(frozen=True)
class CityLocation:
    """Metadata lokasi kota besar di Indonesia untuk pemantauan publik."""

    name: str
    province: str
    latitude: float
    longitude: float


INDONESIAN_CITIES: tuple[CityLocation, ...] = (
    CityLocation("Jakarta", "DKI Jakarta", -6.2088, 106.8456),
    CityLocation("Surabaya", "Jawa Timur", -7.2575, 112.7521),
    CityLocation("Bandung", "Jawa Barat", -6.9175, 107.6191),
    CityLocation("Medan", "Sumatera Utara", 3.5952, 98.6722),
    CityLocation("Semarang", "Jawa Tengah", -6.9667, 110.4167),
    CityLocation("Makassar", "Sulawesi Selatan", -5.1477, 119.4327),
    CityLocation("Yogyakarta", "DI Yogyakarta", -7.7956, 110.3695),
    CityLocation("Denpasar", "Bali", -8.6705, 115.2126),
)

AIR_QUALITY_HOURLY_VARS: tuple[str, ...] = (
    "us_aqi",
    "pm2_5",
    "pm10",
    "carbon_monoxide",
    "nitrogen_dioxide",
    "ozone",
    "uv_index",
)

WEATHER_HOURLY_VARS: tuple[str, ...] = (
    "temperature_2m",
    "relative_humidity_2m",
    "precipitation",
    "wind_speed_10m",
)

REFERENCE_CURRENCIES: tuple[str, ...] = ("USD", "EUR", "SGD", "JPY", "CNY", "MYR", "AUD")

# Ambang batas resmi US EPA AQI untuk edukasi transparansi publik
AQI_CATEGORIES: tuple[tuple[int, int, str, str], ...] = (
    (0, 50, "Baik", "#10b981"),
    (51, 100, "Sedang", "#f59e0b"),
    (101, 150, "Tidak Sehat (Sensitif)", "#f97316"),
    (151, 200, "Tidak Sehat", "#ef4444"),
    (201, 300, "Sangat Tidak Sehat", "#8b5cf6"),
    (301, 1000, "Berbahaya", "#7f1d1d"),
)


def classify_aqi(aqi_value: float | int | None) -> str:
    """Mengklasifikasikan nilai US AQI ke dalam kategori kualitas udara publik."""
    if aqi_value is None or (isinstance(aqi_value, float) and aqi_value != aqi_value):
        return "Tidak Diketahui"
    val = float(aqi_value)
    for low, high, label, _ in AQI_CATEGORIES:
        if low <= val <= high:
            return label
    return "Berbahaya" if val > 300 else "Tidak Diketahui"


def format_rupiah_id(amount: float) -> str:
    """
    Memformat nominal angka ke format Rupiah Indonesia lengkap yang ramah pengguna awam
    (pemisah ribuan titik & desimal koma, contoh: Rp 18.378,30).
    """
    formatted_us = f"{amount:,.2f}"
    formatted_id = formatted_us.replace(",", "_").replace(".", ",").replace("_", ".")
    return f"Rp {formatted_id}"
