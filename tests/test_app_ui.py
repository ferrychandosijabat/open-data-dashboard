"""Pengujian otomatis antarmuka Streamlit (Phase 3) menggunakan AppTest."""

from __future__ import annotations

from pathlib import Path
import requests
from streamlit.testing.v1 import AppTest

from src.config import format_rupiah_id
from src.fetcher import classify_request_error

APP_PATH = str(Path(__file__).resolve().parent.parent / "src" / "app.py")


def test_format_rupiah_and_error_classifier():
    assert format_rupiah_id(18378.3) == "Rp 18.378,30"
    assert format_rupiah_id(105.05) == "Rp 105,05"
    assert classify_request_error(requests.Timeout("timed out")) == "API Timeout"


def test_dashboard_renders_all_sections_and_filters():
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.run()
    assert not at.exception, f"Exception saat render awal: {at.exception}"
    assert len(at.metric) == 4
    # Pastikan tidak ada nama kota yang digabung ke dalam value utama kartu ke-3 & ke-4
    for m in at.metric:
        assert "(" not in str(m.value), f"Teks kartu metrik berpotensi terpotong: {m.value}"

    # Uji peralihan tema Light Mode <-> Dark Mode di bagian atas sidebar
    at.segmented_control(key="sidebar_theme_selector").set_value(
        ":material/dark_mode: Dark mode"
    ).run()
    assert not at.exception, f"Exception saat beralih ke Dark Mode: {at.exception}"

    at.segmented_control(key="sidebar_theme_selector").set_value(
        ":material/light_mode: Light mode"
    ).run()
    assert not at.exception, f"Exception saat beralih ke Light Mode: {at.exception}"

    # Uji tombol aksi interaktif untuk membuka tabel detail polutan kimia
    assert len(at.dataframe) == 1
    at.button(key="toggle_pollutant_detail_btn").click().run()
    assert not at.exception, f"Exception saat membuka detail polutan: {at.exception}"
    assert len(at.dataframe) == 2

    # Uji fokus peta Jawa & Bali dan pil kolom tambahan
    at.segmented_control(key="map_region_focus").set_value("Jawa & Bali").run()
    assert not at.exception, f"Exception saat ubah fokus peta: {at.exception}"

    at.pills(key="summary_extra_cols_pills").set_value(["pm10", "relative_humidity_2m"]).run()
    assert not at.exception, f"Exception saat mengaktifkan kolom tambahan: {at.exception}"

    # Uji tampilan Kurs Ekonomi Publik (IDR) dengan palet finansial
    at.segmented_control(key="domain_view_selector").set_value(
        ":material/currency_exchange: Kurs ekonomi publik (IDR)"
    ).run()
    assert not at.exception, f"Exception pada bagian Kurs Ekonomi Publik: {at.exception}"

    # Uji tampilan Audit Pipeline & Unduh Data (badge status & kode error)
    at.segmented_control(key="domain_view_selector").set_value(
        ":material/verified: Audit pipeline & unduh data"
    ).run()
    assert not at.exception, f"Exception pada bagian Audit & Unduh Data: {at.exception}"
