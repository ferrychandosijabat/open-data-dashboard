"""
Antarmuka Dashboard Transparansi Data Publik (Phase 3 - Final UI/UX Polish).
Mendukung persistensi state penuh saat beralih Light/Dark Mode (via URL query-params),
kontras tajam pada kurva & sumbu di Light Mode, badge tidak terpotong, dan spacing proporsional.
"""

from __future__ import annotations

import re
import sys
from datetime import timedelta
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

# Pastikan root proyek dapat diimpor saat dijalankan melalui `streamlit run src/app.py`
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import AQI_CATEGORIES, INDONESIAN_CITIES, classify_aqi, format_rupiah_id
from src.database import (
    create_db_engine,
    get_database_backend_label,
    load_environmental_dataframe,
    load_exchange_rates_dataframe,
    load_recent_etl_logs,
)
from src.fetcher import run_etl_pipeline

st.set_page_config(
    page_title="Dashboard transparansi data publik Indonesia",
    page_icon=":material/monitoring:",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Inisialisasi state interaktif di satu tempat yang jelas
st.session_state.setdefault("show_full_pollutants", False)

# Pemetaan metrik agar mudah dipahami masyarakat umum & peneliti
METRIC_CATALOG: dict[str, dict[str, str | float | bool]] = {
    "us_aqi": {
        "label": "Indeks kualitas udara (US AQI)",
        "unit": "AQI",
        "threshold": 100.0,
        "threshold_label": "Ambang batas sedang (100 AQI)",
        "inverse_delta": True,
    },
    "pm2_5": {
        "label": "Partikulat halus PM2.5",
        "unit": "µg/m³",
        "threshold": 15.0,
        "threshold_label": "Panduan harian WHO (15 µg/m³)",
        "inverse_delta": True,
    },
    "pm10": {
        "label": "Partikulat kasar PM10",
        "unit": "µg/m³",
        "threshold": 45.0,
        "threshold_label": "Panduan harian WHO (45 µg/m³)",
        "inverse_delta": True,
    },
    "temperature_2m": {
        "label": "Suhu udara permukaan",
        "unit": "°C",
        "threshold": 32.0,
        "threshold_label": "Suhu panas terik (32 °C)",
        "inverse_delta": False,
    },
    "relative_humidity_2m": {
        "label": "Kelembapan udara relatif",
        "unit": "%",
        "threshold": 80.0,
        "threshold_label": "Kelembapan tinggi (80%)",
        "inverse_delta": False,
    },
    "precipitation": {
        "label": "Curah hujan per jam",
        "unit": "mm",
        "threshold": 10.0,
        "threshold_label": "Hujan sedang-lebat (10 mm/jam)",
        "inverse_delta": False,
    },
    "uv_index": {
        "label": "Indeks radiasi UV",
        "unit": "UV",
        "threshold": 6.0,
        "threshold_label": "Paparan UV tinggi (6)",
        "inverse_delta": True,
    },
}

CITY_COLOR_MAP: dict[str, str] = {
    "Jakarta": "#1D4ED8",
    "Surabaya": "#047857",
    "Bandung": "#6D28D9",
    "Medan": "#B91C1C",
    "Semarang": "#B45309",
    "Makassar": "#0369A1",
    "Yogyakarta": "#BE185D",
    "Denpasar": "#4338CA",
}

AQI_COLOR_MAP: dict[str, str] = {
    label: color for _, _, label, color in AQI_CATEGORIES
}
AQI_COLOR_MAP["Tidak Diketahui"] = "#475569"

AQI_BADGE_OPTIONS: list[str] = [label for _, _, label, _ in AQI_CATEGORIES] + ["Tidak Diketahui"]
AQI_BADGE_COLORS: list[str] = [color for _, _, _, color in AQI_CATEGORIES] + ["#475569"]

ETL_STATUS_OPTIONS: list[str] = ["SUCCESS", "PARTIAL", "FAILED"]
ETL_STATUS_COLORS: list[str] = ["#059669", "#D97706", "#DC2626"]

TIME_RANGE_OPTIONS: dict[str, int | None] = {
    "24 jam terakhir": 1,
    "7 hari terakhir": 7,
    "30 hari terakhir": 30,
    "Semua data": None,
}

DOMAIN_TABS: dict[str, str] = {
    "lingkungan": ":material/air: Kualitas udara & cuaca kota",
    "kurs": ":material/currency_exchange: Kurs ekonomi publik (IDR)",
    "audit": ":material/verified: Audit pipeline & unduh data",
}

EXTRA_TABLE_COLUMNS: dict[str, str] = {
    "province": "Provinsi",
    "pm10": "PM10",
    "relative_humidity_2m": "Kelembapan",
    "precipitation": "Curah hujan",
    "wind_speed_10m": "Angin",
    "uv_index": "Indeks UV",
}


@st.cache_resource(max_entries=2)
def get_cached_engine():
    return create_db_engine()


@st.cache_data(ttl="10m")
def fetch_cached_environmental_data() -> pd.DataFrame:
    engine = get_cached_engine()
    return load_environmental_dataframe(engine=engine)


@st.cache_data(ttl="30m")
def fetch_cached_fx_data() -> pd.DataFrame:
    engine = get_cached_engine()
    return load_exchange_rates_dataframe(engine=engine)


@st.cache_data(ttl="5m")
def fetch_cached_etl_logs() -> pd.DataFrame:
    engine = get_cached_engine()
    return load_recent_etl_logs(limit=10, engine=engine)


def format_pct_delta(current_val: float, prev_val: float | None) -> tuple[float | str | int, str]:
    """Menghitung persentase perubahan dengan penanganan zero-delta sesuai standar Streamlit."""
    if prev_val is None or pd.isna(prev_val) or prev_val == 0:
        return 0, "data pembanding belum tersedia"
    pct = ((current_val - prev_val) / abs(prev_val)) * 100.0
    if abs(pct) < 0.05:
        return 0, "stabil vs periode sebelumnya"
    return f"{pct:+.1f}%", "vs periode sebelumnya"


def extract_etl_error_reason(status: str, message: str | None) -> str:
    """
    Mengekstrak ringkasan penyebab error singkat dari pesan log ETL
    (contoh: 'API Timeout', 'HTTP 502', 'DNS / Network Unreachable') agar mudah di-debug.
    """
    norm_status = str(status or "").upper().strip()
    if norm_status == "SUCCESS":
        return "Normal (200 OK)"

    raw_msg = str(message or "").strip()
    if not raw_msg:
        return "Unknown Pipeline Error"

    bracket_matches = re.findall(r"\[([^\]]+)\]", raw_msg)
    if bracket_matches:
        unique_reasons: list[str] = []
        for item in bracket_matches:
            if item not in unique_reasons:
                unique_reasons.append(item)
        return ", ".join(unique_reasons)

    if "Timeout" in raw_msg or "timed out" in raw_msg.lower():
        return "API Timeout"
    http_match = re.search(r"HTTP\s*(\d{3})", raw_msg, re.IGNORECASE)
    if http_match:
        return f"HTTP {http_match.group(1)}"
    if "Exception:" in raw_msg:
        return raw_msg.split("Exception:", 1)[1].strip()[:48]
    if "kosong/gagal" in raw_msg.lower():
        return "Endpoint Unreachable / Empty"
    return raw_msg[:48]


def apply_chart_theme(fig: go.Figure, is_dark: bool) -> go.Figure:
    """
    Menyesuaikan kontras teks, ketebalan sumbu koordinat (axes), garis grid, dan hover card
    agar terlihat tajam dan jelas baik pada Light Mode maupun Dark Mode.
    """
    text_color = "#F1F5F9" if is_dark else "#0F172A"
    tick_color = "#CBD5E1" if is_dark else "#1E293B"
    grid_color = "rgba(148, 163, 184, 0.18)" if is_dark else "rgba(71, 85, 105, 0.24)"
    axis_line = "#475569" if is_dark else "#475569"
    zero_line = "#64748B" if is_dark else "#334155"
    hover_bg = "#0F172A" if is_dark else "#FFFFFF"
    hover_fg = "#F8FAFC" if is_dark else "#0F172A"
    hover_border = "#475569" if is_dark else "#64748B"

    fig.update_layout(
        template="plotly_dark" if is_dark else "plotly_white",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=text_color),
        title_font=dict(color=text_color),
        hoverlabel=dict(
            bgcolor=hover_bg,
            bordercolor=hover_border,
            font=dict(color=hover_fg, size=12.5),
            namelength=-1,
        ),
    )
    fig.update_xaxes(
        showline=True,
        linewidth=1.5,
        linecolor=axis_line,
        showgrid=True,
        gridwidth=1,
        gridcolor=grid_color,
        zerolinecolor=zero_line,
        zerolinewidth=1.6,
        ticks="outside",
        tickwidth=1.2,
        tickcolor=axis_line,
        tickfont=dict(color=tick_color, size=12),
        title_font=dict(color=text_color, size=13),
    )
    fig.update_yaxes(
        showline=True,
        linewidth=1.5,
        linecolor=axis_line,
        showgrid=True,
        gridwidth=1,
        gridcolor=grid_color,
        zerolinecolor=zero_line,
        zerolinewidth=1.6,
        ticks="outside",
        tickwidth=1.2,
        tickcolor=axis_line,
        tickfont=dict(color=tick_color, size=12),
        title_font=dict(color=text_color, size=13),
    )
    return fig


