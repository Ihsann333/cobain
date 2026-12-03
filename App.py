import os
import streamlit as st
import pandas as pd
import plotly.express as px
import requests

st.set_page_config(page_title="AkutuStocks · Dashboard Stok", layout="wide")

TODAY = pd.Timestamp.today().normalize()

# API_URL harus sudah termasuk prefix, misalnya https://api-akutustocks.domain.com/api/v1
API_URL = (st.secrets.get("API_URL") if hasattr(st, "secrets") else None) or os.getenv("API_URL", "")
API_URL = API_URL.rstrip("/")
API_TOKEN = (st.secrets.get("API_TOKEN") if hasattr(st, "secrets") else None) or os.getenv("API_TOKEN", "")


# ---------- Akses data dari API Website ----------
@st.cache_data(ttl=60)
def fetch_json(endpoint: str, params: dict | None = None) -> dict:
    if not API_URL:
        raise ValueError("API_URL belum diatur di Streamlit Secrets atau environment variable.")
    headers = {"Authorization": f"Bearer {API_TOKEN}"} if API_TOKEN else {}
    res = requests.get(f"{API_URL}{endpoint}", params=params, headers=headers, timeout=15)
    res.raise_for_status()
    return res.json()


@st.cache_data(ttl=60)
def load_inventory_from_api():
    warehouses = fetch_json("/warehouses").get("data", [])
    wh_map = {w["id"]: w.get("name") or f"Gudang {w['id']}" for w in warehouses}

    products = fetch_json("/products").get("data", [])
    master_rows = []
    stok_rows = []

    for p in products:
        if p.get("deleted_at"):
            continue
        kode = p.get("code", "")
        master_rows.append({
            "kode_barang": kode,
            "nama_barang": p.get("name", ""),
            "kategori": p.get("category") or "Tanpa Kategori",
            "minimum_stok": int(p.get("min_stock") or 0),
        })

        for s in p.get("stocks") or []:
            wid = s.get("warehouse_id")
            stok_rows.append({
                "kode_barang": kode,
                "id_gudang": wid,
                "gudang": wh_map.get(wid, f"Gudang {wid}"),
                "jumlah_stok": int(s.get("quantity") or 0),
                "letak_rak": s.get("rack_location") or s.get("letak_rak") or s.get("rack") or "",
                "tanggal_pengecekan_terakhir": s.get("last_checked_at"),
            })

    master = (
        pd.DataFrame(master_rows).drop_duplicates("kode_barang")
        if master_rows
        else pd.DataFrame(columns=["kode_barang", "nama_barang", "kategori", "minimum_stok"])
    )

    stok = (
        pd.DataFrame(stok_rows)
        if stok_rows
        else pd.DataFrame(columns=[
            "kode_barang", "id_gudang", "gudang", "jumlah_stok", "letak_rak", "tanggal_pengecekan_terakhir"
        ])
    )
    if not stok.empty:
        stok["tanggal_pengecekan_terakhir"] = (
            pd.to_datetime(stok["tanggal_pengecekan_terakhir"], errors="coerce", utc=True)
            .dt.tz_localize(None)
        )

    return master, stok


@st.cache_data(ttl=60)
def load_discrepancies_from_api() -> pd.DataFrame:
    rows = fetch_json("/stock-counts/discrepancies").get("data", [])
    if not rows:
        return pd.DataFrame(columns=["status", "difference", "created_at"])

    parsed = []
    for item in rows:
        qty_sys = float(item.get("qty_system") or 0)
        qty_rec = item.get("qty_recount")
        diff = (float(qty_rec) - qty_sys) if qty_rec is not None else float(item.get("difference") or 0)
        parsed.append({
            "status": item.get("status", "OPEN"),
            "difference": diff,
            "created_at": item.get("created_at"),
        })

    df = pd.DataFrame(parsed)
    df["created_at"] = pd.to_datetime(df["created_at"], errors="coerce", utc=True).dt.tz_localize(None)
    return df


@st.cache_data(ttl=60)
def load_imports_from_api() -> list[dict]:
    return fetch_json("/imports", params={"page": 1, "limit": 50}).get("data", [])


