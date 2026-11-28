"""
Antarmuka Dashboard Transparansi Data Publik (Phase 3).
Dibangun menggunakan Streamlit dan Plotly untuk menyajikan visualisasi interaktif
kualitas udara, cuaca perkotaan Indonesia, serta indikator kurs ekonomi publik.
"""

from __future__ import annotations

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

from src.config import AQI_CATEGORIES, INDONESIAN_CITIES, classify_aqi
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

AQI_COLOR_MAP: dict[str, str] = {
    label: color for _, _, label, color in AQI_CATEGORIES
}
AQI_COLOR_MAP["Tidak Diketahui"] = "#64748b"

TIME_RANGE_OPTIONS: dict[str, int | None] = {
    "24 jam terakhir": 1,
    "7 hari terakhir": 7,
    "30 hari terakhir": 30,
    "Semua data": None,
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


# ============================================================================
# HEADER & SIDEBAR CONTROLS
# ============================================================================

st.title(":material/monitoring: Community open-data & public transparency dashboard")
st.caption(
    "Pemantauan otomatis kualitas udara perkotaan, kondisi cuaca, dan indikator kurs ekonomi publik "
    "berbasis API terbuka untuk masyarakat umum dan peneliti lokal."
)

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

    selected_range_label = st.segmented_control(
        "Rentang waktu",
        options=list(TIME_RANGE_OPTIONS.keys()),
        default="7 hari terakhir",
        key="time_range_selector",
    )
    if not selected_range_label:
        selected_range_label = "7 hari terakhir"

    selected_metric_key = st.selectbox(
        "Metrik lingkungan utama",
        options=list(METRIC_CATALOG.keys()),
        format_func=lambda k: str(METRIC_CATALOG[k]["label"]),
        index=0,
        key="primary_metric_selector",
    )

    selected_cities = st.multiselect(
        "Kota pemantauan",
        options=available_cities,
        default=available_cities,
        key="city_multiselect",
    )

    agg_granularity = st.segmented_control(
        "Resolusi grafik tren",
        options=["Per jam", "Rata-rata harian"],
        default="Rata-rata harian" if TIME_RANGE_OPTIONS[selected_range_label] in (30, None) else "Per jam",
        key="granularity_selector",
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
# NAVIGASI TOPIK DATA PUBLIK
# ============================================================================

active_section = st.segmented_control(
    "Kategori transparansi publik",
    options=[
        ":material/air: Kualitas udara & cuaca kota",
        ":material/currency_exchange: Kurs ekonomi publik (IDR)",
        ":material/verified: Audit pipeline & unduh data",
    ],
    default=":material/air: Kualitas udara & cuaca kota",
    key="domain_view_selector",
)
if not active_section:
    active_section = ":material/air: Kualitas udara & cuaca kota"

# ============================================================================
# BAGIAN 1: KUALITAS UDARA & CUACA KOTA INDONESIA
# ============================================================================

if active_section == ":material/air: Kualitas udara & cuaca kota":
    current_series = filtered_df[selected_metric_key].dropna()
    prev_series = (
        prev_period_df[selected_metric_key].dropna()
        if not prev_period_df.empty and selected_metric_key in prev_period_df.columns
        else pd.Series(dtype=float)
    )

    avg_val = float(current_series.mean()) if not current_series.empty else 0.0
    max_val = float(current_series.max()) if not current_series.empty else 0.0
    min_val = float(current_series.min()) if not current_series.empty else 0.0

    prev_avg = float(prev_series.mean()) if not prev_series.empty else None
    prev_max = float(prev_series.max()) if not prev_series.empty else None

    avg_delta, avg_delta_desc = format_pct_delta(avg_val, prev_avg)
    max_delta, max_delta_desc = format_pct_delta(max_val, prev_max)

    # Sparkline harian untuk KPI cards
    daily_spark = (
        filtered_df.groupby("date", as_index=False)[selected_metric_key]
        .mean()
        .sort_values("date")[selected_metric_key]
        .dropna()
        .round(2)
        .tolist()
    )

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

    # FR-3.3: Ringkasan Metrik Utama (KPI Cards)
    kpi_cols = st.columns(4)
    with kpi_cols[0]:
        st.metric(
            label=f"Rata-rata ({selected_range_label})",
            value=f"{avg_val:.1f} {metric_unit}",
            delta=avg_delta,
            delta_description=avg_delta_desc,
            delta_color=delta_color_mode,
            border=True,
            chart_data=daily_spark if len(daily_spark) >= 2 else None,
            chart_type="line",
        )
    with kpi_cols[1]:
        st.metric(
            label=f"Nilai puncak ({selected_range_label})",
            value=f"{max_val:.1f} {metric_unit}",
            delta=max_delta,
            delta_description=max_delta_desc,
            delta_color=delta_color_mode,
            border=True,
        )
    with kpi_cols[2]:
        if highest_city_row is not None:
            st.metric(
                label="Tertinggi saat ini",
                value=f"{highest_city_row['city']} ({highest_city_row[selected_metric_key]:.1f} {metric_unit})",
                delta=str(highest_city_row["aqi_category"]),
                delta_color="off",
                border=True,
            )
        else:
            st.metric(label="Tertinggi saat ini", value="-", border=True)
    with kpi_cols[3]:
        if lowest_city_row is not None:
            st.metric(
                label="Terendah saat ini",
                value=f"{lowest_city_row['city']} ({lowest_city_row[selected_metric_key]:.1f} {metric_unit})",
                delta=f"Min periode: {min_val:.1f} {metric_unit}",
                delta_color="off",
                border=True,
            )
        else:
            st.metric(label="Terendah saat ini", value="-", border=True)

    # FR-3.2: Grafik Garis Interaktif Deret Waktu (Plotly Line Chart dengan Zoom & Hover Tooltips)
    with st.container(border=True):
        st.subheader(f":material/show_chart: Tren deret waktu — {metric_label}")
        st.caption(
            "Gunakan fitur tarik-area untuk memperbesar (*zoom*), klik legenda kota untuk menyembunyikan/menampilkan seri, "
            "atau geser pengatur rentang bawah untuk inspeksi detail."
        )

        if agg_granularity == "Rata-rata harian":
            plot_ts_df = (
                filtered_df.groupby(["date", "city"], as_index=False)[selected_metric_key]
                .mean()
                .rename(columns={"date": "waktu"})
            )
            plot_ts_df["waktu"] = pd.to_datetime(plot_ts_df["waktu"])
        else:
            plot_ts_df = filtered_df[["timestamp", "city", selected_metric_key]].rename(
                columns={"timestamp": "waktu"}
            )

        plot_ts_df = plot_ts_df.sort_values(["city", "waktu"])

        fig_line = px.line(
            plot_ts_df,
            x="waktu",
            y=selected_metric_key,
            color="city",
            labels={
                "waktu": "Waktu observasi (WIB)",
                selected_metric_key: f"{metric_label} ({metric_unit})",
                "city": "Kota",
            },
        )
        fig_line.update_traces(
            mode="lines",
            hovertemplate="<b>%{fullData.name}</b>: %{y:.2f} " + metric_unit + "<extra></extra>",
        )

        threshold_val = float(metric_info["threshold"])
        threshold_lbl = str(metric_info["threshold_label"])
        fig_line.add_hline(
            y=threshold_val,
            line_dash="dash",
            line_color="#ef4444",
            annotation_text=threshold_lbl,
            annotation_position="top left",
        )
        fig_line.update_layout(
            hovermode="x unified",
            margin=dict(l=16, r=16, t=24, b=16),
            height=430,
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
            xaxis=dict(rangeslider=dict(visible=True, thickness=0.06)),
        )
        st.plotly_chart(
            fig_line,
            alt=f"Grafik garis tren {metric_label} antar kota di Indonesia",
        )

    # Baris 2: Grafik Batang Perbandingan Kota & Peta Sebaran Geografis
    col_bar, col_map = st.columns(2)

    with col_bar:
        with st.container(border=True):
            st.subheader(":material/bar_chart: Perbandingan rata-rata & puncak antar kota")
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
                hovertemplate=(
                    "<b>%{y}</b> (%{customdata[0]})<br>"
                    "Rata-rata: %{x:.2f} " + metric_unit + "<br>"
                    "Nilai puncak: %{customdata[1]:.2f} " + metric_unit + "<br>"
                    "Status udara rata-rata: %{customdata[2]}<extra></extra>"
                )
            )
            fig_bar.update_layout(
                margin=dict(l=12, r=12, t=20, b=12),
                height=390,
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
            )
            st.plotly_chart(
                fig_bar,
                alt=f"Grafik batang perbandingan rata-rata {metric_label} di tiap kota",
            )

    with col_map:
        with st.container(border=True):
            st.subheader(":material/map: Peta sebaran kondisi terkini kota Indonesia")
            map_df = latest_per_city.dropna(subset=["latitude", "longitude"]).copy()
            map_df["marker_size"] = (
                map_df["us_aqi"].fillna(25.0).clip(lower=15.0, upper=250.0)
            )

            fig_map = px.scatter_map(
                map_df,
                lat="latitude",
                lon="longitude",
                color="aqi_category",
                size="marker_size",
                size_max=28,
                hover_name="city",
                color_discrete_map=AQI_COLOR_MAP,
                custom_data=[
                    "province",
                    "us_aqi",
                    "pm2_5",
                    "temperature_2m",
                    "relative_humidity_2m",
                    "aqi_category",
                ],
                zoom=3.8,
                center={"lat": -2.5, "lon": 113.5},
                map_style="carto-positron",
            )
            fig_map.update_traces(
                hovertemplate=(
                    "<b>%{hovertext}</b> (%{customdata[0]})<br>"
                    "Status udara: <b>%{customdata[5]}</b><br>"
                    "US AQI: %{customdata[1]:.0f} | PM2.5: %{customdata[2]:.1f} µg/m³<br>"
                    "Suhu: %{customdata[3]:.1f} °C | Kelembapan: %{customdata[4]:.0f}%<extra></extra>"
                )
            )
            fig_map.update_layout(
                margin=dict(l=0, r=0, t=20, b=0),
                height=390,
                legend=dict(
                    title="",
                    orientation="h",
                    yanchor="bottom",
                    y=1.01,
                    xanchor="left",
                    x=0,
                ),
            )
            st.plotly_chart(
                fig_map,
                alt="Peta sebaran kualitas udara dan cuaca terkini di kota-kota besar Indonesia",
            )

    # Ringkasan Tabel Kondisi Terkini Seluruh Kota Terpilih
    with st.container(border=True):
        st.subheader(":material/table_chart: Ringkasan indikator terbaru per kota")
        latest_display = latest_per_city[
            [
                "city",
                "province",
                "timestamp",
                "aqi_category",
                "us_aqi",
                "pm2_5",
                "pm10",
                "temperature_2m",
                "relative_humidity_2m",
                "precipitation",
                "wind_speed_10m",
            ]
        ].sort_values("us_aqi", ascending=False)

        st.dataframe(
            latest_display,
            hide_index=True,
            column_config={
                "city": st.column_config.TextColumn("Kota"),
                "province": st.column_config.TextColumn("Provinsi"),
                "timestamp": st.column_config.DatetimeColumn(
                    "Waktu observasi", format="DD MMM YYYY, HH:mm"
                ),
                "aqi_category": st.column_config.TextColumn("Kategori udara"),
                "us_aqi": st.column_config.ProgressColumn(
                    "US AQI", format="%.0f", min_value=0, max_value=200
                ),
                "pm2_5": st.column_config.NumberColumn("PM2.5 (µg/m³)", format="%.1f"),
                "pm10": st.column_config.NumberColumn("PM10 (µg/m³)", format="%.1f"),
                "temperature_2m": st.column_config.NumberColumn("Suhu (°C)", format="%.1f"),
                "relative_humidity_2m": st.column_config.NumberColumn("Kelembapan (%)", format="%.0f"),
                "precipitation": st.column_config.NumberColumn("Curah hujan (mm)", format="%.1f"),
                "wind_speed_10m": st.column_config.NumberColumn("Angin (km/jam)", format="%.1f"),
            },
            alt="Tabel indikator kualitas udara dan cuaca terbaru untuk setiap kota",
        )


# ============================================================================
# BAGIAN 2: INDIKATOR KURS EKONOMI PUBLIK (IDR)
# ============================================================================

elif active_section == ":material/currency_exchange: Kurs ekonomi publik (IDR)":
    if fx_all_df.empty:
        st.info(
            "Data nilai tukar publik belum tersedia di database.",
            title="Data kurs kosong",
            icon=":material/info:",
        )
    else:
        fx_max_dt = fx_all_df["date_dt"].max()
        fx_window_days = days_window if days_window is not None else 90
        # Untuk kurs harian pasar kerja, minimal gunakan jendela 7 hari bila filter "24 jam terakhir" dipilih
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
        )
        if not selected_ccy:
            selected_ccy = currencies_avail[:1]

        # KPI Cards untuk 4 mata uang terpilih teratas
        fx_kpi_cols = st.columns(min(4, len(selected_ccy)))
        for idx, ccy in enumerate(selected_ccy[:4]):
            ccy_rows = fx_filtered[fx_filtered["currency"] == ccy].sort_values("date_dt")
            if not ccy_rows.empty:
                latest_rate = float(ccy_rows.iloc[-1]["idr_per_unit"])
                first_rate = float(ccy_rows.iloc[0]["idr_per_unit"])
                fx_delta, fx_desc = format_pct_delta(latest_rate, first_rate)
                spark_vals = ccy_rows["idr_per_unit"].round(2).tolist()
                with fx_kpi_cols[idx]:
                    st.metric(
                        label=f"1 {ccy} dalam Rupiah",
                        value=f"Rp {latest_rate:,.2f}",
                        delta=fx_delta,
                        delta_description=f"selama {len(ccy_rows)} hari bursa",
                        delta_color="inverse",
                        border=True,
                        chart_data=spark_vals if len(spark_vals) >= 2 else None,
                        chart_type="line",
                    )

        col_fx_trend, col_fx_change = st.columns([3, 2])

        with col_fx_trend:
            with st.container(border=True):
                focus_ccy = st.selectbox(
                    "Fokus tren detail mata uang",
                    options=selected_ccy,
                    index=0,
                    key="fx_focus_select",
                )
                focus_df = fx_filtered[fx_filtered["currency"] == focus_ccy].sort_values("date_dt")
                fig_fx = go.Figure()
                fig_fx.add_trace(
                    go.Scatter(
                        x=focus_df["date_dt"],
                        y=focus_df["idr_per_unit"],
                        mode="lines+markers",
                        name=f"{focus_ccy}/IDR",
                        hovertemplate="Tanggal: %{x|%d %b %Y}<br>Kurs: <b>Rp %{y:,.2f}</b><extra></extra>",
                    )
                )
                fig_fx.update_layout(
                    title=f"Pergerakan nilai tukar 1 {focus_ccy} terhadap Rupiah (IDR)",
                    xaxis_title="Tanggal publikasi ECB",
                    yaxis_title="Rupiah (IDR)",
                    hovermode="x unified",
                    height=380,
                    margin=dict(l=16, r=16, t=44, b=16),
                )
                st.plotly_chart(
                    fig_fx,
                    alt=f"Grafik garis tren nilai tukar {focus_ccy} terhadap Rupiah",
                )

        with col_fx_change:
            with st.container(border=True):
                st.subheader(":material/trending_up: Perubahan relatif periode ini (%)")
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
                                "latest_idr": round(end_v, 2),
                            }
                        )
                pct_df = pd.DataFrame(pct_rows).sort_values("pct_change", ascending=True)
                if not pct_df.empty:
                    fig_fx_bar = px.bar(
                        pct_df,
                        x="pct_change",
                        y="currency",
                        orientation="h",
                        custom_data=["latest_idr"],
                        labels={"pct_change": "Perubahan (%)", "currency": "Mata uang"},
                    )
                    fig_fx_bar.update_traces(
                        hovertemplate="<b>1 %{y}</b> = Rp %{customdata[0]:,.2f}<br>Perubahan: %{x:+.2f}%<extra></extra>"
                    )
                    fig_fx_bar.update_layout(
                        height=380,
                        margin=dict(l=12, r=12, t=20, b=12),
                    )
                    st.plotly_chart(
                        fig_fx_bar,
                        alt="Grafik batang persentase perubahan kurs mata uang asing terhadap Rupiah",
                    )