# ============================================================================
# DETEKSI & SINKRONISASI TEMA DENGAN STATE PERSISTENCE (QUERY PARAMS)
# ============================================================================

LIGHT_LABEL = ":material/light_mode: Light mode"
DARK_LABEL = ":material/dark_mode: Dark mode"

runtime_theme_type = str(getattr(st.context.theme, "type", "") or "").lower()
query_theme_type = str(st.query_params.get("mode_tema", "") or "").lower()

if query_theme_type in ("light", "dark"):
    default_theme_mode = query_theme_type
elif runtime_theme_type in ("light", "dark"):
    default_theme_mode = runtime_theme_type
else:
    default_theme_mode = "light"


def _handle_sidebar_theme_change() -> None:
    chosen = st.session_state.get("sidebar_theme_selector")
    if chosen == LIGHT_LABEL:
        st.session_state["pending_theme_reload"] = ("Light", "light")
    elif chosen == DARK_LABEL:
        st.session_state["pending_theme_reload"] = ("Dark", "dark")


# ============================================================================
# HEADER & SIDEBAR CONTROLS (TERIKAT KE URL AGAR TIDAK RESET SAAT SWITCH TEMA)
# ============================================================================

env_all_df = fetch_cached_environmental_data()
fx_all_df = fetch_cached_fx_data()
etl_logs_df = fetch_cached_etl_logs()
backend_label = get_database_backend_label(get_cached_engine())

all_city_names = [c.name for c in INDONESIAN_CITIES]
available_cities = (
    sorted(env_all_df["city"].unique().tolist()) if not env_all_df.empty else all_city_names
)

