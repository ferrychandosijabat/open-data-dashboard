# Community Open-Data Aggregator & Public Transparency Dashboard

Platform agregasi dan visualisasi data publik terbuka otomatis berbasis **Zero-Cost Infrastructure** (100% gratis tanpa biaya server bulanan). Proyek ini secara terjadwal menarik, membersihkan, dan memvalidasi data kualitas udara, laporan cuaca, serta kurs mata uang publik di Indonesia dari API terbuka untuk disajikan melalui dashboard interaktif yang ramah bagi masyarakat umum maupun peneliti lokal.

---

## Arsitektur Sistem

```text
[GitHub Actions Cron (Setiap 6 Jam)]
                │
                ▼
     [ETL Worker: src/fetcher.py]
  Extract (Open-Meteo & Frankfurter API)
  Transform (Pandas Cleaning & Dedup)
                │
                ▼
 [Storage: Supabase PostgreSQL / SQLite]
                │
                ▼
   [Streamlit + Plotly: src/app.py]
    (Filter Waktu, KPI Cards, Grafik, Peta)
```

### Sumber Data Publik Terbuka (Tanpa API Key)
1. **Kualitas Udara Perkotaan (`Open-Meteo Air Quality API`):** US AQI, $\text{PM}_{2.5}$, $\text{PM}_{10}$, $\text{CO}$, $\text{NO}_2$, $\text{O}_3$, dan Indeks UV per jam di 8 kota besar Indonesia (*Jakarta, Surabaya, Bandung, Medan, Semarang, Makassar, Yogyakarta, Denpasar*).
2. **Cuaca Publik (`Open-Meteo Forecast/Historical API`):** Suhu udara ($^\circ\text{C}$), kelembapan relatif (%), curah hujan (mm), dan kecepatan angin (km/jam).
3. **Indikator Kurs Ekonomi Publik (`Frankfurter ECB Open Data`):** Tren harian nilai tukar Rupiah (`IDR`) terhadap mata uang mitra dagang utama (`USD`, `EUR`, `SGD`, `JPY`, `CNY`, `MYR`, `AUD`).

---

## Struktur Direktori

```text
open-data-dashboard/
├── .github/
│   └── workflows/
│       └── scraper_cron.yml    # GitHub Actions jadwal otomatis (setiap 6 jam)
├── .streamlit/
│   └── config.toml             # Konfigurasi tema bersih & responsif Streamlit
├── data/
│   └── public_data.db          # Database SQLite lokal / Git-backed
├── src/
│   ├── __init__.py
│   ├── config.py               # Konfigurasi endpoint API, daftar kota & koneksi DB
│   ├── database.py             # Skema SQLAlchemy 2.0 & fungsi idempotent upsert
│   ├── fetcher.py              # Skrip ETL pengambil & pembersih data (Phase 1 & 2)
│   └── app.py                  # Antarmuka dashboard Streamlit & Plotly (Phase 3)
├── tests/
│   └── test_etl_and_db.py      # Pengujian unit pembersihan data & upsert database
├── .env.example                # Template variabel lingkungan opsional (Supabase)
├── requirements.txt            # Daftar dependensi Python
└── README.md                   # Dokumentasi & panduan deployment gratis
```

---

## Cara Menjalankan secara Lokal

### 1. Persiapan Lingkungan Python (3.11+)
```bash
python -m venv .venv

# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1

# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Menjalankan Pipeline ETL (Mengambil & Membersihkan Data)
Secara bawaan (tanpa konfigurasi `.env`), skrip akan menyimpan data bersih ke database SQLite lokal `data/public_data.db`:
```bash
python src/fetcher.py --past-days 31 --currency-days 90
```

### 3. Menjalankan Dashboard Interaktif
```bash
streamlit run src/app.py
```

---

## Panduan Deployment 100% Gratis (Cloud Free Tier)

Anda dapat memilih **salah satu dari dua mode penyimpanan gratis** berikut:

### Opsi A: Mode Zero-Account (GitHub Actions + SQLite + Streamlit Cloud)
Tidak memerlukan akun database eksternal sama sekali:
1. Unggah (*push*) repositori ini ke **GitHub** (repositori publik mendapatkan kuota GitHub Actions gratis tak terbatas / 2.000 menit untuk privat).
2. Buka tab **Actions** di GitHub $\rightarrow$ pilih **Automated Public Open-Data ETL Cron** $\rightarrow$ klik **Run workflow** untuk pembaruan perdana. GitHub Actions akan menjalankan `src/fetcher.py` setiap 6 jam dan memperbarui `data/public_data.db` secara otomatis.
3. Buka [share.streamlit.io](https://share.streamlit.io), hubungkan repositori GitHub Anda, pilih `src/app.py` sebagai *Main file path*, lalu klik **Deploy**.

### Opsi B: Mode Cloud Database (GitHub Actions + Supabase Free Tier + Streamlit Cloud)
Direkomendasikan untuk skala data jangka panjang tanpa melakukan *commit* berkas `.db` ke Git:
1. Buat proyek gratis di [Supabase](https://supabase.com) $\rightarrow$ buka **Project Settings > Database > Connection String (URI / Session Pooler)** dan salin URI PostgreSQL Anda:
   ```text
   postgresql://postgres.[PROJECT-REF]:[PASSWORD]@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres
   ```
2. Di repositori GitHub Anda, buka **Settings > Secrets and variables > Actions** $\rightarrow$ tambahkan *New repository secret* bernama `DATABASE_URL` berisi URI Supabase tersebut. Ketika `DATABASE_URL` terdeteksi, workflow `.github/workflows/scraper_cron.yml` otomatis menyimpan data ke Supabase dan melewati *commit* file SQLite.
3. Di **Streamlit Community Cloud** $\rightarrow$ **App Settings > Secrets**, tambahkan konfigurasi berikut:
   ```toml
   DATABASE_URL = "postgresql://postgres.[PROJECT-REF]:[PASSWORD]@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"
   ```
4. Dashboard akan langsung membaca data terbaru dari Supabase secara *real-time*!