# ---------- 1. Distribusi stok per gudang ----------
def section_gudang(stok: pd.DataFrame):
    st.subheader("1. Distribusi stok per gudang")
    if stok.empty:
        st.info("Belum ada data stok di database.")
        return

    g = stok.groupby("gudang", as_index=False).agg(
        total_unit=("jumlah_stok", "sum"),
        sku_kosong=("jumlah_stok", lambda s: int((s == 0).sum())),
    )
    total_all = g["total_unit"].sum()
    g["persen"] = (g["total_unit"] / total_all * 100).round(1) if total_all > 0 else 0.0
    g["label"] = g["persen"].astype(str) + "%"

    fig = px.bar(g, x="gudang", y="total_unit", text="label",
                 labels={"total_unit": "Total unit", "gudang": ""})
    st.plotly_chart(fig, use_container_width=True)
    st.dataframe(g, hide_index=True)


# ---------- 2. Sebaran stok per zona rak (lorong) ----------
def section_zona_rak(stok: pd.DataFrame):
    st.subheader("2. Sebaran stok per zona rak (lorong)")
    if stok.empty:
        st.info("Belum ada data stok di database.")
        return

    df = stok.assign(lorong=stok["letak_rak"].astype(str).str.extract(r"^[A-Za-z](\d+)-")[0])
    df = df.dropna(subset=["lorong"])
    if df.empty:
        st.info("Data lokasi rak (rack_location / letak_rak) belum tersedia pada endpoint /products.")
        return

    z = df.groupby(["lorong", "gudang"], as_index=False)["jumlah_stok"].sum()
    z = z.sort_values("lorong", key=lambda s: s.astype(int))

    fig = px.bar(z, x="lorong", y="jumlah_stok", color="gudang", barmode="stack",
                 labels={"lorong": "Lorong", "jumlah_stok": "Total unit", "gudang": "Gudang"})
    st.plotly_chart(fig, use_container_width=True)

    teratas = (z.groupby("lorong", as_index=False)["jumlah_stok"].sum()
                 .sort_values("jumlah_stok", ascending=False).head(5)
                 .rename(columns={"jumlah_stok": "total_unit"}))
    st.write("Lima lorong dengan stok terbanyak")
    st.dataframe(teratas, hide_index=True)


# ---------- 3. Barang stok rendah dan habis ----------
def section_stok_rendah(master: pd.DataFrame, stok: pd.DataFrame):
    st.subheader("3. Barang stok rendah dan habis")
    if stok.empty or master.empty:
        st.info("Belum ada data produk atau stok.")
        return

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
    st.dataframe(
        tabel[["kode_barang", "nama_barang", "gudang", "letak_rak",
               "jumlah_stok", "minimum_stok", "status", "hari_sejak_cek"]],
        hide_index=True,
    )


# ---------- 4. Stok per kategori ----------
def section_kategori(master: pd.DataFrame, stok: pd.DataFrame):
    st.subheader("4. Komposisi stok per kategori")
    if stok.empty or master.empty:
        st.info("Belum ada data kategori atau stok.")
        return

    per_sku = stok.groupby("kode_barang", as_index=False)["jumlah_stok"].sum()
    per_sku = per_sku.merge(master[["kode_barang", "kategori"]], on="kode_barang", how="left")
    per_sku["kategori"] = per_sku["kategori"].fillna("Tanpa Kategori")

    g = per_sku.groupby("kategori", as_index=False).agg(
        total_unit=("jumlah_stok", "sum"),
        sku_aktif=("jumlah_stok", lambda x: int((x > 0).sum())),
    )
    total_all = g["total_unit"].sum()
    g["persen_unit"] = (g["total_unit"] / total_all * 100).round(1) if total_all > 0 else 0.0
    g = g.sort_values("total_unit", ascending=False)

    fig = px.bar(g, x="total_unit", y="kategori", orientation="h",
                 labels={"total_unit": "Total unit", "kategori": ""})
    fig.update_layout(yaxis={"categoryorder": "total ascending"})
    st.plotly_chart(fig, use_container_width=True)
    st.dataframe(g, hide_index=True)