with st.sidebar:
    st.header(":material/tune: Filter & kendali data")

    selected_theme_label = st.segmented_control(
        "Tema tampilan",
        options=[LIGHT_LABEL, DARK_LABEL],
        default=DARK_LABEL if default_theme_mode == "dark" else LIGHT_LABEL,
        on_change=_handle_sidebar_theme_change,
        key="sidebar_theme_selector",
    )
    active_theme_mode = "dark" if selected_theme_label == DARK_LABEL else "light"

    st.divider()

    selected_range_label = st.segmented_control(
        "Rentang waktu",
        options=list(TIME_RANGE_OPTIONS.keys()),
        default="7 hari terakhir",
        key="time_range_selector",
        bind="query-params",
    )
    if not selected_range_label:
        selected_range_label = "7 hari terakhir"

    selected_metric_key = st.selectbox(
        "Metrik lingkungan utama",
        options=list(METRIC_CATALOG.keys()),
        format_func=lambda k: str(METRIC_CATALOG[k]["label"]),
        index=0,
        key="primary_metric_selector",
        bind="query-params",
    )

    selected_cities = st.multiselect(
        "Kota pemantauan",
        options=available_cities,
        default=available_cities,
        key="city_multiselect",
        bind="query-params",
    )

    agg_granularity = st.segmented_control(
        "Resolusi grafik tren",
        options=["Per jam", "Rata-rata harian"],
        default="Rata-rata harian" if TIME_RANGE_OPTIONS[selected_range_label] in (30, None) else "Per jam",
        key="granularity_selector",
        bind="query-params",
    )
    if not agg_granularity:
        agg_granularity = "Per jam"

    st.divider()
    st.subheader(":material/database: Status transparansi sistem")
    st.caption(f"**Penyimpanan aktif:** {backend_label}")

    if not env_all_df.empty:
        latest_ts = env_all_df["timestamp"].max()
        st.caption(f"**Observasi terbaru:** {latest_ts.strftime('%d %b %Y, %H:%M')} WIB")
        st.caption(f"**Total rekaman tersimpan:** {len(env_all_df):,} baris")

    if st.button(
        ":material/sync: Tarik data terbaru sekarang",
        width="stretch",
        key="manual_etl_trigger",
    ):
        with st.spinner("Menjalankan pipeline ETL dari sumber API terbuka..."):
            etl_res = run_etl_pipeline(past_days=7, currency_days=30)
            st.cache_data.clear()
        if etl_res["status"] in ("SUCCESS", "PARTIAL"):
            st.toast(f"Data berhasil diperbarui ({etl_res['message']})", icon=":material/check_circle:")
            st.rerun()
        else:
            st.error(
                f"Gagal memperbarui data dari API terbuka: {etl_res['message']}",
                title="Pembaruan gagal",
            )

# Sinkronisasi tema ke localStorage dengan mempertahankan seluruh parameter URL (tab & filter aktif)
pending_theme = st.session_state.pop("pending_theme_reload", None)
if isinstance(pending_theme, tuple) and len(pending_theme) == 2:
    storage_val, query_val = pending_theme
    st.html(
        f"""<script>
        try {{
            const key = "stActiveTheme-" + window.location.pathname + "-v2";
            const desired = JSON.stringify("{storage_val}");
            if (window.localStorage.getItem(key) !== desired) {{
                window.localStorage.setItem(key, desired);
                window.setTimeout(() => {{
                    const nextUrl = new URL(window.location.href);
                    nextUrl.searchParams.set("mode_tema", "{query_val}");
                    window.location.replace(nextUrl.toString());
                }}, 90);
            }}
        }} catch (err) {{
            console.warn("Theme sync skipped:", err);
        }}
        </script>""",
        unsafe_allow_javascript=True,
    )

is_dark_mode = active_theme_mode == "dark"

st.title(":material/monitoring: Community open-data & public transparency dashboard")
st.caption(
    "Pemantauan otomatis kualitas udara perkotaan, kondisi cuaca, dan indikator kurs ekonomi publik "
    "berbasis API terbuka untuk masyarakat umum dan peneliti lokal."
)

# Penanganan ramah apabila database belum terisi sama sekali
if env_all_df.empty:
    st.warning(
        "Database lokal saat ini masih kosong. Klik tombol **Tarik data terbaru sekarang** pada panel kiri "
        "atau jalankan perintah `python src/fetcher.py` untuk mengisi data awal.",
        title="Data publik belum tersedia",
        icon=":material/info:",
    )
    st.stop()

if not selected_cities:
    st.info(
        "Pilih minimal satu kota pada panel filter di sebelah kiri untuk menampilkan grafik.",
        title="Belum ada kota dipilih",
        icon=":material/filter_alt:",
    )
    st.stop()

# ============================================================================
# PENYARINGAN RENTANG WAKTU & PERHITUNGAN DELTA PERIODE SEBELUMNYA (FR-3.1 & FR-3.3)
# ============================================================================

max_timestamp = env_all_df["timestamp"].max()
days_window = TIME_RANGE_OPTIONS[selected_range_label]

city_filtered_df = env_all_df[env_all_df["city"].isin(selected_cities)].copy()

if days_window is not None:
    cutoff_ts = max_timestamp - timedelta(days=days_window)
    prev_cutoff_ts = cutoff_ts - timedelta(days=days_window)
    filtered_df = city_filtered_df[city_filtered_df["timestamp"] >= cutoff_ts].copy()
    prev_period_df = city_filtered_df[
        (city_filtered_df["timestamp"] >= prev_cutoff_ts)
        & (city_filtered_df["timestamp"] < cutoff_ts)
    ].copy()
else:
    filtered_df = city_filtered_df.copy()
    prev_period_df = pd.DataFrame()

metric_info = METRIC_CATALOG[selected_metric_key]
metric_label = str(metric_info["label"])
metric_unit = str(metric_info["unit"])
inverse_delta = bool(metric_info["inverse_delta"])

# ============================================================================
# NAVIGASI TOPIK DATA PUBLIK (TERIKAT KE QUERY PARAMS AGAR PERSIST SAAT SWITCH TEMA)
# ============================================================================

active_tab_key = st.segmented_control(
    "Kategori transparansi publik",
    options=list(DOMAIN_TABS.keys()),
    format_func=lambda k: DOMAIN_TABS[k],
    default="lingkungan",
    key="domain_view_selector",
    bind="query-params",
)
if not active_tab_key:
    active_tab_key = "lingkungan"

# ============================================================================
# BAGIAN 1: KUALITAS UDARA & CUACA KOTA INDONESIA
# ============================================================================

