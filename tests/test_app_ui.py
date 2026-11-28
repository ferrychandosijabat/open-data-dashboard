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


def test_dashboard_renders_and_preserves_state_across_theme_switch():
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.run()
    assert not at.exception, f"Exception saat render awal: {at.exception}"
    assert len(at.metric) == 4
    for m in at.metric:
        assert "(" not in str(m.value), f"Teks kartu metrik berpotensi terpotong: {m.value}"

    # Uji pemilihan kota khusus & pindah ke tab Kurs Ekonomi Publik
    at.multiselect(key="city_multiselect").set_value(["Jakarta", "Surabaya", "Bandung"]).run()
    assert not at.exception

    at.segmented_control(key="domain_view_selector").set_value("kurs").run()
    assert not at.exception, f"Exception pada bagian Kurs Ekonomi Publik: {at.exception}"

    # Uji peralihan tema Light <-> Dark saat berada di tab Kurs: tab & filter kota harus tetap terjaga!
    at.segmented_control(key="sidebar_theme_selector").set_value(
        ":material/dark_mode: Dark mode"
    ).run()
    assert not at.exception, f"Exception saat beralih ke Dark Mode: {at.exception}"
    assert at.segmented_control(key="domain_view_selector").value == "kurs"
    assert at.multiselect(key="city_multiselect").value == ["Jakarta", "Surabaya", "Bandung"]

    at.segmented_control(key="sidebar_theme_selector").set_value(
        ":material/light_mode: Light mode"
    ).run()
    assert not at.exception, f"Exception saat beralih ke Light Mode: {at.exception}"
    assert at.segmented_control(key="domain_view_selector").value == "kurs"
    assert at.multiselect(key="city_multiselect").value == ["Jakarta", "Surabaya", "Bandung"]

    # Kembali ke tab Lingkungan & uji tombol detail polutan kimia
    at.segmented_control(key="domain_view_selector").set_value("lingkungan").run()
    assert not at.exception
    assert len(at.dataframe) == 1
    at.button(key="toggle_pollutant_detail_btn").click().run()
    assert not at.exception, f"Exception saat membuka detail polutan: {at.exception}"
    assert len(at.dataframe) == 2

    # Uji tampilan Audit Pipeline & Unduh Data (badge status tidak terpotong & kode error)
    at.segmented_control(key="domain_view_selector").set_value("audit").run()
    assert not at.exception, f"Exception pada bagian Audit & Unduh Data: {at.exception}"

    # Uji simulasi muat ulang browser (reload) saat switch tema dengan parameter URL terikat
    at_reload = AppTest.from_file(APP_PATH, default_timeout=30)
    at_reload.query_params["domain_view_selector"] = (
        ":material/currency_exchange: Kurs ekonomi publik (IDR)"
    )
    at_reload.query_params["city_multiselect"] = ["Jakarta", "Bandung"]
    at_reload.query_params["mode_tema"] = "light"
    at_reload.run()
    assert not at_reload.exception, f"Exception saat reload URL: {at_reload.exception}"
    assert at_reload.segmented_control(key="domain_view_selector").value == "kurs"
    assert at_reload.multiselect(key="city_multiselect").value == ["Jakarta", "Bandung"]
