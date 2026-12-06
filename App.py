import re
import streamlit as st
import pandas as pd
import plotly.express as px
import requests
from pathlib import Path

st.set_page_config(page_title="AkutuStocks · Dashboard Stok", layout="wide")

DATA_DIR = Path(__file__).parent / "data"
TODAY = pd.Timestamp.today().normalize()

# API_URL harus sudah termasuk prefix, misalnya https://api-akutustocks.domain.com/api/v1
try:
    API_URL = st.secrets["API_URL"]
except Exception:
    API_URL = None


# ---------- Akses data ----------
@st.cache_data(ttl=60)
def fetch_json(endpoint: str) -> dict:
    res = requests.get(f"{API_URL}{endpoint}", timeout=10)
    res.raise_for_status()
    return res.json()


@st.cache_data(ttl=60)
def read_csv(path: str) -> pd.DataFrame:
    return pd.read_csv(path, encoding="utf-8-sig")  # utf-8-sig: file punya BOM


@st.cache_data(ttl=60)
def load_local():
    master = read_csv(str(DATA_DIR / "barang_master_akutustocks.csv"))
    master = (master[["kode_barang", "nama_barang", "id_kategori", "minimum_stok"]]
              .drop_duplicates("kode_barang"))

    stok = read_csv(str(DATA_DIR / "stok_barang_akutustocks.csv"))
    stok["tanggal_pengecekan_terakhir"] = pd.to_datetime(
        stok["tanggal_pengecekan_terakhir"], errors="coerce")
    stok["gudang"] = "Gudang " + stok["id_gudang"].astype(str)
    return master, stok


@st.cache_data(ttl=60)
def load_kasir() -> pd.DataFrame:
    """Setiap file di data/kasir/ dianggap satu batch import. Nama file jadi label batch."""
    cols = ["batch", "kode_barang", "nama_barang_kasir", "stok_kasir", "kategori_kasir"]
    frames = []
    for f in sorted((DATA_DIR / "kasir").glob("*.csv")):
        df = read_csv(str(f)).rename(columns={
            "data_kode_barang": "kode_barang",
            "data_nama_barang": "nama_barang_kasir",
            "data_stok": "stok_kasir",
            "kategori": "kategori_kasir",
        })
        df["batch"] = f.stem
        frames.append(df[cols])
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=cols)


def parse_batch_date(nama: str):
    """Ambil tanggal dari nama file batch, mis. kasir_2025-03-14 atau kasir_20250314."""
    m = re.search(r"(\d{4})[-_]?(\d{2})[-_]?(\d{2})", nama)
    if not m:
        return pd.NaT
    try:
        return pd.Timestamp(f"{m[1]}-{m[2]}-{m[3]}")
    except ValueError:
        return pd.NaT


# ---------- Filter global (sidebar) ----------
def sidebar_filter(stok: pd.DataFrame) -> dict:
    st.sidebar.header("Filter")

    # Periode, berdasarkan tanggal pengecekan terakhir
    tgl = stok["tanggal_pengecekan_terakhir"].dropna()
    tmin, tmax = tgl.min().normalize(), tgl.max().normalize()

    preset = st.sidebar.radio(
        "Periode pengecekan",
        ["Semua", "7 hari terakhir", "30 hari terakhir", "90 hari terakhir", "Kustom"],
        help="Dihitung dari tanggal pengecekan terbaru di data, bukan dari hari ini.")
    semua = preset == "Semua"
    if preset == "Kustom":
        rentang = st.sidebar.date_input("Rentang tanggal", (tmin.date(), tmax.date()),
                                        min_value=tmin.date(), max_value=tmax.date())
        if isinstance(rentang, (tuple, list)) and len(rentang) == 2:
            start, end = pd.Timestamp(rentang[0]), pd.Timestamp(rentang[1])
        else:  # user baru pilih satu tanggal
            start, end = tmin, tmax
    elif semua:
        start, end = tmin, tmax
    else:
        hari = int(preset.split()[0])
        start, end = max(tmin, tmax - pd.Timedelta(days=hari)), tmax

    gudang_opsi = sorted(stok["gudang"].unique())
    gudang = st.sidebar.multiselect("Gudang", gudang_opsi, default=gudang_opsi)

    kategori_opsi = sorted(stok["kategori"].unique())
    kategori = st.sidebar.multiselect("Kategori", kategori_opsi, default=kategori_opsi)

    cari = st.sidebar.text_input("Cari nama produk / kode",
                                 placeholder="mis. socks, trainer, FKS-SOC").strip()

    return {"start": start, "end": end, "semua_periode": semua,
            "gudang": gudang, "kategori": kategori, "cari": cari}