if active_tab_key == "lingkungan":
    current_series = filtered_df[selected_metric_key].dropna()
    prev_series = (
        prev_period_df[selected_metric_key].dropna()
        if not prev_period_df.empty and selected_metric_key in prev_period_df.columns
        else pd.Series(dtype=float)
    )

    avg_val = float(current_series.mean()) if not current_series.empty else 0.0
    max_val = float(current_series.max()) if not current_series.empty else 0.0

    prev_avg = float(prev_series.mean()) if not prev_series.empty else None
    prev_max = float(prev_series.max()) if not prev_series.empty else None

    avg_delta, avg_delta_desc = format_pct_delta(avg_val, prev_avg)
    max_delta, max_delta_desc = format_pct_delta(max_val, prev_max)

    # Snapshot jam terakhir tiap kota
    latest_per_city = (
        filtered_df.sort_values("timestamp")
        .groupby("city", as_index=False)
        .last()
    )
    highest_city_row = (
        latest_per_city.sort_values(selected_metric_key, ascending=False).iloc[0]
        if not latest_per_city.empty and latest_per_city[selected_metric_key].notna().any()
        else None
    )
    lowest_city_row = (
        latest_per_city.sort_values(selected_metric_key, ascending=True).iloc[0]
        if not latest_per_city.empty and latest_per_city[selected_metric_key].notna().any()
        else None
    )

    delta_color_mode = "inverse" if inverse_delta else "normal"

    # FR-3.3: Ringkasan Metrik Utama — Hierarki 3 Baris Rapi & Tinggi Kotak Seragam
    with st.grid(4, row_height=138, gap="small"):
        st.metric(
            label=f"Rata-rata ({selected_range_label})",
            value=f"{avg_val:.1f} {metric_unit}",
            delta=avg_delta,
            delta_description=avg_delta_desc,
            delta_color=delta_color_mode,
            border=True,
            height="stretch",
        )
        st.metric(
            label=f"Nilai puncak ({selected_range_label})",
            value=f"{max_val:.1f} {metric_unit}",
            delta=max_delta,
            delta_description=max_delta_desc,
            delta_color=delta_color_mode,
            border=True,
            height="stretch",
        )
        if highest_city_row is not None:
            st.metric(
                label="Tertinggi saat ini",
                value=f"{highest_city_row[selected_metric_key]:.1f} {metric_unit}",
                delta=f"{highest_city_row['city']} · {highest_city_row['aqi_category']}",
                delta_color="off",
                delta_arrow="off",
                border=True,
                height="stretch",
            )
        else:
            st.metric(
                label="Tertinggi saat ini",
                value="-",
                delta="Belum ada data",
                delta_color="off",
                delta_arrow="off",
                border=True,
                height="stretch",
            )

        if lowest_city_row is not None:
            st.metric(
                label="Terendah saat ini",
                value=f"{lowest_city_row[selected_metric_key]:.1f} {metric_unit}",
                delta=f"{lowest_city_row['city']} · {lowest_city_row['aqi_category']}",
                delta_color="off",
                delta_arrow="off",
                border=True,
                height="stretch",
            )
        else:
            st.metric(
                label="Terendah saat ini",
                value="-",
                delta="Belum ada data",
                delta_color="off",
                delta_arrow="off",
                border=True,
                height="stretch",
            )

    # FR-3.2: Grafik Garis Interaktif Deret Waktu (Adaptif Light/Dark Mode)
    with st.container(border=True):
        st.subheader(f":material/show_chart: Tren deret waktu — {metric_label}")
        st.caption(
            "Klik nama kota pada legenda di atas grafik untuk menyembunyikan/menampilkan seri, "
            "klik dua kali untuk fokus pada satu kota, atau tarik area grafik untuk *zoom*."
        )

        if agg_granularity == "Rata-rata harian":
            plot_ts_df = (
                filtered_df.groupby(["date", "city"], as_index=False)[selected_metric_key]
                .mean()
                .rename(columns={"date": "waktu"})
            )
            plot_ts_df["waktu"] = pd.to_datetime(plot_ts_df["waktu"])
            x_hover_fmt = "%d %b %Y"
        else:
            plot_ts_df = filtered_df[["timestamp", "city", selected_metric_key]].rename(
                columns={"timestamp": "waktu"}
            )
            x_hover_fmt = "%d %b %Y, %H:%M WIB"

        plot_ts_df = plot_ts_df.sort_values(["city", "waktu"])

        fig_line = px.line(
            plot_ts_df,
            x="waktu",
            y=selected_metric_key,
            color="city",
            color_discrete_map=CITY_COLOR_MAP,
            labels={
                "waktu": "Waktu observasi (WIB)",
                selected_metric_key: f"{metric_label} ({metric_unit})",
                "city": "Kota",
            },
        )
        fig_line.update_traces(
            mode="lines",
            line=dict(width=2.6 if not is_dark_mode else 2.3),
            hovertemplate="<b>%{fullData.name}</b>: %{y:,.2f} " + metric_unit + "<extra></extra>",
        )

        threshold_val = float(metric_info["threshold"])
        threshold_lbl = str(metric_info["threshold_label"])
        fig_line.add_hline(
            y=threshold_val,
            line_dash="dash",
            line_color="#B91C1C" if not is_dark_mode else "#F87171",
            line_width=1.8,
            annotation_text=threshold_lbl,
            annotation_position="top left",
            annotation_font_color="#991B1B" if not is_dark_mode else "#FCA5A5",
        )
        apply_chart_theme(fig_line, is_dark_mode)
        legend_bg = "rgba(30, 41, 59, 0.88)" if is_dark_mode else "rgba(241, 245, 249, 0.96)"
        legend_border = "#475569" if is_dark_mode else "#94A3B8"
        fig_line.update_layout(
            hovermode="x unified",
            margin=dict(l=16, r=16, t=44, b=16),
            height=450,
            legend=dict(
                title=dict(text="Kota (klik untuk filter): "),
                orientation="h",
                yanchor="bottom",
                y=1.03,
                xanchor="left",
                x=0,
                bgcolor=legend_bg,
                bordercolor=legend_border,
                borderwidth=1,
                font=dict(size=12, color="#F1F5F9" if is_dark_mode else "#0F172A"),
                itemsizing="constant",
                itemclick="toggle",
                itemdoubleclick="toggleothers",
            ),
            xaxis=dict(
                hoverformat=x_hover_fmt,
                rangeslider=dict(visible=True, thickness=0.06),
            ),
        )
        st.plotly_chart(
            fig_line,
            alt=f"Grafik garis tren {metric_label} antar kota di Indonesia",
        )

    # Baris 2: Grafik Batang Perbandingan Kota & Peta Sebaran Proporsional / Klaster
    col_bar, col_map = st.columns(2)

    with col_bar:
        with st.container(border=True):
            st.subheader(":material/bar_chart: Perbandingan rata-rata & puncak antar kota")
            st.caption("Warna batang mencerminkan kategori rata-rata indeks kualitas udara (US AQI).")
            city_summary_df = (
                filtered_df.groupby(["city", "province"], as_index=False)
                .agg(
                    rata_rata=(selected_metric_key, "mean"),
                    puncak=(selected_metric_key, "max"),
                    aqi_rata=("us_aqi", "mean"),
                )
                .dropna(subset=["rata_rata"])
                .sort_values("rata_rata", ascending=True)
            )
            city_summary_df["rata_rata"] = city_summary_df["rata_rata"].round(2)
            city_summary_df["puncak"] = city_summary_df["puncak"].round(2)
            city_summary_df["kategori_udara"] = city_summary_df["aqi_rata"].apply(classify_aqi)

            fig_bar = px.bar(
                city_summary_df,
                x="rata_rata",
                y="city",
                orientation="h",
                color="kategori_udara",
                color_discrete_map=AQI_COLOR_MAP,
                custom_data=["province", "puncak", "kategori_udara"],
                labels={
                    "rata_rata": f"Rata-rata ({metric_unit})",
                    "city": "Kota",
                    "kategori_udara": "Kategori AQI",
                },
            )
            fig_bar.update_traces(
                marker_line_width=1.0 if not is_dark_mode else 0.5,
                marker_line_color="#334155" if not is_dark_mode else "#0F172A",
                hovertemplate=(
                    "<b>%{y}</b> (%{customdata[0]})<br>"
                    "Rata-rata: %{x:,.2f} " + metric_unit + "<br>"
                    "Nilai puncak: %{customdata[1]:,.2f} " + metric_unit + "<br>"
                    "Status udara rata-rata: %{customdata[2]}<extra></extra>"
                ),
            )
            apply_chart_theme(fig_bar, is_dark_mode)
            fig_bar.update_layout(
                margin=dict(l=12, r=12, t=28, b=12),
                height=420,
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
            )
            st.plotly_chart(
                fig_bar,
                alt=f"Grafik batang perbandingan rata-rata {metric_label} di tiap kota",
            )

    with col_map:
        with st.container(border=True):
            st.subheader(":material/map: Peta sebaran kondisi terkini kota Indonesia")

            map_ctrl_col1, map_ctrl_col2 = st.columns([3, 2], vertical_alignment="center")
            with map_ctrl_col1:
                map_focus = st.segmented_control(
                    "Cakupan wilayah peta",
                    options=["Nasional", "Jawa & Bali"],
                    default="Nasional",
                    label_visibility="collapsed",
                    key="map_region_focus",
                    bind="query-params",
                )
                if not map_focus:
                    map_focus = "Nasional"
            with map_ctrl_col2:
                enable_clustering = st.toggle(
                    "Klaster otomatis",
                    value=(map_focus == "Nasional"),
                    help="Mengelompokkan titik kota yang berdekatan saat peta diperkecil (zoom-out) agar tidak saling menumpuk.",
                    key="map_cluster_toggle",
                    persist_state="session",
                )

            map_df = latest_per_city.dropna(subset=["latitude", "longitude"]).copy()

            aqi_clipped = map_df["us_aqi"].fillna(30.0).clip(lower=10.0, upper=200.0)
            marker_sizes = (10.0 + ((aqi_clipped - 10.0) / 190.0) * 7.0).round(1).tolist()
            marker_colors = [
                AQI_COLOR_MAP.get(str(cat), "#475569") for cat in map_df["aqi_category"]
            ]

            hover_texts = [
                (
                    f"<b>{row['city']}</b> ({row['province']})<br>"
                    f"Status udara: <b>{row['aqi_category']}</b><br>"
                    f"US AQI: {row['us_aqi']:.0f} | PM2.5: {row['pm2_5']:.1f} µg/m³<br>"
                    f"Suhu: {row['temperature_2m']:.1f} °C | Kelembapan: {row['relative_humidity_2m']:.0f}%"
                )
                for _, row in map_df.iterrows()
            ]

            map_center = (
                {"lat": -7.35, "lon": 110.9}
                if map_focus == "Jawa & Bali"
                else {"lat": -2.4, "lon": 113.5}
            )
            map_zoom = 5.55 if map_focus == "Jawa & Bali" else 3.75
            map_tile_style = "carto-darkmatter" if is_dark_mode else "carto-positron"
            map_label_color = "#F8FAFC" if is_dark_mode else "#0F172A"

            fig_map = go.Figure(
                go.Scattermap(
                    lat=map_df["latitude"].tolist(),
                    lon=map_df["longitude"].tolist(),
                    mode="markers+text" if map_focus == "Jawa & Bali" else "markers",
                    text=map_df["city"].tolist(),
                    textposition="top center",
                    textfont=dict(size=11.5, color=map_label_color),
                    hovertext=hover_texts,
                    hoverinfo="text",
                    marker=dict(
                        size=marker_sizes,
                        color=marker_colors,
                        opacity=0.92,
                    ),
                    cluster=dict(
                        enabled=bool(enable_clustering),
                        maxzoom=4,
                        step=38,
                        size=21,
                        color="#2563EB" if is_dark_mode else "#1D4ED8",
                        opacity=0.88,
                    ),
                )
            )
            apply_chart_theme(fig_map, is_dark_mode)
            fig_map.update_layout(
                map=dict(
                    style=map_tile_style,
                    center=map_center,
                    zoom=map_zoom,
                ),
                margin=dict(l=0, r=0, t=6, b=0),
                height=360,
                showlegend=False,
            )
            st.plotly_chart(
                fig_map,
                alt="Peta sebaran kualitas udara dan cuaca terkini di kota-kota besar Indonesia",
            )
            st.caption(
                ":green-badge[Baik (0–50)] :orange-badge[Sedang (51–100)] "
                ":red-badge[Tidak Sehat (>100)] — perbesar peta untuk mengurai titik klaster."
            )

    # Ringkasan Tabel Kondisi Terkini (Lebar Kolom Badge Cukup & Spacing Tombol Proporsional)
    with st.container(border=True):
        tbl_head_col1, tbl_head_col2 = st.columns([2, 3], vertical_alignment="center")
        with tbl_head_col1:
            st.subheader(":material/table_chart: Ringkasan indikator terbaru per kota")
        with tbl_head_col2:
            extra_selected_keys = st.pills(
                "Tambahkan kolom cuaca & polutan lainnya",
                options=list(EXTRA_TABLE_COLUMNS.keys()),
                format_func=lambda k: EXTRA_TABLE_COLUMNS[k],
                default=[],
                selection_mode="multi",
                key="summary_extra_cols_pills",
                bind="query-params",
            )

        table_df = latest_per_city.sort_values("us_aqi", ascending=False).copy()
        table_df["aqi_badge"] = table_df["aqi_category"].apply(lambda x: [str(x)])

        core_cols = ["city", "aqi_badge", "us_aqi", "pm2_5", "temperature_2m", "timestamp"]
        ordered_extra = [k for k in EXTRA_TABLE_COLUMNS if k in (extra_selected_keys or [])]
        dedup_visible_cols: list[str] = []
        for col_name in core_cols + ordered_extra:
            if col_name not in dedup_visible_cols and col_name in table_df.columns:
                dedup_visible_cols.append(col_name)

        st.dataframe(
            table_df[dedup_visible_cols],
            hide_index=True,
            column_config={
                "city": st.column_config.TextColumn("Kota", pinned=True, width=130),
                "aqi_badge": st.column_config.MultiselectColumn(
                    "Status udara",
                    options=AQI_BADGE_OPTIONS,
                    color=AQI_BADGE_COLORS,
                    width=225,
                ),
                "us_aqi": st.column_config.ProgressColumn(
                    "US AQI", format="%.0f", min_value=0, max_value=200, width=140
                ),
                "pm2_5": st.column_config.NumberColumn("PM2.5 (µg/m³)", format="%.1f"),
                "temperature_2m": st.column_config.NumberColumn("Suhu (°C)", format="%.1f"),
                "timestamp": st.column_config.DatetimeColumn(
                    "Waktu observasi", format="DD MMM YYYY, HH:mm", width=165
                ),
                "province": st.column_config.TextColumn("Provinsi", width=155),
                "pm10": st.column_config.NumberColumn("PM10 (µg/m³)", format="%.1f"),
                "relative_humidity_2m": st.column_config.NumberColumn("Kelembapan (%)", format="%.0f"),
                "precipitation": st.column_config.NumberColumn("Curah hujan (mm)", format="%.1f"),
                "wind_speed_10m": st.column_config.NumberColumn("Angin (km/jam)", format="%.1f"),
                "uv_index": st.column_config.NumberColumn("Indeks UV", format="%.1f"),
            },
            alt="Tabel ringkas indikator kualitas udara dan suhu terbaru untuk setiap kota",
        )

        st.space("xsmall")
        is_detail_open = bool(st.session_state.get("show_full_pollutants", False))
        detail_btn_label = (
            ":material/expand_less: Sembunyikan tabel detail polutan kimia (CO, NO₂, O₃, PM10) & meteorologi"
            if is_detail_open
            else ":material/science: Buka detail lengkap polutan kimia (CO, NO₂, O₃, PM10) & meteorologi"
        )
        if st.button(
            detail_btn_label,
            type="secondary" if is_detail_open else "primary",
            width="stretch",
            key="toggle_pollutant_detail_btn",
        ):
            st.session_state["show_full_pollutants"] = not is_detail_open
            st.rerun()

        if st.session_state.get("show_full_pollutants", False):
            st.space("xsmall")
            with st.container(border=True):
                st.markdown("**Matriks lengkap polutan kimia gas & parameter meteorologi per kota**")
                detail_cols = [
                    "city",
                    "province",
                    "pm10",
                    "carbon_monoxide",
                    "nitrogen_dioxide",
                    "ozone",
                    "uv_index",
                    "relative_humidity_2m",
                    "precipitation",
                    "wind_speed_10m",
                ]
                avail_detail_cols = [c for c in detail_cols if c in table_df.columns]
                st.dataframe(
                    table_df[avail_detail_cols],
                    hide_index=True,
                    column_config={
                        "city": st.column_config.TextColumn("Kota", pinned=True, width=130),
                        "province": st.column_config.TextColumn("Provinsi", width=155),
                        "pm10": st.column_config.NumberColumn("PM10 (µg/m³)", format="%.1f"),
                        "carbon_monoxide": st.column_config.NumberColumn("CO (µg/m³)", format="%.1f"),
                        "nitrogen_dioxide": st.column_config.NumberColumn("NO₂ (µg/m³)", format="%.1f"),
                        "ozone": st.column_config.NumberColumn("O₃ (µg/m³)", format="%.1f"),
                        "uv_index": st.column_config.NumberColumn("Indeks UV", format="%.1f"),
                        "relative_humidity_2m": st.column_config.NumberColumn("Kelembapan (%)", format="%.0f"),
                        "precipitation": st.column_config.NumberColumn("Curah hujan (mm)", format="%.1f"),
                        "wind_speed_10m": st.column_config.NumberColumn("Angin (km/jam)", format="%.1f"),
                    },
                    alt="Tabel detail polutan kimia dan cuaca lengkap per kota",
                )

        # Jarak bawah (margin-bottom) agar tombol aksi tidak menempel pada tepi kontainer
        st.space("small")