# ---------- 5. Selisih stok ----------
def section_selisih(discrepancies: pd.DataFrame):
    st.subheader("5. Selisih stok")
    if discrepancies.empty:
        st.info("Belum ada kasus selisih stok di database.")
        return

    terbuka = discrepancies[discrepancies["status"] != "RESOLVED"]
    selisih_mutlak = int(terbuka["difference"].abs().sum())
    st.metric("Total selisih mutlak yang masih terbuka", f"{selisih_mutlak:,}")

    c1, c2 = st.columns(2)
    per = (
        discrepancies.groupby("status", as_index=False)
        .size()
        .rename(columns={"size": "jumlah"})
    )
    c1.plotly_chart(
        px.bar(per, x="status", y="jumlah", title="Kasus per status",
               category_orders={"status": ["OPEN", "IN_PROGRESS", "RESOLVED"]}),
        use_container_width=True,
    )

    valid_dates = discrepancies.dropna(subset=["created_at"]).copy()
    if not valid_dates.empty:
        valid_dates["minggu"] = valid_dates["created_at"].dt.to_period("W-MON").dt.start_time
        tren = (
            valid_dates.groupby("minggu", as_index=False)
            .size()
            .rename(columns={"size": "kasus_baru"})
            .sort_values("minggu")
        )
        c2.plotly_chart(
            px.line(tren, x="minggu", y="kasus_baru", markers=True, title="Kasus baru per minggu"),
            use_container_width=True,
        )


# ---------- 6. Rekonsiliasi Kasir Pintar ----------
def section_rekonsiliasi(imports_data: list[dict]):
    st.subheader("6. Rekonsiliasi Kasir Pintar")
    if not imports_data:
        st.info("Belum ada riwayat import Kasir Pintar di database.")
        return

    rows = []
    detail = []
    for b in imports_data:
        batch_name = b.get("filename", f"Batch {b.get('id', '')}")
        rows.append({
            "batch": batch_name,
            "Sesuai": int(b.get("matched_count") or 0),
            "Berbeda jumlah": int(b.get("mismatch_count") or 0),
            "Tidak ditemukan": int(b.get("not_found_count") or 0),
            "Total baris": int(b.get("total_rows") or 0),
        })
        for it in b.get("items") or []:
            if it.get("status") and it.get("status") != "SAME":
                detail.append({
                    "batch": batch_name,
                    "kode_barang": it.get("code", "-"),
                    "nama_barang_kasir": it.get("name", "-"),
                    "stok_kasir": it.get("qty"),
                    "jumlah_stok": it.get("system_qty"),
                    "status": it.get("status"),
                })

    ringkas = pd.DataFrame(rows)
    st.dataframe(ringkas, hide_index=True)

    long = ringkas.melt(
        id_vars="batch",
        value_vars=["Sesuai", "Berbeda jumlah", "Tidak ditemukan"],
        var_name="status",
        value_name="jumlah",
    )
    st.plotly_chart(
        px.bar(long, x="batch", y="jumlah", color="status", barmode="stack",
               title="Hasil rekonsiliasi per batch"),
        use_container_width=True,
    )

    if detail:
        with st.expander("Detail baris yang tidak sesuai"):
            st.dataframe(pd.DataFrame(detail), hide_index=True)


# ---------- Main ----------
def main():
    st.title("Dashboard Stok AkutuStocks")
    st.caption(f"Sumber data: API Website ({API_URL or 'belum diatur'}) · {TODAY:%d %b %Y}")

    if not API_URL:
        st.error("Isi `API_URL` di Streamlit Secrets (contoh: `https://api-akutustocks.domain.com/api/v1`).")
        return

    try:
        master, stok = load_inventory_from_api()
        discrepancies = load_discrepancies_from_api()
        imports_data = load_imports_from_api()
    except Exception as e:
        st.error(f"Gagal mengambil data dari API website: {e}")
        return

    section_gudang(stok)
    st.divider()
    section_zona_rak(stok)
    st.divider()
    section_stok_rendah(master, stok)
    st.divider()
    section_kategori(master, stok)
    st.divider()
    section_selisih(discrepancies)
    st.divider()
    section_rekonsiliasi(imports_data)


if __name__ == "__main__":
    main()