# ============================================================================
# BAGIAN 3: AUDIT PIPELINE & UNDUH DATA TERBUKA
# ============================================================================

else:
    col_audit, col_export = st.columns([3, 2])

    with col_audit:
        with st.container(border=True):
            st.subheader(":material/history: Riwayat eksekusi otomatis ETL")
            st.caption(
                "Catatan audit transparan setiap kali pipeline terjadwal mengambil dan membersihkan data publik."
            )
            if etl_logs_df.empty:
                st.info("Belum ada riwayat log eksekusi ETL yang tercatat.", title="Log kosong")
            else:
                st.dataframe(
                    etl_logs_df,
                    hide_index=True,
                    column_config={
                        "id": None,
                        "run_started_at": st.column_config.DatetimeColumn(
                            "Mulai (UTC)", format="DD MMM YYYY, HH:mm:ss"
                        ),
                        "run_finished_at": st.column_config.DatetimeColumn(
                            "Selesai (UTC)", format="DD MMM YYYY, HH:mm:ss"
                        ),
                        "status": st.column_config.TextColumn("Status"),
                        "env_rows_upserted": st.column_config.NumberColumn(
                            "Baris cuaca & AQI", format="%d"
                        ),
                        "fx_rows_upserted": st.column_config.NumberColumn(
                            "Baris kurs IDR", format="%d"
                        ),
                        "message": st.column_config.TextColumn("Ringkasan"),
                    },
                    alt="Tabel log riwayat eksekusi otomatis pipeline ETL",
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