def terapkan_filter(stok: pd.DataFrame, f: dict, dengan_periode: bool = True) -> pd.DataFrame:
    df = stok[stok["gudang"].isin(f["gudang"]) & stok["kategori"].isin(f["kategori"])]
    if f["cari"]:
        kata = f["cari"]
        df = df[df["nama_barang"].str.contains(kata, case=False, na=False, regex=False) |
                df["kode_barang"].str.contains(kata, case=False, na=False, regex=False)]
    if dengan_periode and not f["semua_periode"]:
        # Rentang dibuat inklusif sampai akhir hari terakhir
        df = df[df["tanggal_pengecekan_terakhir"].between(
            f["start"], f["end"] + pd.Timedelta(days=1) - pd.Timedelta(seconds=1))]
    return df.copy()


# ---------- 0. Ringkasan & aktivitas pengecekan ----------
def section_ringkasan(stok: pd.DataFrame):
    st.subheader("Ringkasan & aktivitas pengecekan")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total unit", f"{int(stok['jumlah_stok'].sum()):,}")
    c2.metric("Jumlah SKU", stok["kode_barang"].nunique())
    c3.metric("Stok kosong", int((stok["jumlah_stok"] == 0).sum()))
    lama = (TODAY - stok["tanggal_pengecekan_terakhir"]).dt.days
    c4.metric("Belum dicek > 30 hari", int((lama > 30).sum()))

    t = stok.dropna(subset=["tanggal_pengecekan_terakhir"]).copy()
    if t.empty:
        return
    t["minggu"] = t["tanggal_pengecekan_terakhir"].dt.to_period("W").dt.start_time
    tren = t.groupby(["minggu", "gudang"], as_index=False).size().rename(columns={"size": "jumlah_cek"})
    fig = px.line(tren, x="minggu", y="jumlah_cek", color="gudang", markers=True,
                  title="Jumlah barang yang dicek per minggu",
                  labels={"minggu": "Minggu", "jumlah_cek": "Jumlah barang dicek", "gudang": "Gudang"})
    st.plotly_chart(fig)


# ---------- 1. Distribusi stok per gudang ----------
def section_gudang(stok: pd.DataFrame):
    st.subheader("1. Distribusi stok per gudang")
    g = stok.groupby("gudang", as_index=False).agg(
        total_unit=("jumlah_stok", "sum"),
        sku_kosong=("jumlah_stok", lambda s: int((s == 0).sum())),
    )
    g["persen"] = (g["total_unit"] / g["total_unit"].sum() * 100).round(1)
    g["label"] = g["persen"].astype(str) + "%"

    fig = px.bar(g, x="gudang", y="total_unit", text="label",
                 labels={"total_unit": "Total unit", "gudang": ""})
    st.plotly_chart(fig)
    st.dataframe(g, hide_index=True)


