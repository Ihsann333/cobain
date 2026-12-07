import re
from pathlib import Path

import pandas as pd
import plotly.express as px
import requests
import streamlit as st

st.set_page_config(
    page_title="AkutuStocks · Dashboard Stok",
    page_icon="📦",
    layout="wide",
)

APP_DIR = Path(__file__).parent
DATA_DIR = APP_DIR / "data"
TODAY = pd.Timestamp.today().normalize()
BATAS_HARI_CEK = 30
PALET = ["#4F46E5", "#06B6D4", "#F59E0B", "#10B981", "#EF4444", "#8B5CF6", "#EC4899", "#64748B"]
WARNA_STATUS = {"Aman": "#10B981", "Menipis": "#F59E0B", "Habis": "#EF4444"}

# API_URL harus sudah termasuk prefix, misalnya https://api-akutustocks.domain.com/api/v1
# Dipakai hanya untuk tab "Selisih Stok". Isi lewat Secrets (st.secrets["API_URL"]).
try:
    API_URL = st.secrets["API_URL"]
except Exception:
    API_URL = None


# ---------- Tampilan (CSS) ----------
st.markdown(
    """
    <style>
    .block-container {padding-top: 2rem; padding-bottom: 3rem; max-width: 1400px;}
    h1 {font-size: 1.9rem !important; font-weight: 700 !important; letter-spacing: -0.5px;}
    h3 {font-size: 1.05rem !important; font-weight: 600 !important;}

    /* Kartu KPI */
    div[data-testid="stMetric"] {
        background: rgba(128,128,128,0.07);
        border: 1px solid rgba(128,128,128,0.22);
        border-left: 4px solid #4F46E5;
        border-radius: 12px;
        padding: 14px 18px;
    }
    div[data-testid="stMetric"] label p {font-size: 0.82rem; opacity: 0.75;}
    div[data-testid="stMetricValue"] {font-size: 1.7rem; font-weight: 700;}

    /* Tab */
    button[data-baseweb="tab"] {padding: 10px 18px; font-weight: 600;}

    /* Ringkasan filter (chip) */
    .chip {
        display: inline-block; padding: 3px 12px; margin: 0 6px 6px 0;
        border-radius: 999px; font-size: 0.78rem;
        background: rgba(79,70,229,0.12); color: inherit;
        border: 1px solid rgba(79,70,229,0.3);
    }
    .subjudul {opacity: 0.7; margin-top: -8px; margin-bottom: 14px;}
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------- Helper tampilan ----------
def tampil_df(df: pd.DataFrame, **kwargs):
    try:
        st.dataframe(df, hide_index=True, width="stretch", **kwargs)
    except TypeError:  # Streamlit versi lama
        st.dataframe(df, hide_index=True, use_container_width=True, **kwargs)


def tampil_chart(fig, tinggi: int = 360):
    fig.update_layout(
        height=tinggi,
        margin=dict(l=8, r=8, t=48, b=8),
        title_font_size=15,
        legend=dict(orientation="h", yanchor="bottom", y=-0.28, xanchor="left", x=0, title_text=""),
        colorway=PALET,
    )
    try:
        st.plotly_chart(fig, width="stretch")
    except TypeError:
        st.plotly_chart(fig, use_container_width=True)


def kartu(judul: str):
    """Pembungkus kartu bergaris untuk satu grafik/tabel."""
    box = st.container(border=True)
    box.markdown(f"**{judul}**")
    return box


# ---------- Helper waktu, kategori & akses data ----------
def to_naive_dt(series: pd.Series) -> pd.Series:
    dt = pd.to_datetime(series, errors="coerce", utc=True)
    return dt.dt.tz_localize(None)


def pecah_kategori(nilai) -> tuple[str, str]:
    """Pecah isi kolom `kategori` menjadi (kategori utama, subkategori).

    Kolom kategori di data kasir berisi nama koleksi, mis. "Femme Footwear Trailblazer".
    Dua kata pertama = kategori utama ("Femme Footwear"), sisanya = subkategori ("Trailblazer").
    Nama dua kata atau kurang (mis. "Kaos Kaki") dianggap kategori utama tanpa subkategori.
    """
    if nilai is None or pd.isna(nilai):
        return "Tanpa kategori", "Umum"
    teks = " ".join(str(nilai).split())
    if not teks or teks.lower() in {"nan", "none"}:
        return "Tanpa kategori", "Umum"
    kata = teks.split(" ")
    if len(kata) <= 2:
        return teks, "Umum"
    return " ".join(kata[:2]), " ".join(kata[2:])


def tambah_kolom_kategori(df: pd.DataFrame, kolom_sumber: str) -> pd.DataFrame:
    hasil = df[kolom_sumber].map(pecah_kategori)
    df = df.copy()
    df["kategori"] = hasil.str[0]
    df["subkategori"] = hasil.str[1]
    return df


def cari_file(nama: str):
    for folder in (DATA_DIR, APP_DIR):
        p = folder / nama
        if p.exists():
            return p
    return None


@st.cache_data(ttl=60, show_spinner=False)
def fetch_json(endpoint: str) -> dict:
    res = requests.get(f"{API_URL.rstrip('/')}{endpoint}", timeout=10)
    res.raise_for_status()
    return res.json()


@st.cache_data(ttl=60, show_spinner=False)
def read_csv(path: str) -> pd.DataFrame:
    return pd.read_csv(path, encoding="utf-8-sig")


@st.cache_data(ttl=60, show_spinner=False)
def load_local():
    master_path = cari_file("barang_master_akutustocks.csv")
    stok_path = cari_file("stok_barang_akutustocks.csv")

    if master_path is None or stok_path is None:
        master_empty = pd.DataFrame(columns=["kode_barang", "nama_barang", "id_kategori", "minimum_stok"])
        stok_empty = pd.DataFrame(columns=[
            "kode_barang", "id_gudang", "gudang", "letak_rak",
            "jumlah_stok", "tanggal_pengecekan_terakhir",
        ])
        return master_empty, stok_empty

    master = read_csv(str(master_path))
    master = master[["kode_barang", "nama_barang", "id_kategori", "minimum_stok"]].drop_duplicates("kode_barang")
    stok = read_csv(str(stok_path))
    stok["tanggal_pengecekan_terakhir"] = to_naive_dt(stok["tanggal_pengecekan_terakhir"])
    stok["gudang"] = "Gudang " + stok["id_gudang"].astype(str)
    return master, stok


@st.cache_data(ttl=60, show_spinner=False)
def load_kasir() -> pd.DataFrame:
    cols = ["batch", "kode_barang", "nama_barang_kasir", "stok_kasir", "kategori_raw"]
    # Dukung data/kasir/*.csv maupun data_import_kasir*.csv di folder data/ atau folder app
    files = {}
    for pola_folder, pola in ((DATA_DIR / "kasir", "*.csv"), (DATA_DIR, "data_import_kasir*.csv"), (APP_DIR, "data_import_kasir*.csv")):
        if pola_folder.exists():
            for f in pola_folder.glob(pola):
                files[f.resolve()] = f
    frames = []
    for f in sorted(files.values()):
        df = read_csv(str(f)).rename(columns={
            "data_kode_barang": "kode_barang",
            "data_nama_barang": "nama_barang_kasir",
            "data_stok": "stok_kasir",
            "kategori": "kategori_raw",
        })
        df["batch"] = f.stem
        for c in cols:
            if c not in df.columns:
                df[c] = pd.NA
        frames.append(df[cols])
    if not frames:
        return tambah_kolom_kategori(pd.DataFrame(columns=cols), "kategori_raw")
    return tambah_kolom_kategori(pd.concat(frames, ignore_index=True), "kategori_raw")


def bangun_master_csv(master_csv: pd.DataFrame, kasir: pd.DataFrame) -> pd.DataFrame:
    """Gabungkan master barang dengan kolom `kategori` dari data kasir."""
    kolom = ["kode_barang", "nama_barang", "kategori", "subkategori", "minimum_stok"]
    if master_csv.empty or "kode_barang" not in master_csv.columns:
        return pd.DataFrame(columns=kolom)

    m = master_csv.copy()
    peta_kode = (
        kasir.dropna(subset=["kategori_raw"]).drop_duplicates("kode_barang")
        .set_index("kode_barang")["kategori_raw"]
        if not kasir.empty else pd.Series(dtype=str)
    )
    m["kategori_raw"] = m["kode_barang"].map(peta_kode)

    # Barang yang tidak ada di kasir: pinjam nama kategori dari barang lain dengan id_kategori sama
    if "id_kategori" in m.columns:
        peta_id = (
            m.dropna(subset=["kategori_raw"]).drop_duplicates("id_kategori")
            .set_index("id_kategori")["kategori_raw"]
        )
        m["kategori_raw"] = m["kategori_raw"].fillna(m["id_kategori"].map(peta_id))

    m = tambah_kolom_kategori(m, "kategori_raw")
    return m[kolom]


def parse_batch_date(nama: str):
    m = re.search(r"(\d{4})[-_]?(\d{2})[-_]?(\d{2})", nama)
    if not m:
        return pd.NaT
    try:
        return pd.Timestamp(f"{m[1]}-{m[2]}-{m[3]}")
    except ValueError:
        return pd.NaT


def terapkan_filter(stok: pd.DataFrame, f: dict, dengan_periode: bool = True) -> pd.DataFrame:
    if stok.empty:
        return stok.copy()
    df = stok[stok["gudang"].isin(f["gudang"]) & stok["kategori"].isin(f["kategori"])].copy()
    if f["subkategori"]:
        df = df[df["subkategori"].isin(f["subkategori"])]
    if f["cari"]:
        kata = f["cari"]
        df = df[
            df["nama_barang"].str.contains(kata, case=False, na=False, regex=False)
            | df["kode_barang"].str.contains(kata, case=False, na=False, regex=False)
        ]
    if dengan_periode and not f["semua_periode"] and "tanggal_pengecekan_terakhir" in df.columns:
        tgl_col = to_naive_dt(df["tanggal_pengecekan_terakhir"])
        if tgl_col.notna().any():
            df = df[
                tgl_col.isna()
                | tgl_col.between(f["start"], f["end"] + pd.Timedelta(days=1) - pd.Timedelta(seconds=1))
            ]
    return df


def hitung_status(master: pd.DataFrame, stok: pd.DataFrame) -> pd.DataFrame:
    """Tambahkan minimum_stok, status (Aman/Menipis/Habis) dan hari_sejak_cek ke data stok."""
    df = stok.copy()
    df["jumlah_stok"] = pd.to_numeric(df["jumlah_stok"], errors="coerce").fillna(0)
    df = df.drop(columns=["minimum_stok"], errors="ignore")
    if not master.empty and {"kode_barang", "minimum_stok"} <= set(master.columns):
        df = df.merge(master[["kode_barang", "minimum_stok"]].drop_duplicates("kode_barang"), on="kode_barang", how="left")
    if "minimum_stok" not in df.columns:
        df["minimum_stok"] = 0
    df["minimum_stok"] = pd.to_numeric(df["minimum_stok"], errors="coerce").fillna(0)

    df["status"] = "Aman"
    df.loc[df["jumlah_stok"] <= df["minimum_stok"], "status"] = "Menipis"
    df.loc[df["jumlah_stok"] <= 0, "status"] = "Habis"
    df["hari_sejak_cek"] = (TODAY - to_naive_dt(df["tanggal_pengecekan_terakhir"])).dt.days
    return df


# ---------- Tab 1: Ringkasan ----------
def tab_ringkasan(df: pd.DataFrame):
    kiri, kanan = st.columns([2, 1])

    with kiri:
        with kartu("Jumlah barang dicek tiap minggu"):
            t = df.assign(_tgl=to_naive_dt(df["tanggal_pengecekan_terakhir"])).dropna(subset=["_tgl"])
            if t.empty:
                st.info("Data ini belum punya tanggal pengecekan.")
            else:
                t["minggu"] = t["_tgl"].dt.to_period("W").dt.start_time
                tren = t.groupby(["minggu", "gudang"], as_index=False).size().rename(columns={"size": "jumlah_cek"})
                fig = px.line(
                    tren, x="minggu", y="jumlah_cek", color="gudang", markers=True,
                    labels={"minggu": "Minggu", "jumlah_cek": "Barang dicek", "gudang": "Gudang"},
                )
                tampil_chart(fig, 340)

    with kanan:
        with kartu("Kondisi stok"):
            s = df["status"].value_counts().reindex(["Aman", "Menipis", "Habis"]).fillna(0).reset_index()
            s.columns = ["status", "jumlah"]
            fig = px.pie(s, names="status", values="jumlah", hole=0.58, color="status", color_discrete_map=WARNA_STATUS)
            fig.update_traces(textinfo="percent+label", textposition="outside")
            fig.update_layout(showlegend=False)
            tampil_chart(fig, 340)

    kiri, kanan = st.columns(2)
    with kiri:
        with kartu("Stok per kategori"):
            k = df.groupby("kategori", as_index=False)["jumlah_stok"].sum().sort_values("jumlah_stok")
            fig = px.bar(k, x="jumlah_stok", y="kategori", orientation="h", text="jumlah_stok",
                         labels={"jumlah_stok": "Total stok", "kategori": ""})
            fig.update_traces(texttemplate="%{text:,.0f}", marker_color=PALET[0])
            tampil_chart(fig, 300)
    with kanan:
        with kartu("Stok per gudang"):
            g = df.groupby("gudang", as_index=False)["jumlah_stok"].sum()
            fig = px.bar(g, x="gudang", y="jumlah_stok", text="jumlah_stok", color="gudang",
                         labels={"jumlah_stok": "Total stok", "gudang": ""})
            fig.update_traces(texttemplate="%{text:,.0f}")
            fig.update_layout(showlegend=False)
            tampil_chart(fig, 300)


# ---------- Tab 2: Gudang & rak ----------
def tab_gudang_rak(df: pd.DataFrame):
    kiri, kanan = st.columns([1, 1.4])

    with kiri:
        with kartu("Stok di tiap gudang"):
            g = df.groupby("gudang", as_index=False).agg(
                total_unit=("jumlah_stok", "sum"),
                sku_kosong=("status", lambda s: int((s == "Habis").sum())),
            )
            total_all = g["total_unit"].sum()
            g["porsi"] = (g["total_unit"] / total_all * 100).round(1) if total_all > 0 else 0.0
            fig = px.pie(g, names="gudang", values="total_unit", hole=0.5)
            fig.update_traces(textinfo="percent+label")
            fig.update_layout(showlegend=False)
            tampil_chart(fig, 290)
            tampil_df(
                g.rename(columns={"gudang": "Gudang", "total_unit": "Total stok", "sku_kosong": "Barang habis", "porsi": "Porsi"}),
                column_config={"Porsi": st.column_config.ProgressColumn("Porsi", format="%.1f%%", min_value=0, max_value=100)},
            )

    with kanan:
        with kartu("Stok per lorong rak"):
            if "letak_rak" not in df.columns or df["letak_rak"].replace("", pd.NA).dropna().empty:
                st.info("Data lokasi rak belum tersedia.")
                return
            r = df.assign(lorong=pd.to_numeric(df["letak_rak"].astype(str).str.extract(r"^[A-Z](\d+)-")[0])).dropna(subset=["lorong"])
            if r.empty:
                st.info("Format kode rak tidak dikenali (contoh yang benar: A18-2).")
                return
            r["lorong"] = r["lorong"].astype(int)
            z = r.groupby(["lorong", "gudang"], as_index=False)["jumlah_stok"].sum().sort_values("lorong")
            fig = px.bar(z, x="lorong", y="jumlah_stok", color="gudang", barmode="stack",
                         labels={"lorong": "Lorong", "jumlah_stok": "Total stok", "gudang": "Gudang"})
            fig.update_xaxes(type="category")
            tampil_chart(fig, 330)

            top = (
                z.groupby("lorong", as_index=False)["jumlah_stok"].sum()
                .sort_values("jumlah_stok", ascending=False).head(5)
            )
            st.caption("5 lorong dengan stok terbanyak")
            cols = st.columns(len(top))
            for c, (_, row) in zip(cols, top.iterrows()):
                c.metric(f"Lorong {int(row['lorong'])}", f"{int(row['jumlah_stok']):,}")


# ---------- Tab 3: Stok rendah ----------
def tab_stok_rendah(df: pd.DataFrame):
    habis = int((df["status"] == "Habis").sum())
    rendah = int((df["status"] == "Menipis").sum())
    c1, c2, c3 = st.columns(3)
    c1.metric("Stok habis", f"{habis:,}")
    c2.metric("Stok menipis", f"{rendah:,}")
    c3.metric("Barang perlu perhatian", f"{df.loc[df['status'] != 'Aman', 'kode_barang'].nunique():,}")

    with st.container(border=True):
        a, b = st.columns([1, 2])
        pilihan = a.multiselect("Status", ["Habis", "Menipis"], default=["Habis", "Menipis"])
        gudang_opsi = sorted(df["gudang"].unique())
        gudang_pilih = b.multiselect("Gudang", gudang_opsi, default=gudang_opsi, key="gudang_stok_menipis")

        tabel = df[df["status"].isin(pilihan) & df["gudang"].isin(gudang_pilih)].sort_values(["status", "jumlah_stok"])
        tampil_df(
            tabel[["kode_barang", "nama_barang", "kategori", "subkategori", "gudang", "letak_rak",
                   "jumlah_stok", "minimum_stok", "status", "hari_sejak_cek"]],
            column_config={
                "kode_barang": "Kode",
                "nama_barang": st.column_config.TextColumn("Nama barang", width="large"),
                "kategori": "Kategori",
                "subkategori": "Subkategori",
                "gudang": "Gudang",
                "letak_rak": "Rak",
                "jumlah_stok": st.column_config.NumberColumn("Stok", format="%d"),
                "minimum_stok": st.column_config.NumberColumn("Batas minimum", format="%d"),
                "status": "Status",
                "hari_sejak_cek": st.column_config.NumberColumn("Hari sejak dicek", format="%d"),
            },
            height=460,
        )
        st.caption(f"Menampilkan {len(tabel):,} data")


# ---------- Tab 4: Kategori ----------
def tab_kategori(df: pd.DataFrame):
    per_sku = df.groupby(["kode_barang", "kategori", "subkategori"], as_index=False)["jumlah_stok"].sum()
    sub = per_sku.groupby(["kategori", "subkategori"], as_index=False).agg(
        total_unit=("jumlah_stok", "sum"),
        jumlah_sku=("kode_barang", "nunique"),
        sku_aktif=("jumlah_stok", lambda x: int((x > 0).sum())),
    )
    utama = per_sku.groupby("kategori", as_index=False).agg(
        total_unit=("jumlah_stok", "sum"),
        jumlah_sku=("kode_barang", "nunique"),
        sku_aktif=("jumlah_stok", lambda x: int((x > 0).sum())),
    )
    total_all = utama["total_unit"].sum()
    utama["porsi"] = (utama["total_unit"] / total_all * 100).round(1) if total_all > 0 else 0.0
    utama = utama.sort_values("total_unit", ascending=False)

    kiri, kanan = st.columns(2)
    with kiri:
        with kartu("Porsi stok per kategori"):
            pohon = sub[sub["total_unit"] > 0]
            if pohon.empty:
                st.info("Belum ada barang yang punya stok untuk ditampilkan.")
            else:
                fig = px.treemap(pohon, path=[px.Constant("Semua"), "kategori", "subkategori"], values="total_unit",
                                 color_discrete_sequence=PALET)
                fig.update_traces(textinfo="label+value")
                tampil_chart(fig, 380)
    with kanan:
        with kartu("Stok per kategori"):
            fig = px.bar(utama.sort_values("total_unit"), x="total_unit", y="kategori", orientation="h",
                         text="total_unit", labels={"total_unit": "Total stok", "kategori": ""})
            fig.update_traces(texttemplate="%{text:,.0f}", marker_color=PALET[0])
            tampil_chart(fig, 380)

    with st.container(border=True):
        tingkat = st.radio("Tampilkan per", ["Kategori", "Subkategori"], horizontal=True)
        if tingkat == "Kategori":
            tampil_df(
                utama.rename(columns={"kategori": "Kategori", "total_unit": "Total stok", "jumlah_sku": "Jumlah jenis barang",
                                      "sku_aktif": "Jenis barang tersedia", "porsi": "Porsi"}),
                column_config={"Porsi": st.column_config.ProgressColumn("Porsi", format="%.1f%%", min_value=0, max_value=100)},
            )
        else:
            tampil_df(
                sub.sort_values(["kategori", "total_unit"], ascending=[True, False]).rename(columns={
                    "kategori": "Kategori", "subkategori": "Subkategori", "total_unit": "Total stok",
                    "jumlah_sku": "Jumlah jenis barang", "sku_aktif": "Jenis barang tersedia"}),
            )


# ---------- Tab 5: Rekonsiliasi kasir ----------
def tab_rekonsiliasi(stok: pd.DataFrame, kasir: pd.DataFrame, f: dict):
    if kasir.empty:
        st.info("File kasir belum ditemukan. Taruh file CSV kasir di folder `data/kasir/`.")
        return

    kasir = kasir.copy()
    kasir["tgl_batch"] = kasir["batch"].map(parse_batch_date)

    if not f["semua_periode"] and kasir["tgl_batch"].notna().any():
        kasir = kasir[kasir["tgl_batch"].isna() | kasir["tgl_batch"].between(f["start"], f["end"])]
    kasir = kasir[kasir["kategori"].isin(f["kategori"])]
    if f["subkategori"]:
        kasir = kasir[kasir["subkategori"].isin(f["subkategori"])]
    if f["cari"]:
        kasir = kasir[
            kasir["nama_barang_kasir"].str.contains(f["cari"], case=False, na=False, regex=False)
            | kasir["kode_barang"].str.contains(f["cari"], case=False, na=False, regex=False)
        ]

    semua_batch = sorted(kasir["batch"].dropna().unique())
    if not semua_batch:
        st.info("Tidak ada data kasir untuk periode dan kategori yang dipilih.")
        return
    batch_pilih = st.multiselect("File kasir yang dipakai", semua_batch, default=semua_batch)
    kasir = kasir[kasir["batch"].isin(batch_pilih)]
    if kasir.empty:
        st.info("Pilih minimal satu file kasir.")
        return

    stok_clean = stok.copy()
    stok_clean["jumlah_stok"] = pd.to_numeric(stok_clean["jumlah_stok"], errors="coerce").fillna(0)
    total_stok = stok_clean.groupby("kode_barang", as_index=False)["jumlah_stok"].sum()

    rows, detail = [], []
    for batch, k in kasir.groupby("batch"):
        duplikat = int(k["kode_barang"].duplicated().sum())
        k = k.drop_duplicates("kode_barang").copy()
        k["stok_kasir"] = pd.to_numeric(k["stok_kasir"], errors="coerce")
        m = k.merge(total_stok, on="kode_barang", how="outer", indicator=True)
        m["selisih"] = m["stok_kasir"] - m["jumlah_stok"]

        merge_str = m["_merge"].astype(str)
        status = merge_str.map({"both": "Cocok", "left_only": "Hanya ada di kasir", "right_only": "Hanya ada di gudang"})
        status = status.mask(merge_str.eq("both") & (m["selisih"] != 0), "Jumlah beda")
        m["status"] = status
        m["batch"] = batch
        detail.append(m)

        cnt = status.value_counts()
        rows.append({
            "batch": batch,
            "Cocok": int(cnt.get("Cocok", 0)),
            "Jumlah beda": int(cnt.get("Jumlah beda", 0)),
            "Hanya ada di kasir": int(cnt.get("Hanya ada di kasir", 0)),
            "Hanya ada di gudang": int(cnt.get("Hanya ada di gudang", 0)),
            "Data ganda (diabaikan)": duplikat,
        })

    ringkas = pd.DataFrame(rows)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Cocok", f"{ringkas['Cocok'].sum():,}")
    c2.metric("Jumlah beda", f"{ringkas['Jumlah beda'].sum():,}")
    c3.metric("Hanya ada di kasir", f"{ringkas['Hanya ada di kasir'].sum():,}")
    c4.metric("Hanya ada di gudang", f"{ringkas['Hanya ada di gudang'].sum():,}")

    warna_status = {"Cocok": "#10B981", "Jumlah beda": "#F59E0B",
                    "Hanya ada di kasir": "#4F46E5", "Hanya ada di gudang": "#EF4444"}
    urutan_status = list(warna_status)
    semua_det = pd.concat(detail, ignore_index=True)

    kiri, kanan = st.columns(2)
    with kiri:
        with kartu("Hasil pencocokan"):
            total = ringkas[urutan_status].sum().rename_axis("status").reset_index(name="jumlah")
            persen_sesuai = total.loc[total["status"] == "Cocok", "jumlah"].iloc[0] / max(total["jumlah"].sum(), 1) * 100
            fig = px.pie(total, names="status", values="jumlah", hole=0.62,
                         color="status", color_discrete_map=warna_status,
                         category_orders={"status": urutan_status})
            fig.update_traces(textinfo="value", sort=False, textfont_size=13)
            fig.add_annotation(text=f"<b>{persen_sesuai:.1f}%</b><br>sesuai", showarrow=False, font_size=18)
            tampil_chart(fig, 340)
    with kanan:
        with kartu("Seberapa besar selisihnya"):
            beda = semua_det[semua_det["status"] == "Jumlah beda"]
            if beda.empty:
                st.success("Semua barang cocok, tidak ada selisih.")
            else:
                sebaran = beda.groupby("selisih").size().reset_index(name="jumlah_barang").sort_values("selisih")
                sebaran["label"] = sebaran["selisih"].map(lambda v: f"{int(v):+d}")
                sebaran["arah"] = sebaran["selisih"].map(lambda v: "Kasir lebih sedikit" if v < 0 else "Kasir lebih banyak")
                fig = px.bar(sebaran, x="label", y="jumlah_barang", color="arah", text="jumlah_barang",
                             color_discrete_map={"Kasir lebih sedikit": "#F59E0B", "Kasir lebih banyak": "#4F46E5"},
                             category_orders={"label": sebaran["label"].tolist()},
                             labels={"label": "Selisih (stok kasir dikurangi stok gudang)", "jumlah_barang": "Jumlah barang"})
                fig.update_traces(textposition="outside")
                tampil_chart(fig, 340)

    if len(ringkas) > 1:
        with kartu("Perbandingan antar file kasir (%)"):
            long = ringkas.melt(id_vars="batch", value_vars=urutan_status, var_name="status", value_name="jumlah")
            fig = px.bar(long, x="jumlah", y="batch", color="status", orientation="h", barmode="relative",
                         color_discrete_map=warna_status, category_orders={"status": urutan_status},
                         labels={"jumlah": "Jumlah barang", "batch": "", "status": "Status"})
            fig.update_layout(barnorm="percent")
            fig.update_xaxes(ticksuffix="%")
            tampil_chart(fig, 120 + 60 * len(ringkas))

    with kartu("Ringkasan per file kasir"):
        tampil_df(ringkas.rename(columns={"batch": "File kasir"}))

    with st.container(border=True):
        st.markdown("**Daftar barang yang tidak cocok**")
        det = semua_det[semua_det["status"] != "Cocok"]
        a, b = st.columns(2)
        status_pilih = a.multiselect(
            "Status", ["Jumlah beda", "Hanya ada di kasir", "Hanya ada di gudang"],
            default=["Jumlah beda", "Hanya ada di kasir", "Hanya ada di gudang"],
        )
        min_selisih = b.number_input("Tampilkan selisih minimal", min_value=0, value=0, step=1)
        det = det[det["status"].isin(status_pilih)]
        det = det[det["selisih"].abs().fillna(min_selisih) >= min_selisih]
        det = det.assign(abs_selisih=det["selisih"].abs()).sort_values("abs_selisih", ascending=False)
        tampil_df(
            det[["batch", "kode_barang", "nama_barang_kasir", "stok_kasir", "jumlah_stok", "selisih", "status"]].rename(columns={
                "batch": "File kasir", "kode_barang": "Kode", "nama_barang_kasir": "Nama (kasir)",
                "stok_kasir": "Stok kasir", "jumlah_stok": "Stok gudang", "selisih": "Selisih", "status": "Status"}),
            height=420,
        )
    st.caption(
        "Stok gudang yang dibandingkan mengikuti filter gudang dan kategori, "
        "tapi tidak dibatasi periode supaya total stok tiap barang tetap lengkap."
    )


# ---------- Tab 6: Selisih stok (butuh API) ----------
def tab_selisih(f: dict):
    if not API_URL:
        st.info("Data selisih stok belum tersedia di file CSV. "
                "Hubungkan ke API (isi API_URL di Secrets) untuk melihatnya.")
        return

    # Diharapkan: data = {per_status: [{status, jumlah}],
    #                     tren_mingguan: [{minggu, kasus_baru}],
    #                     selisih_mutlak_terbuka: n}
    try:
        d = fetch_json("/dashboard/stock-discrepancies")["data"]
    except Exception as e:
        st.error(f"Data selisih belum bisa diambil dari API: {e}")
        return

    st.metric("Total selisih yang belum diselesaikan", f"{int(d['selisih_mutlak_terbuka']):,}")

    kiri, kanan = st.columns(2)
    with kiri:
        with kartu("Jumlah kasus berdasarkan status"):
            per = pd.DataFrame(d["per_status"])
            fig = px.bar(per, x="status", y="jumlah",
                         category_orders={"status": ["OPEN", "IN_PROGRESS", "RESOLVED"]})
            tampil_chart(fig, 320)
    with kanan:
        with kartu("Kasus baru per minggu"):
            tren = pd.DataFrame(d["tren_mingguan"])
            tren["minggu"] = pd.to_datetime(tren["minggu"], errors="coerce")
            if not f["semua_periode"]:
                tren = tren[tren["minggu"].between(f["start"], f["end"])]
            if tren.empty:
                st.info("Tidak ada kasus baru pada periode ini.")
            else:
                tampil_chart(px.line(tren, x="minggu", y="kasus_baru", markers=True), 320)
    st.caption("Filter periode hanya berlaku untuk grafik mingguan. Grafik status dan total selisih "
               "selalu menampilkan kondisi terbaru dari API.")


# ---------- Filter ----------
def filter_bar(stok: pd.DataFrame) -> dict:
    tgl = stok["tanggal_pengecekan_terakhir"].dropna() if "tanggal_pengecekan_terakhir" in stok.columns else pd.Series(dtype="datetime64[ns]")
    tmin, tmax = (TODAY, TODAY) if tgl.empty else (tgl.min().normalize(), tgl.max().normalize())

    with st.container(border=True):
        c1, c2, c3, c4, c5 = st.columns([1.1, 1.3, 1.5, 1.5, 1.2])

        preset = c1.selectbox(
            "Periode pengecekan",
            ["Semua", "7 hari terakhir", "30 hari terakhir", "90 hari terakhir", "Kustom"],
            help="Dihitung mundur dari tanggal pengecekan terbaru di data.",
        )
        gudang_opsi = sorted(stok["gudang"].dropna().unique()) if "gudang" in stok.columns else []
        gudang = c2.multiselect("Gudang", gudang_opsi, default=gudang_opsi)

        kategori_opsi = sorted(stok["kategori"].dropna().unique()) if "kategori" in stok.columns else []
        kategori = c3.multiselect("Kategori", kategori_opsi, default=kategori_opsi)

        sub_opsi = sorted(stok.loc[stok["kategori"].isin(kategori), "subkategori"].dropna().unique()) if "subkategori" in stok.columns else []
        subkategori = c4.multiselect("Subkategori", sub_opsi, default=[], placeholder="Semua subkategori")

        cari = c5.text_input("Cari produk / kode", placeholder="mis. socks, FKS-SOC").strip()

        semua = preset == "Semua"
        if preset == "Kustom":
            rentang = st.date_input("Rentang tanggal", (tmin.date(), tmax.date()),
                                    min_value=tmin.date(), max_value=tmax.date())
            if isinstance(rentang, (tuple, list)) and len(rentang) == 2:
                start, end = pd.Timestamp(rentang[0]), pd.Timestamp(rentang[1])
            else:
                start, end = tmin, tmax
        elif semua:
            start, end = tmin, tmax
        else:
            hari = int(preset.split()[0])
            start, end = max(tmin, tmax - pd.Timedelta(days=hari)), tmax

    return {
        "start": start, "end": end, "semua_periode": semua,
        "gudang": gudang, "kategori": kategori, "subkategori": subkategori, "cari": cari,
    }


# ---------- Main ----------
def main():
    judul, tombol = st.columns([5, 1])
    judul.title("📦 Dashboard Stok AkutuStocks")
    if tombol.button("Muat ulang data"):
        st.cache_data.clear()
        st.rerun()

    master_csv, stok_csv = load_local()
    kasir = load_kasir()
    m_csv = bangun_master_csv(master_csv, kasir)

    if not stok_csv.empty:
        if not m_csv.empty:
            stok_csv = stok_csv.merge(m_csv[["kode_barang", "nama_barang", "kategori", "subkategori"]], on="kode_barang", how="left")
        for kol, isi in (("nama_barang", "(tanpa nama)"), ("kategori", "Tanpa kategori"), ("subkategori", "Umum")):
            if kol not in stok_csv.columns:
                stok_csv[kol] = isi
            else:
                stok_csv[kol] = stok_csv[kol].fillna(isi)
    else:
        stok_csv = pd.DataFrame(columns=[
            "kode_barang", "nama_barang", "kategori", "subkategori", "gudang",
            "letak_rak", "jumlah_stok", "tanggal_pengecekan_terakhir",
        ])

    stok = stok_csv
    master = m_csv
    if not stok.empty:
        stok["tanggal_pengecekan_terakhir"] = to_naive_dt(stok["tanggal_pengecekan_terakhir"])

    f = filter_bar(stok)

    if not f["gudang"] or not f["kategori"]:
        st.warning("Pilih minimal satu gudang dan satu kategori.")
        st.stop()

    stok_f = terapkan_filter(stok, f)
    stok_rekon = terapkan_filter(stok, f, dengan_periode=False)

    periode = "Semua periode" if f["semua_periode"] else f"{f['start']:%d %b %Y} – {f['end']:%d %b %Y}"
    chips = ["Sumber: file CSV", periode, f"{len(f['gudang'])} gudang", f"{len(f['kategori'])} kategori"]
    if f["subkategori"]:
        chips.append(f"{len(f['subkategori'])} subkategori")
    if f["cari"]:
        chips.append(f"Cari: “{f['cari']}”")
    st.markdown("".join(f"<span class='chip'>{c}</span>" for c in chips), unsafe_allow_html=True)

    if stok_f.empty:
        st.warning("Tidak ada data yang cocok dengan filter. Coba perluas periode atau ganti kata pencarian.")
        st.stop()

    df = hitung_status(master, stok_f)

    # KPI utama selalu terlihat di atas semua tab
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Total stok", f"{int(df['jumlah_stok'].sum()):,}")
    k2.metric("Jumlah jenis barang", f"{df['kode_barang'].nunique():,}")
    k3.metric("Stok habis", f"{int((df['status'] == 'Habis').sum()):,}", help="Barang dengan stok 0, dihitung per gudang.")
    k4.metric("Stok menipis", f"{int((df['status'] == 'Menipis').sum()):,}", help="Stok sudah di batas minimum atau kurang, tapi belum habis.")
    k5.metric(f"Lama tak dicek (> {BATAS_HARI_CEK} hari)", f"{int((df['hari_sejak_cek'] > BATAS_HARI_CEK).sum()):,}")

    t1, t2, t3, t4, t5, t6 = st.tabs([
        "Ringkasan", "Gudang & Rak", "Stok Menipis", "Kategori", "Cocokkan dengan Kasir", "Selisih Stok",
    ])
    with t1:
        tab_ringkasan(df)
    with t2:
        tab_gudang_rak(df)
    with t3:
        tab_stok_rendah(df)
    with t4:
        tab_kategori(df)
    with t5:
        tab_rekonsiliasi(stok_rekon, kasir, f)
    with t6:
        tab_selisih(f)


if __name__ == "__main__":
    main()