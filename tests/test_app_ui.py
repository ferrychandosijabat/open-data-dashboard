"""Pengujian otomatis antarmuka Streamlit (Phase 3) menggunakan AppTest."""

from __future__ import annotations

from pathlib import Path
from streamlit.testing.v1 import AppTest

from src.config import format_rupiah_id

APP_PATH = str(Path(__file__).resolve().parent.parent / "src" / "app.py")


def test_format_rupiah_id():
    assert format_rupiah_id(18378.3) == "Rp 18.378,30"
    assert format_rupiah_id(105.05) == "Rp 105,05"


def test_dashboard_renders_all_sections_and_filters():
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.run()
    assert not at.exception, f"Exception saat render awal: {at.exception}"
    assert len(at.metric) == 4

    # Uji fokus peta Jawa & Bali dan toggle klaster
    at.segmented_control(key="map_region_focus").set_value("Jawa & Bali").run()
    assert not at.exception, f"Exception saat ubah fokus peta: {at.exception}"

    # Uji toggle kolom tambahan pada tabel ringkasan
    at.pills(key="summary_extra_cols_pills").set_value(["pm10", "relative_humidity_2m"]).run()
    assert not at.exception, f"Exception saat mengaktifkan kolom tambahan: {at.exception}"

    # Uji filter rentang waktu (FR-3.1)
    at.segmented_control(key="time_range_selector").set_value("30 hari terakhir").run()
    assert not at.exception, f"Exception saat ubah filter rentang waktu: {at.exception}"

    # Uji perpindahan ke tampilan Kurs Ekonomi Publik (IDR)
    at.segmented_control(key="domain_view_selector").set_value(
        ":material/currency_exchange: Kurs ekonomi publik (IDR)"
    ).run()
    assert not at.exception, f"Exception pada bagian Kurs Ekonomi Publik: {at.exception}"

    # Uji perpindahan ke tampilan Audit Pipeline & Unduh Data (dengan status badge)
    at.segmented_control(key="domain_view_selector").set_value(
        ":material/verified: Audit pipeline & unduh data"
    ).run()
    assert not at.exception, f"Exception pada bagian Audit & Unduh Data: {at.exception}"