# ---------- 2. Sebaran stok per zona rak (lorong) ----------
def section_zona_rak(stok: pd.DataFrame):
    st.subheader("2. Sebaran stok per zona rak (lorong)")
    # Kode rak: <huruf gudang><nomor lorong>-<slot>, contoh A18-2 = gudang 1, lorong 18
    df = stok.assign(lorong=pd.to_numeric(stok["letak_rak"].str.extract(r"^[A-Z](\d+)-")[0]))
    df = df.dropna(subset=["lorong"])
    df["lorong"] = df["lorong"].astype(int)
    z = df.groupby(["lorong", "gudang"], as_index=False)["jumlah_stok"].sum().sort_values("lorong")

    fig = px.bar(z, x="lorong", y="jumlah_stok", color="gudang", barmode="stack",
                 labels={"lorong": "Lorong", "jumlah_stok": "Total unit", "gudang": "Gudang"})
    fig.update_xaxes(type="category")
    st.plotly_chart(fig)

    teratas = (z.groupby("lorong", as_index=False)["jumlah_stok"].sum()
                 .sort_values("jumlah_stok", ascending=False).head(5)
                 .rename(columns={"jumlah_stok": "total_unit"}))
    st.write("Lima lorong dengan stok terbanyak")
    st.dataframe(teratas, hide_index=True)


# ---------- 3. Barang stok rendah dan habis ----------
def section_stok_rendah(master: pd.DataFrame, stok: pd.DataFrame):
    st.subheader("3. Barang stok rendah dan habis")
    df = stok.merge(master[["kode_barang", "minimum_stok"]],
                    on="kode_barang", how="left")
    df = df[(df["jumlah_stok"] <= df["minimum_stok"]) | (df["jumlah_stok"] == 0)].copy()
    df["status"] = df["jumlah_stok"].map(lambda x: "Habis" if x == 0 else "Rendah")
    df["hari_sejak_cek"] = (TODAY - df["tanggal_pengecekan_terakhir"]).dt.days

    c1, c2 = st.columns(2)
    c1.metric("Habis (per gudang)", int((df["status"] == "Habis").sum()))
    c2.metric("Rendah (per gudang)", int((df["status"] == "Rendah").sum()))

    pilihan = st.multiselect("Filter status", ["Habis", "Rendah"],
                             default=["Habis", "Rendah"])
    tabel = df[df["status"].isin(pilihan)].sort_values(["status", "jumlah_stok"])
    st.dataframe(tabel[["kode_barang", "nama_barang", "gudang", "letak_rak",
                        "jumlah_stok", "minimum_stok", "status", "hari_sejak_cek"]],
                 hide_index=True)


# ---------- 4. Stok per kategori ----------
def section_kategori(stok: pd.DataFrame):
    st.subheader("4. Komposisi stok per kategori")
    per_sku = stok.groupby(["kode_barang", "kategori"], as_index=False)["jumlah_stok"].sum()

    g = per_sku.groupby("kategori", as_index=False).agg(
        total_unit=("jumlah_stok", "sum"),
        sku_aktif=("jumlah_stok", lambda x: int((x > 0).sum())),
    )
    g["persen_unit"] = (g["total_unit"] / g["total_unit"].sum() * 100).round(1)
    g = g.sort_values("total_unit", ascending=False)

    fig = px.bar(g, x="total_unit", y="kategori", orientation="h",
                 labels={"total_unit": "Total unit", "kategori": ""})
    fig.update_layout(yaxis={"categoryorder": "total ascending"})
    st.plotly_chart(fig)
    st.dataframe(g, hide_index=True)