# ============================================================================
# BAGIAN 2: INDIKATOR KURS EKONOMI PUBLIK (IDR) — KONTRAS TINGGI DI LIGHT MODE
# ============================================================================

elif active_tab_key == "kurs":
    if fx_all_df.empty:
        st.info(
            "Data nilai tukar publik belum tersedia di database.",
            title="Data kurs kosong",
            icon=":material/info:",
        )
    else:
        fx_max_dt = fx_all_df["date_dt"].max()
        fx_window_days = days_window if days_window is not None else 90
        effective_fx_days = max(fx_window_days, 7)
        fx_cutoff = fx_max_dt - timedelta(days=effective_fx_days)
        fx_filtered = fx_all_df[fx_all_df["date_dt"] >= fx_cutoff].copy()
        if fx_filtered.empty:
            fx_filtered = fx_all_df.copy()

        currencies_avail = sorted(fx_filtered["currency"].unique().tolist())
        selected_ccy = st.pills(
            "Pilih mata uang acuan perdagangan publik",
            options=currencies_avail,
            default=["USD", "SGD", "EUR", "JPY"] if "USD" in currencies_avail else currencies_avail[:4],
            selection_mode="multi",
            key="fx_currency_pills",
            bind="query-params",
        )
        if not selected_ccy:
            selected_ccy = currencies_avail[:1]

        top_ccy_list = selected_ccy[:4]
        with st.grid(len(top_ccy_list), row_height=175, gap="small"):
            for ccy in top_ccy_list:
                ccy_rows = fx_filtered[fx_filtered["currency"] == ccy].sort_values("date_dt")
                if not ccy_rows.empty:
                    latest_rate = float(ccy_rows.iloc[-1]["idr_per_unit"])
                    first_rate = float(ccy_rows.iloc[0]["idr_per_unit"])
                    fx_delta, _ = format_pct_delta(latest_rate, first_rate)
                    spark_vals = ccy_rows["idr_per_unit"].round(2).tolist()
                    st.metric(
                        label=f"1 {ccy} dalam Rupiah",
                        value=format_rupiah_id(latest_rate),
                        delta=fx_delta,
                        delta_description=f"selama {len(ccy_rows)} hari bursa",
                        delta_color="off",
                        border=True,
                        height="stretch",
                        chart_data=spark_vals if len(spark_vals) >= 2 else None,
                        chart_type="line",
                    )

        col_fx_trend, col_fx_change = st.columns([3, 2])

        # Skema warna finansial tajam & kontras tinggi (khususnya di Light Mode)
        fin_line_color = "#38BDF8" if is_dark_mode else "#1E40AF"
        fin_marker_fill = "#818CF8" if is_dark_mode else "#1D4ED8"
        fin_marker_outline = "#0F172A" if is_dark_mode else "#FFFFFF"
        fin_bar_up_fill = "#6366F1" if is_dark_mode else "#1D4ED8"
        fin_bar_up_border = "#A5B4FC" if is_dark_mode else "#1E3A8A"
        fin_bar_down_fill = "#14B8A6" if is_dark_mode else "#047857"
        fin_bar_down_border = "#5EEAD4" if is_dark_mode else "#064E3B"

        with col_fx_trend:
            with st.container(border=True):
                focus_ccy = st.selectbox(
                    "Fokus tren detail mata uang",
                    options=selected_ccy,
                    index=0,
                    key="fx_focus_select",
                    bind="query-params",
                )
                focus_df = fx_filtered[fx_filtered["currency"] == focus_ccy].sort_values("date_dt").copy()
                focus_df["rupiah_lengkap"] = focus_df["idr_per_unit"].apply(format_rupiah_id)

                fig_fx = go.Figure()
                fig_fx.add_trace(
                    go.Scatter(
                        x=focus_df["date_dt"],
                        y=focus_df["idr_per_unit"],
                        customdata=focus_df["rupiah_lengkap"],
                        mode="lines+markers",
                        line=dict(color=fin_line_color, width=3.5 if not is_dark_mode else 3.0),
                        marker=dict(
                            size=7.5,
                            color=fin_marker_fill,
                            line=dict(width=1.8, color=fin_marker_outline),
                        ),
                        name=f"1 {focus_ccy}",
                        hovertemplate=(
                            "<b>1 " + focus_ccy + "</b> = <b>%{customdata}</b><extra></extra>"
                        ),
                    )
                )
                apply_chart_theme(fig_fx, is_dark_mode)
                fig_fx.update_layout(
                    title=f"Pergerakan nilai tukar 1 {focus_ccy} terhadap Rupiah (IDR)",
                    xaxis=dict(
                        title="Tanggal publikasi ECB",
                        hoverformat="%d %b %Y",
                    ),
                    yaxis=dict(
                        title="Nominal Rupiah (IDR)",
                        tickprefix="Rp ",
                        tickformat=",.0f",
                        separatethousands=True,
                    ),
                    hovermode="x unified",
                    height=395,
                    margin=dict(l=28, r=18, t=44, b=18),
                )
                st.plotly_chart(
                    fig_fx,
                    alt=f"Grafik garis tren nilai tukar {focus_ccy} terhadap Rupiah",
                )

        with col_fx_change:
            with st.container(border=True):
                st.subheader(":material/trending_up: Perubahan relatif periode ini (%)")
                st.caption("Biru tua: apresiasi valas terhadap IDR | Hijau emerald: penguatan nilai IDR.")
                pct_rows = []
                for ccy in currencies_avail:
                    sub = fx_filtered[fx_filtered["currency"] == ccy].sort_values("date_dt")
                    if len(sub) >= 2:
                        start_v = float(sub.iloc[0]["idr_per_unit"])
                        end_v = float(sub.iloc[-1]["idr_per_unit"])
                        pct_chg = ((end_v - start_v) / start_v) * 100.0 if start_v else 0.0
                        pct_rows.append(
                            {
                                "currency": ccy,
                                "pct_change": round(pct_chg, 2),
                                "rupiah_lengkap": format_rupiah_id(end_v),
                            }
                        )
                pct_df = pd.DataFrame(pct_rows).sort_values("pct_change", ascending=True)
                if not pct_df.empty:
                    bar_fills = [
                        fin_bar_up_fill if val > 0 else fin_bar_down_fill
                        for val in pct_df["pct_change"]
                    ]
                    bar_borders = [
                        fin_bar_up_border if val > 0 else fin_bar_down_border
                        for val in pct_df["pct_change"]
                    ]
                    fig_fx_bar = go.Figure(
                        go.Bar(
                            x=pct_df["pct_change"],
                            y=pct_df["currency"],
                            orientation="h",
                            customdata=pct_df["rupiah_lengkap"],
                            text=[f"{v:+.2f}%" for v in pct_df["pct_change"]],
                            textposition="auto",
                            marker=dict(
                                color=bar_fills,
                                line=dict(color=bar_borders, width=1.6 if not is_dark_mode else 1.2),
                            ),
                            hovertemplate=(
                                "<b>1 %{y}</b> = <b>%{customdata}</b><br>"
                                "Perubahan periode ini: %{x:+.2f}%<extra></extra>"
                            ),
                        )
                    )
                    apply_chart_theme(fig_fx_bar, is_dark_mode)
                    fig_fx_bar.update_xaxes(
                        zeroline=True,
                        zerolinecolor="#1E293B" if not is_dark_mode else "#94A3B8",
                        zerolinewidth=2.0,
                    )
                    fig_fx_bar.update_layout(
                        xaxis_title="Perubahan (%)",
                        yaxis_title="Mata uang",
                        height=370,
                        margin=dict(l=14, r=18, t=12, b=16),
                    )
                    st.plotly_chart(
                        fig_fx_bar,
                        alt="Grafik batang persentase perubahan kurs mata uang asing terhadap Rupiah",
                    )


