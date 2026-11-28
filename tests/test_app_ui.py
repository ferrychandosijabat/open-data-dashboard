"""Pengujian otomatis antarmuka Streamlit (Phase 3) menggunakan AppTest."""

from __future__ import annotations

from pathlib import Path
from streamlit.testing.v1 import AppTest

APP_PATH = str(Path(__file__).resolve().parent.parent / "src" / "app.py")


def test_dashboard_renders_all_sections_and_filters():
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.run()
    assert not at.exception, f"Exception saat render awal: {at.exception}"
    assert len(at.metric) == 4

    # Uji filter rentang waktu (FR-3.1)
    at.segmented_control(key="time_range_selector").set_value("30 hari terakhir").run()
    assert not at.exception, f"Exception saat ubah filter rentang waktu: {at.exception}"

    # Uji perpindahan ke tampilan Kurs Ekonomi Publik (IDR)
    at.segmented_control(key="domain_view_selector").set_value(
        ":material/currency_exchange: Kurs ekonomi publik (IDR)"
    ).run()
    assert not at.exception, f"Exception pada bagian Kurs Ekonomi Publik: {at.exception}"

    # Uji perpindahan ke tampilan Audit Pipeline & Unduh Data
    at.segmented_control(key="domain_view_selector").set_value(
        ":material/verified: Audit pipeline & unduh data"
    ).run()
    assert not at.exception, f"Exception pada bagian Audit & Unduh Data: {at.exception}"