# ---------- 5. Selisih stok (butuh API) ----------
def section_selisih(f: dict):
    st.subheader("5. Selisih stok")
    if not API_URL:
        st.info("Dataset CSV ini tidak punya data kasus selisih stok. "
                "Isi API_URL di Secrets untuk menampilkan grafik ini.")
        return

    # Diharapkan: data = {per_status: [{status, jumlah}],
    #                     tren_mingguan: [{minggu, kasus_baru}],
    #                     selisih_mutlak_terbuka: n}
    try:
        d = fetch_json("/dashboard/stock-discrepancies")["data"]
    except Exception as e:
        st.error(f"Gagal mengambil data dari API: {e}")
        return

    st.metric("Total selisih mutlak yang masih terbuka",
              f"{int(d['selisih_mutlak_terbuka']):,}")

    c1, c2 = st.columns(2)
    per = pd.DataFrame(d["per_status"])
    c1.plotly_chart(px.bar(per, x="status", y="jumlah", title="Kasus per status",
                           category_orders={"status": ["OPEN", "IN_PROGRESS", "RESOLVED"]}))

    tren = pd.DataFrame(d["tren_mingguan"])
    tren["minggu"] = pd.to_datetime(tren["minggu"], errors="coerce")
    if not f["semua_periode"]:
        tren = tren[tren["minggu"].between(f["start"], f["end"])]
    if tren.empty:
        c2.info("Tidak ada kasus baru pada periode ini.")
    else:
        c2.plotly_chart(px.line(tren, x="minggu", y="kasus_baru", markers=True,
                                title="Kasus baru per minggu"))
    st.caption("Filter periode hanya berlaku untuk tren mingguan. Kasus per status dan "
               "selisih terbuka adalah kondisi terkini dari API.")


# ---------- 6. Rekonsiliasi Kasir Pintar ----------
def section_rekonsiliasi(stok: pd.DataFrame, kasir: pd.DataFrame, f: dict):
    st.subheader("6. Rekonsiliasi Kasir Pintar")
    if kasir.empty:
        st.info("Belum ada file di data/kasir/.")
        return

    kasir = kasir.copy()
    kasir["tgl_batch"] = kasir["batch"].map(parse_batch_date)

    # Filter periode lewat tanggal di nama file batch (batch tanpa tanggal tetap ikut)
    if not f["semua_periode"] and kasir["tgl_batch"].notna().any():
        kasir = kasir[kasir["tgl_batch"].isna() |
                      kasir["tgl_batch"].between(f["start"], f["end"])]
    # Filter kategori (baris tanpa kategori tetap ikut)
    kasir = kasir[kasir["kategori_kasir"].isna() | kasir["kategori_kasir"].isin(f["kategori"])]
    if f["cari"]:
        kasir = kasir[
            kasir["nama_barang_kasir"].str.contains(f["cari"], case=False, na=False, regex=False) |
            kasir["kode_barang"].str.contains(f["cari"], case=False, na=False, regex=False)]

    semua_batch = sorted(kasir["batch"].unique())
    if not semua_batch:
        st.info("Tidak ada batch kasir pada periode/kategori yang dipilih.")
        return
    batch_pilih = st.multiselect("Batch yang dibandingkan", semua_batch, default=semua_batch)
    kasir = kasir[kasir["batch"].isin(batch_pilih)]
    if kasir.empty:
        st.info("Pilih minimal satu batch.")
        return

    # Asumsi: data_stok di file kasir = total unit semua gudang yang dipilih
    total_stok = stok.groupby("kode_barang", as_index=False)["jumlah_stok"].sum()

    rows, detail = [], []
    for batch, k in kasir.groupby("batch"):
        duplikat = int(k["kode_barang"].duplicated().sum())
        k = k.drop_duplicates("kode_barang")
        m = k.merge(total_stok, on="kode_barang", how="outer", indicator=True)
        m["selisih"] = m["stok_kasir"] - m["jumlah_stok"]

        merge_str = m["_merge"].astype(str)  # _merge bertipe categorical, ubah ke string dulu
        status = merge_str.map({"both": "Sesuai",
                                "left_only": "Hanya di kasir",
                                "right_only": "Hanya di gudang"})
        status = status.mask(merge_str.eq("both") & (m["selisih"] != 0), "Berbeda jumlah")
        m["status"] = status
        m["batch"] = batch
        detail.append(m)

        cnt = status.value_counts()
        rows.append({
            "batch": batch,
            "Sesuai": int(cnt.get("Sesuai", 0)),
            "Berbeda jumlah": int(cnt.get("Berbeda jumlah", 0)),
            "Hanya di kasir": int(cnt.get("Hanya di kasir", 0)),
            "Hanya di gudang": int(cnt.get("Hanya di gudang", 0)),
            "Duplikat (diabaikan)": duplikat,
        })

    ringkas = pd.DataFrame(rows)
    st.dataframe(ringkas, hide_index=True)

    long = ringkas.melt(id_vars="batch",
                        value_vars=["Sesuai", "Berbeda jumlah", "Hanya di kasir", "Hanya di gudang"],
                        var_name="status", value_name="jumlah")
    st.plotly_chart(px.bar(long, x="batch", y="jumlah", color="status", barmode="stack",
                           title="Hasil rekonsiliasi per batch"))

    with st.expander("Detail baris yang tidak sesuai", expanded=True):
        det = pd.concat(detail, ignore_index=True)
        det = det[det["status"] != "Sesuai"]
        c1, c2 = st.columns(2)
        status_pilih = c1.multiselect(
            "Status", ["Berbeda jumlah", "Hanya di kasir", "Hanya di gudang"],
            default=["Berbeda jumlah", "Hanya di kasir", "Hanya di gudang"])
        min_selisih = c2.number_input("Selisih mutlak minimal", min_value=0, value=0, step=1)
        det = det[det["status"].isin(status_pilih)]
        det = det[det["selisih"].abs().fillna(min_selisih) >= min_selisih]
        det = det.assign(abs_selisih=det["selisih"].abs()).sort_values(
            "abs_selisih", ascending=False)
        st.dataframe(det[["batch", "kode_barang", "nama_barang_kasir",
                          "stok_kasir", "jumlah_stok", "selisih", "status"]],
                     hide_index=True)
    st.caption("Stok gudang pada rekonsiliasi mengikuti filter gudang dan kategori, "
               "tetapi tidak dipotong periode agar total stok barang tetap utuh.")