# ============================================================================
# BAGIAN 3: AUDIT PIPELINE & UNDUH DATA TERBUKA (BADGE UTUH & DIAGNOSTIK ERROR)
# ============================================================================

else:
    col_audit, col_export = st.columns([3, 2])

    with col_audit:
        with st.container(border=True):
            st.subheader(":material/history: Riwayat eksekusi otomatis ETL")
            st.caption(
                "Klik pada sel **Detail / Kode Error** atau **Ringkasan log** untuk membaca pesan diagnostik lengkap."
            )
            if etl_logs_df.empty:
                st.info("Belum ada riwayat log eksekusi ETL yang tercatat.", title="Log kosong")
            else:
                logs_display = etl_logs_df.copy()
                logs_display["status_badge"] = logs_display["status"].apply(
                    lambda s: [str(s).upper().strip()]
                )
                logs_display["error_reason"] = logs_display.apply(
                    lambda r: extract_etl_error_reason(r["status"], r.get("message")),
                    axis=1,
                )
                display_log_cols = [
                    "status_badge",
                    "error_reason",
                    "run_started_at",
                    "run_finished_at",
                    "env_rows_upserted",
                    "fx_rows_upserted",
                    "message",
                ]
                st.dataframe(
                    logs_display[display_log_cols],
                    hide_index=True,
                    column_config={
                        "status_badge": st.column_config.MultiselectColumn(
                            "Status",
                            help="Indikator keberhasilan pipeline ETL (SUCCESS = hijau, PARTIAL = oranye, FAILED = merah).",
                            options=ETL_STATUS_OPTIONS,
                            color=ETL_STATUS_COLORS,
                            width=135,
                        ),
                        "error_reason": st.column_config.TextColumn(
                            "Detail / Kode Error",
                            help="Penyebab singkat apabila eksekusi gagal (misal API Timeout, DNS / Network Unreachable, atau HTTP 502). Klik sel untuk detail penuh.",
                            width=210,
                        ),
                        "run_started_at": st.column_config.DatetimeColumn(
                            "Mulai (UTC)", format="DD MMM YYYY, HH:mm:ss", width=165
                        ),
                        "run_finished_at": st.column_config.DatetimeColumn(
                            "Selesai (UTC)", format="DD MMM YYYY, HH:mm:ss", width=165
                        ),
                        "env_rows_upserted": st.column_config.NumberColumn(
                            "Baris cuaca & AQI", format="%d"
                        ),
                        "fx_rows_upserted": st.column_config.NumberColumn(
                            "Baris kurs IDR", format="%d"
                        ),
                        "message": st.column_config.TextColumn(
                            "Ringkasan log",
                            help="Catatan lengkap jumlah baris yang diproses maupun pesan error dari tiap sumber API.",
                        ),
                    },
                    alt="Tabel log riwayat eksekusi otomatis pipeline ETL beserta kode diagnostik error",
                )

                failed_runs = logs_display[
                    logs_display["status"].astype(str).str.upper().isin(["FAILED", "PARTIAL"])
                ]
                if not failed_runs.empty:
                    latest_fail = failed_runs.iloc[0]
                    fail_time = pd.to_datetime(latest_fail["run_finished_at"]).strftime(
                        "%d %b %Y, %H:%M:%S UTC"
                    )
                    st.caption(
                        f":material/troubleshoot: **Diagnostik kegagalan terakhir ({fail_time}):** "
                        f"`{latest_fail['error_reason']}` — {latest_fail['message']}"
                    )

    with col_export:
        with st.container(border=True):
            st.subheader(":material/download: Unduh dataset terbuka (CSV)")
            st.markdown(
                "Masyarakat umum, jurnalis data, maupun peneliti lokal dapat mengunduh data bersih "
                "sesuai filter rentang waktu dan kota yang sedang aktif tanpa batasan akses."
            )
            env_csv_bytes = filtered_df.to_csv(index=False).encode("utf-8")
            st.download_button(
                label=f":material/download: Unduh data lingkungan ({len(filtered_df):,} baris CSV)",
                data=env_csv_bytes,
                file_name="data_publik_kualitas_udara_cuaca_indonesia.csv",
                mime="text/csv",
                width="stretch",
                key="download_env_csv",
            )

            if not fx_all_df.empty:
                fx_csv_bytes = fx_all_df.drop(columns=["date_dt"], errors="ignore").to_csv(
                    index=False
                ).encode("utf-8")
                st.download_button(
                    label=f":material/download: Unduh data kurs publik IDR ({len(fx_all_df):,} baris CSV)",
                    data=fx_csv_bytes,
                    file_name="data_publik_kurs_idr.csv",
                    mime="text/csv",
                    width="stretch",
                    key="download_fx_csv",
                )

    with st.container(border=True):
        st.subheader(":material/policy: Metodologi pembersihan & sumber data")
        st.table(
            {
                ":material/public: Sumber kualitas udara & cuaca": "Open-Meteo Public API (8 kota besar Indonesia, resolusi per jam)",
                ":material/payments: Sumber nilai tukar publik": "Frankfurter API — Bank Sentral Eropa (ECB Open Data)",
                ":material/cleaning_services: Validasi & pembersihan": "Deduplikasi `(timestamp, city)`, penapisan anomali sensor fisik, dan interpolasi linier maks. 3 jam",
                ":material/schedule: Jadwal otomasi": "GitHub Actions Cron setiap 6 jam (`0 */6 * * *`) dengan idempotent upsert",
            },
            border="horizontal",
            alt="Ringkasan metodologi dan sumber data terbuka",
        )
