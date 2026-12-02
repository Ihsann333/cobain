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


# ---------- 2. Tren barang masuk vs keluar (butuh API) ----------
def section_pergerakan():
    st.subheader("2. Tren barang masuk vs keluar")
    if not API_URL:
        st.info("Dataset CSV ini tidak punya riwayat barang masuk/keluar. "
                "Isi API_URL di Secrets untuk menampilkan grafik ini.")
        return

    periode = st.radio("Periode", ["7d", "30d", "90d"], index=1, horizontal=True)
    # Diharapkan: data = [{tanggal, masuk, keluar}]. Untuk 90d, backend mengelompokkan per minggu.
    df = pd.DataFrame(fetch_json(f"/dashboard/stock-movement?range={periode}")["data"])
    df["tanggal"] = pd.to_datetime(df["tanggal"])
    df["selisih_bersih"] = df["masuk"] - df["keluar"]

    long = df.melt(id_vars="tanggal", value_vars=["masuk", "keluar"],
                   var_name="jenis", value_name="unit")
    st.plotly_chart(px.line(long, x="tanggal", y="unit", color="jenis", markers=True))

    c1, c2 = st.columns(2)
    c1.metric("Total masuk", f"{int(df['masuk'].sum()):,}")
    c2.metric("Selisih bersih", f"{int(df['selisih_bersih'].sum()):,}")


# ---------- 3. Barang stok rendah dan habis ----------
def section_stok_rendah(master: pd.DataFrame, stok: pd.DataFrame):
    st.subheader("3. Barang stok rendah dan habis")
    df = stok.merge(master[["kode_barang", "nama_barang", "minimum_stok"]],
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
def section_kategori(master: pd.DataFrame, stok: pd.DataFrame, kategori_map: pd.Series):
    st.subheader("4. Komposisi stok per kategori")
    m = master.assign(kategori=master["kode_barang"].map(kategori_map)
                      .fillna("Kategori " + master["id_kategori"].astype(str)))

    per_sku = stok.groupby("kode_barang", as_index=False)["jumlah_stok"].sum()
    per_sku = per_sku.merge(m[["kode_barang", "kategori"]], on="kode_barang", how="left")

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
def section_selisih():
    st.subheader("5. Selisih stok")
    if not API_URL:
        st.info("Dataset CSV ini tidak punya data kasus selisih stok. "
                "Isi API_URL di Secrets untuk menampilkan grafik ini.")
        return

    # Diharapkan: data = {per_status: [{status, jumlah}],
    #                     tren_mingguan: [{minggu, kasus_baru}],
    #                     selisih_mutlak_terbuka: n}
    d = fetch_json("/dashboard/stock-discrepancies")["data"]
    st.metric("Total selisih mutlak yang masih terbuka",
              f"{int(d['selisih_mutlak_terbuka']):,}")

    c1, c2 = st.columns(2)
    per = pd.DataFrame(d["per_status"])
    c1.plotly_chart(px.bar(per, x="status", y="jumlah", title="Kasus per status",
                           category_orders={"status": ["OPEN", "IN_PROGRESS", "RESOLVED"]}))
    tren = pd.DataFrame(d["tren_mingguan"])
    c2.plotly_chart(px.line(tren, x="minggu", y="kasus_baru", markers=True,
                            title="Kasus baru per minggu"))


# ---------- 6. Rekonsiliasi Kasir Pintar ----------
def section_rekonsiliasi(stok: pd.DataFrame, kasir: pd.DataFrame):
    st.subheader("6. Rekonsiliasi Kasir Pintar")
    if kasir.empty:
        st.info("Belum ada file di data/kasir/.")
        return

    # Asumsi: data_stok di file kasir = total unit semua gudang
    total_stok = stok.groupby("kode_barang", as_index=False)["jumlah_stok"].sum()

    rows, detail = [], []
    for batch, k in kasir.groupby("batch"):
        duplikat = int(k["kode_barang"].duplicated().sum())
        k = k.drop_duplicates("kode_barang")
        m = k.merge(total_stok, on="kode_barang", how="outer", indicator=True)

        status = m["_merge"].map({"both": "Sesuai",
                                  "left_only": "Tidak ditemukan",
                                  "right_only": "Tidak ditemukan"})
        status = status.mask(m["_merge"].eq("both") &
                             (m["stok_kasir"] != m["jumlah_stok"]), "Berbeda jumlah")
        m["status"] = status
        m["batch"] = batch
        detail.append(m)

        cnt = status.value_counts()
        rows.append({
            "batch": batch,
            "Sesuai": int(cnt.get("Sesuai", 0)),
            "Berbeda jumlah": int(cnt.get("Berbeda jumlah", 0)),
            "Tidak ditemukan": int(cnt.get("Tidak ditemukan", 0)),
            "Duplikat (diabaikan)": duplikat,
        })

    ringkas = pd.DataFrame(rows)
    st.dataframe(ringkas, hide_index=True)

    long = ringkas.melt(id_vars="batch",
                        value_vars=["Sesuai", "Berbeda jumlah", "Tidak ditemukan"],
                        var_name="status", value_name="jumlah")
    st.plotly_chart(px.bar(long, x="batch", y="jumlah", color="status", barmode="stack",
                           title="Hasil rekonsiliasi per batch"))

    with st.expander("Detail baris yang tidak sesuai"):
        det = pd.concat(detail, ignore_index=True)
        det = det[det["status"] != "Sesuai"]
        st.dataframe(det[["batch", "kode_barang", "nama_barang_kasir",
                          "stok_kasir", "jumlah_stok", "status"]], hide_index=True)


# ---------- Main ----------
def main():
    st.title("Dashboard Stok AkutuStocks")
    sumber = "API backend" if API_URL else "file CSV"
    st.caption(f"Sumber data: {sumber} · {TODAY:%d %b %Y}")

    master, stok = load_local()
    kasir = load_kasir()
    kategori_map = (kasir.dropna(subset=["kategori_kasir"])
                         .drop_duplicates("kode_barang")
                         .set_index("kode_barang")["kategori_kasir"])

    section_gudang(stok)
    st.divider()
    section_pergerakan()
    st.divider()
    section_stok_rendah(master, stok)
    st.divider()
    section_kategori(master, stok, kategori_map)
    st.divider()
    section_selisih()
    st.divider()
    section_rekonsiliasi(stok, kasir)


if __name__ == "__main__":
    main()