# ---------- Main ----------
def main():
    st.title("Dashboard Stok AkutuStocks")

    master, stok = load_local()
    kasir = load_kasir()

    # Kategori per barang: utamakan dari file kasir, cadangan dari id_kategori master
    kategori_map = (kasir.dropna(subset=["kategori_kasir"])
                         .drop_duplicates("kode_barang")
                         .set_index("kode_barang")["kategori_kasir"])
    m = master.assign(kategori=master["kode_barang"].map(kategori_map)
                      .fillna("Kategori " + master["id_kategori"].astype(str)))
    stok = stok.merge(m[["kode_barang", "nama_barang", "kategori"]], on="kode_barang", how="left")
    stok["nama_barang"] = stok["nama_barang"].fillna("(tanpa nama)")
    stok["kategori"] = stok["kategori"].fillna("Tanpa kategori")

    f = sidebar_filter(stok)
    stok_f = terapkan_filter(stok, f)                       # semua filter
    stok_rekon = terapkan_filter(stok, f, dengan_periode=False)  # tanpa periode

    sumber = "API backend" if API_URL else "file CSV"
    periode = "Semua periode" if f["semua_periode"] else \
        f"{f['start']:%d %b %Y} – {f['end']:%d %b %Y}"
    st.caption(f"Sumber data: {sumber} · Periode: {periode} · "
               f"{len(f['gudang'])} gudang · {len(f['kategori'])} kategori"
               + (f" · Pencarian: \"{f['cari']}\"" if f["cari"] else ""))

    if not f["gudang"] or not f["kategori"]:
        st.warning("Pilih minimal satu gudang dan satu kategori di sidebar.")
        st.stop()
    if stok_f.empty:
        st.warning("Tidak ada data stok pada filter yang dipilih. Coba perlebar periode atau ubah kata pencarian.")
        st.stop()

    section_ringkasan(stok_f)
    st.divider()
    section_gudang(stok_f)
    st.divider()
    section_zona_rak(stok_f)
    st.divider()
    section_stok_rendah(master, stok_f)
    st.divider()
    section_kategori(stok_f)
    st.divider()
    section_selisih(f)
    st.divider()
    section_rekonsiliasi(stok_rekon, kasir, f)


if __name__ == "__main__":
    main()