import os
import re
from pathlib import Path

import pandas as pd
import plotly.express as px
import requests
import streamlit as st

try:
    import psycopg2
    import psycopg2.extras
except ImportError:
    psycopg2 = None

st.set_page_config(
    page_title="AkutuStocks · Dashboard Stok",
    layout="wide",
)

APP_DIR = Path(__file__).parent
DATA_DIR = APP_DIR / "data"
TODAY = pd.Timestamp.today().normalize()
BATAS_HARI_CEK = 30
PALET = ["#4F46E5", "#06B6D4", "#F59E0B", "#10B981", "#EF4444", "#8B5CF6", "#EC4899", "#64748B"]
WARNA_STATUS = {"Aman": "#10B981", "Menipis": "#F59E0B", "Habis": "#EF4444"}


def _get_secret_or_env(key: str, default: str = "") -> str:
    try:
        val = st.secrets.get(key, "")
        if val:
            return str(val).strip()
    except Exception:
        pass
    return os.getenv(key, default).strip()


DEFAULT_API_URL = "http://localhost:3000/api/v1"
API_URL = _get_secret_or_env("API_URL", DEFAULT_API_URL) or DEFAULT_API_URL

# Endpoint data selisih di backend. Ganti kalau nama route-nya berbeda.
# Bisa diisi beberapa route dipisah koma, mis. "/stock-discrepancies,/discrepancies".
ENDPOINT_SELISIH = _get_secret_or_env("ENDPOINT_SELISIH", "/discrepancies") or "/discrepancies"
ENDPOINT_SELISIH_KANDIDAT = [e.strip() for e in ENDPOINT_SELISIH.split(",") if e.strip()] + [
    "/stock-discrepancies", "/discrepancy", "/stock-counts/discrepancies",
    "/imports/discrepancies", "/reports/discrepancies",
]

STOK_KOLOM = [
    "kode_barang", "nama_barang", "kategori", "subkategori", "gudang",
    "letak_rak", "jumlah_stok", "tanggal_pengecekan_terakhir",
]


def _get_db_url() -> str:
    return _get_secret_or_env("DATABASE_URL", "")


def _get_default_api_token() -> str:
    return _get_secret_or_env("API_TOKEN", "") or _get_secret_or_env("DEFAULT_JWT_TOKEN", "")



def _ambil_token_otomatis() -> tuple[str, str]:
    # Prioritaskan tiket dari frontend React.
    ticket = st.query_params.get("ticket", "")

    if isinstance(ticket, list):
        ticket = ticket[0] if ticket else ""

    if isinstance(ticket, str) and ticket.strip():
        ticket = ticket.strip()

        # Hapus tiket dari URL agar tidak digunakan ulang.
        if "ticket" in st.query_params:
            del st.query_params["ticket"]

        try:
            response = requests.post(
                f"{API_URL.rstrip('/')}/auth/streamlit-ticket/exchange",
                json={"ticket": ticket},
                timeout=10,
            )
            response.raise_for_status()

            payload = response.json()
            token = payload.get("data", {}).get("token", "")

            if not payload.get("success") or not token:
                raise ValueError("Backend tidak memberikan JWT.")

            st.session_state["jwt_token"] = token
            st.session_state["jwt_token_input"] = token
            st.session_state.pop("streamlit_ticket_error", None)

            return token, "tiket dari website"

        except Exception as exc:
            st.session_state["jwt_token"] = ""
            st.session_state["jwt_token_input"] = ""
            st.session_state["streamlit_ticket_error"] = (
                f"Gagal menghubungkan tiket Streamlit: {exc}"
            )
            return "", ""

    # Dukungan token melalui URL lama.
    for param_key in ("token", "jwt", "access_token"):
        raw_param = st.query_params.get(param_key)

        if isinstance(raw_param, list):
            raw_param = raw_param[0] if raw_param else ""

        if isinstance(raw_param, str) and raw_param.strip():
            tok = raw_param.strip()
            st.session_state["jwt_token"] = tok
            st.session_state["jwt_token_input"] = tok
            return tok, "otomatis dari URL"

    if st.session_state.get("jwt_token", "").strip():
        return st.session_state["jwt_token"].strip(), "sesi aktif"

    default_tok = _get_default_api_token()
    if default_tok:
        st.session_state["jwt_token"] = default_tok
        st.session_state["jwt_token_input"] = default_tok
        return default_tok, "otomatis dari konfigurasi server"

    return "", ""


# ---------- Helper tampilan ----------
def tampil_df(df: pd.DataFrame, **kwargs):
    try:
        st.dataframe(df, hide_index=True, width="stretch", **kwargs)
    except TypeError:  # Streamlit versi lama
        st.dataframe(df, hide_index=True, use_container_width=True, **kwargs)


def tampil_chart(fig, tinggi: int = 360, legend: bool = True):
    # margin bawah dibuat lebih besar supaya legend tidak terpotong
    fig.update_layout(
        height=tinggi,
        margin=dict(l=8, r=8, t=48, b=70 if legend else 16),
        title_font_size=15,
        colorway=PALET,
        showlegend=legend,
    )
    if legend:
        fig.update_layout(
            legend=dict(orientation="h", yanchor="top", y=-0.12, xanchor="left", x=0, title_text="")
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
    """Dua kata pertama = kategori utama, sisanya = subkategori."""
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
    df = df.copy()
    if df.empty:
        df["subkategori"] = pd.Series(dtype=str)
        return df
    hasil = df[kolom_sumber].map(pecah_kategori)
    df["kategori"] = hasil.str[0]
    df["subkategori"] = hasil.str[1]
    return df


def _kunci_gudang(v) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _extract_list(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        data = payload.get("data", payload)
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            for key in (
                "items", "rows", "products", "warehouses", "stocks",
                "stockCounts", "stock_counts", "discrepancies", "imports", "batches",
            ):
                if isinstance(data.get(key), list):
                    return data[key]
    return []


def cari_file(nama: str):
    for folder in (DATA_DIR, APP_DIR):
        p = folder / nama
        if p.exists():
            return p
    return None


# ---------- Akses API & Database ----------
@st.cache_data(ttl=30, show_spinner=False)
def fetch_api(endpoint: str, token: str):
    if not API_URL or not token.strip():
        return None, "Token JWT belum diisi."
    headers = {"Authorization": f"Bearer {token.strip()}"}
    try:
        res = requests.get(f"{API_URL.rstrip('/')}{endpoint}", headers=headers, timeout=10)
        res.raise_for_status()
        return res.json(), None
    except Exception as exc:
        return None, str(exc)


@st.cache_data(ttl=30, show_spinner=False)
def query_db(sql: str, params: tuple = ()):
    db_url = _get_db_url()
    if not db_url:
        return None, "DATABASE_URL belum diatur."
    if psycopg2 is None:
        return None, "Modul psycopg2 belum terpasang."
    try:
        conn = psycopg2.connect(db_url, connect_timeout=10)
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
            return [dict(r) for r in rows], None
        finally:
            conn.close()
    except Exception as exc:
        return None, str(exc)


def _query_selisih_db() -> tuple[pd.DataFrame, str | None]:
    """Gabungan selisih dari import (discrepancies) dan stock opname (stock_count_discrepancies)."""
    frames = []
    errors = []

    rows_import, err_import = query_db(
        """
        SELECT
            COALESCE(p.code, d.product_id::text) AS product_id,
            d.warehouse_id,
            d.qty_system,
            d.qty_import,
            d.difference,
            d.status,
            d.created_at,
            'Import' AS sumber
        FROM public.discrepancies d
        LEFT JOIN public.products p ON p.id = d.product_id
        """
    )
    if err_import:
        errors.append(err_import)
    elif rows_import:
        frames.append(pd.DataFrame(rows_import))

    rows_count, err_count = query_db(
        """
        SELECT
            COALESCE(p.code, sc.product_id::text) AS product_id,
            sc.warehouse_id,
            sc.qty_system,
            sc.qty_physical AS qty_import,
            sc.difference,
            scd.status,
            scd.created_at,
            'Stock count' AS sumber
        FROM public.stock_count_discrepancies scd
        JOIN public.stock_counts sc ON sc.id = scd.stock_count_id
        LEFT JOIN public.products p ON p.id = sc.product_id
        """
    )
    if err_count:
        errors.append(err_count)
    elif rows_count:
        frames.append(pd.DataFrame(rows_count))

    err = " | ".join(dict.fromkeys(e.strip() for e in errors)) or None
    if not frames:
        return pd.DataFrame(), err
    df = pd.concat(frames, ignore_index=True)
    return df.sort_values("created_at", ascending=False, na_position="last").reset_index(drop=True), err


def _normalize_from_db():
    """Return (master, stok, peta_gudang, selisih_df, error)."""
    prod_rows, prod_err = query_db(
        """
        SELECT
            COALESCE(p.code, p.id::text) AS kode_barang,
            COALESCE(p.name, '(tanpa nama)') AS nama_barang,
            COALESCE(p.category, 'Tanpa kategori') AS kategori,
            COALESCE(p.min_stock, 0) AS minimum_stok
        FROM public.products p
        """
    )
    if prod_err:
        return None, None, {}, pd.DataFrame(), f"Koneksi DB gagal ({prod_err})."

    wh_rows, _ = query_db("SELECT id, name FROM public.warehouses")
    wh_map = {}
    for w in (wh_rows or []):
        if w.get("id") is not None:
            wh_map[str(w["id"])] = w.get("name") or f"Gudang {w['id']}"

    stock_rows, _ = query_db(
        """
        SELECT
            COALESCE(p.code, s.product_id::text) AS kode_barang,
            COALESCE(p.name, '(tanpa nama)') AS nama_barang,
            COALESCE(p.category, 'Tanpa kategori') AS kategori,
            COALESCE(w.name, 'Gudang ' || COALESCE(s.warehouse_id::text, '')) AS gudang,
            COALESCE(s.rack_location, '') AS letak_rak,
            COALESCE(s.quantity, 0) AS jumlah_stok,
            COALESCE(s.last_checked_at, s.updated_at) AS tanggal_pengecekan_terakhir
        FROM public.stocks s
        LEFT JOIN public.products p ON p.id = s.product_id
        LEFT JOIN public.warehouses w ON w.id = s.warehouse_id
        """
    )

    disc_df, _ = _query_selisih_db()

    master_df = pd.DataFrame(prod_rows or []).drop_duplicates("kode_barang")
    stok_df = pd.DataFrame(stock_rows or [])
    if not stok_df.empty:
        stok_df["tanggal_pengecekan_terakhir"] = to_naive_dt(stok_df["tanggal_pengecekan_terakhir"])
    return master_df, stok_df, wh_map, disc_df, None


def _normalize_from_api(token: str):
    """Return (master, stok, peta_gudang, error)."""
    prod_raw, prod_err = fetch_api("/products", token)
    wh_raw, wh_err = fetch_api("/warehouses", token)

    if prod_err and wh_err:
        return None, None, {}, f"API tidak dapat diakses ({prod_err}). Memakai CSV lokal."

    products = _extract_list(prod_raw)
    warehouses = _extract_list(wh_raw)
    if not products:
        return None, None, {}, "Endpoint /products kosong atau belum mengembalikan daftar produk."

    wh_map = {}
    for w in warehouses:
        wid = w.get("id") or w.get("warehouse_id") or w.get("id_gudang")
        wname = w.get("name") or w.get("warehouse_name") or w.get("nama_gudang")
        if wid is not None:
            wh_map[str(wid)] = wname or f"Gudang {wid}"

    master_rows, stock_rows = [], []
    for p in products:
        pid = p.get("id") or p.get("product_id")
        kode = str(p.get("sku") or p.get("kode_barang") or p.get("code") or pid or "")
        nama = str(p.get("name") or p.get("nama_barang") or "(tanpa nama)")
        kategori = str(
            p.get("category_name")
            or p.get("kategori")
            or (p.get("category", {}).get("name") if isinstance(p.get("category"), dict) else None)
            or p.get("category_id")
            or "Tanpa kategori"
        )
        min_stok = pd.to_numeric(
            p.get("min_stock") if p.get("min_stock") is not None else p.get("minimum_stok", 0),
            errors="coerce",
        )
        min_stok = 0 if pd.isna(min_stok) else min_stok
        master_rows.append({"kode_barang": kode, "nama_barang": nama,
                            "kategori": kategori, "minimum_stok": min_stok})

        nested = p.get("stocks") or p.get("inventories") or p.get("warehouse_stocks")
        if isinstance(nested, list) and nested:
            for s in nested:
                wid = str(s.get("warehouse_id") or s.get("id_gudang") or "")
                gudang_label = (
                    s.get("warehouse_name") or wh_map.get(wid)
                    or (f"Gudang {wid}" if wid else "Gudang Utama")
                )
                qty = pd.to_numeric(
                    s.get("quantity") if s.get("quantity") is not None else s.get("jumlah_stok", 0),
                    errors="coerce",
                )
                tgl = s.get("last_checked_at") or s.get("tanggal_pengecekan_terakhir") or s.get("updated_at")
                rak = s.get("rack_location") or s.get("letak_rak") or ""
                stock_rows.append({
                    "kode_barang": kode, "nama_barang": nama, "kategori": kategori,
                    "gudang": gudang_label, "letak_rak": str(rak),
                    "jumlah_stok": 0 if pd.isna(qty) else qty,
                    "tanggal_pengecekan_terakhir": tgl,
                })
        else:
            qty = pd.to_numeric(
                p.get("total_stock") if p.get("total_stock") is not None else p.get("jumlah_stok", 0),
                errors="coerce",
            )
            tgl = p.get("last_checked_at") or p.get("tanggal_pengecekan_terakhir") or p.get("updated_at")
            rak = p.get("rack_location") or p.get("letak_rak") or ""
            stock_rows.append({
                "kode_barang": kode, "nama_barang": nama, "kategori": kategori,
                "gudang": p.get("warehouse_name") or "Semua Gudang", "letak_rak": str(rak),
                "jumlah_stok": 0 if pd.isna(qty) else qty,
                "tanggal_pengecekan_terakhir": tgl,
            })

    master_df = pd.DataFrame(master_rows).drop_duplicates("kode_barang")
    stok_df = pd.DataFrame(stock_rows)
    if not stok_df.empty:
        stok_df["tanggal_pengecekan_terakhir"] = to_naive_dt(stok_df["tanggal_pengecekan_terakhir"])
    return master_df, stok_df, wh_map, None


# ---------- Akses CSV lokal (dipakai kalau token & DB tidak dipakai / gagal) ----------
@st.cache_data(ttl=60, show_spinner=False)
def read_csv(path: str) -> pd.DataFrame:
    return pd.read_csv(path, encoding="utf-8-sig")


@st.cache_data(ttl=60, show_spinner=False)
def load_local():
    master_path = cari_file("barang_master_akutustocks.csv")
    stok_path = cari_file("stok_barang_akutustocks.csv")

    if master_path is None or stok_path is None:
        master_empty = pd.DataFrame(columns=["kode_barang", "nama_barang", "id_kategori", "minimum_stok"])
        stok_empty = pd.DataFrame(columns=["kode_barang", "id_gudang", "gudang", "letak_rak",
                                           "jumlah_stok", "tanggal_pengecekan_terakhir"])
        return master_empty, stok_empty

    master = read_csv(str(master_path))
    master = master[["kode_barang", "nama_barang", "id_kategori", "minimum_stok"]].drop_duplicates("kode_barang")
    stok = read_csv(str(stok_path))
    stok["tanggal_pengecekan_terakhir"] = to_naive_dt(stok["tanggal_pengecekan_terakhir"])
    stok["gudang"] = "Gudang " + stok["id_gudang"].astype(str)
    return master, stok


@st.cache_data(ttl=60, show_spinner=False)
def load_kasir_db() -> pd.DataFrame:
    """Data kasir dari tabel import_items + import_batches di database."""
    cols = ["batch", "kode_barang", "nama_barang_kasir", "stok_kasir", "kategori_raw"]
    if not _get_db_url():
        return pd.DataFrame(columns=cols)

    items, err = query_db(
        """
        SELECT
            i.batch_id::text AS batch_id,
            COALESCE(i.product_code, p.code) AS kode_barang,
            COALESCE(i.product_name, p.name) AS nama_barang_kasir,
            i.qty_import AS stok_kasir,
            p.category AS kategori_raw
        FROM public.import_items i
        LEFT JOIN public.products p ON p.id = i.product_id
        """
    )
    if err or not items:
        return pd.DataFrame(columns=cols)

    batches, _ = query_db("SELECT * FROM public.import_batches")
    label = {}
    for b in (batches or []):
        bid = str(b.get("id"))
        nama = next((str(b[k]) for k in ("file_name", "filename", "original_name", "name", "title", "source_file")
                     if b.get(k)), "")
        tgl = pd.to_datetime(b.get("created_at"), errors="coerce", utc=True)
        tgl_txt = "" if pd.isna(tgl) else tgl.strftime("%Y-%m-%d")
        if not nama:
            nama = "Batch " + bid[:8]
        if tgl_txt and not re.search(r"\d{4}[-_]?\d{2}[-_]?\d{2}", nama):
            nama = f"{nama} {tgl_txt}"
        label[bid] = nama
    # nama batch yang kembar dibedakan dengan potongan id
    nilai = list(label.values())
    for bid, nama in list(label.items()):
        if nilai.count(nama) > 1:
            label[bid] = f"{nama} ({bid[:6]})"

    df = pd.DataFrame(items)
    df["batch"] = df["batch_id"].map(label).fillna(df["batch_id"].str[:8].radd("Batch "))
    df["kode_barang"] = df["kode_barang"].astype(str).str.strip()
    return tambah_kolom_kategori(df[cols], "kategori_raw")


def load_kasir() -> pd.DataFrame:
    """Kasir: database dulu, kalau kosong/gagal pakai CSV lokal."""
    df = load_kasir_db()
    return df if not df.empty else load_kasir_csv()


@st.cache_data(ttl=60, show_spinner=False)
def load_kasir_csv() -> pd.DataFrame:
    cols = ["batch", "kode_barang", "nama_barang_kasir", "stok_kasir", "kategori_raw"]
    files = {}
    for pola_folder, pola in ((DATA_DIR / "kasir", "*.csv"),
                              (DATA_DIR, "data_import_kasir*.csv"),
                              (APP_DIR, "data_import_kasir*.csv")):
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


@st.cache_data(ttl=60, show_spinner=False)
def load_selisih_csv_raw() -> pd.DataFrame:
    """Baca file discrepancies CSV lokal (data/ atau folder app), mentah."""
    files = {}
    for folder in (DATA_DIR, APP_DIR):
        if folder.exists():
            for f in folder.glob("*discrepanc*.csv"):
                files[f.resolve()] = f
    frames = []
    for f in sorted(files.values()):
        df = read_csv(str(f))
        if {"difference", "status", "product_id"} <= set(df.columns):
            frames.append(df)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def bangun_master_csv(master_csv: pd.DataFrame, kasir: pd.DataFrame) -> pd.DataFrame:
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

    if "id_kategori" in m.columns:
        peta_id = (
            m.dropna(subset=["kategori_raw"]).drop_duplicates("id_kategori")
            .set_index("id_kategori")["kategori_raw"]
        )
        m["kategori_raw"] = m["kategori_raw"].fillna(m["id_kategori"].map(peta_id))

    m = tambah_kolom_kategori(m, "kategori_raw")
    return m[kolom]


def ambil_data(token: str):
    """Return (master, stok, peta_gudang, selisih_db, sumber, catatan)."""
    catatan = None
    if token:
        m_api, s_api, peta, err = _normalize_from_api(token)
        if m_api is not None and s_api is not None and not s_api.empty:
            m = tambah_kolom_kategori(m_api, "kategori")
            s = tambah_kolom_kategori(s_api, "kategori")
            return m, s, peta, pd.DataFrame(), f"API backend ({API_URL})", None
        catatan = err or "API tidak mengembalikan data stok."

    if _get_db_url():
        m_db, s_db, peta_db, disc_db, err_db = _normalize_from_db()
        if err_db is None and s_db is not None and not s_db.empty:
            m = tambah_kolom_kategori(m_db if m_db is not None and not m_db.empty else pd.DataFrame(columns=["kode_barang", "nama_barang", "kategori", "minimum_stok"]), "kategori")
            s = tambah_kolom_kategori(s_db, "kategori")
            return m, s, peta_db, disc_db, "Database Supabase (PostgreSQL)", None
        if err_db and not catatan:
            catatan = err_db

    m_csv, s_csv = load_local()
    m = bangun_master_csv(m_csv, load_kasir())
    s = s_csv.copy()
    if s.empty:
        s = pd.DataFrame(columns=STOK_KOLOM)
    else:
        if not m.empty:
            s = s.merge(m[["kode_barang", "nama_barang", "kategori", "subkategori"]], on="kode_barang", how="left")
        for kol, isi in (("nama_barang", "(tanpa nama)"), ("kategori", "Tanpa kategori"), ("subkategori", "Umum")):
            if kol not in s.columns:
                s[kol] = isi
            else:
                s[kol] = s[kol].fillna(isi)
    return m, s, {}, pd.DataFrame(), "File CSV lokal", catatan


# ---------- Selisih: dari API, DB, atau CSV ----------
def normalisasi_selisih(d: pd.DataFrame, peta_gudang: dict) -> pd.DataFrame:
    if d.empty:
        return pd.DataFrame()
    d = d.rename(columns={"selisih": "difference", "qty_difference": "difference"})
    if not {"difference", "status", "product_id"} <= set(d.columns):
        return pd.DataFrame()

    s = d.copy()
    s["difference"] = pd.to_numeric(s["difference"], errors="coerce").fillna(0).astype(int)
    s["status"] = s["status"].fillna("UNKNOWN").astype(str).str.strip().str.upper()
    s["kode_barang"] = s["product_id"].astype(str).str.strip()
    if "warehouse_id" in s.columns:
        s["gudang"] = s["warehouse_id"].map(
            lambda v: "Tanpa gudang" if pd.isna(v)
            else peta_gudang.get(_kunci_gudang(v), f"Gudang {_kunci_gudang(v)}")
        )
    else:
        s["gudang"] = "Tanpa gudang"
    if "created_at" in s.columns:
        s["dibuat"] = to_naive_dt(s["created_at"])
    else:
        s["dibuat"] = pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    s["abs_selisih"] = s["difference"].abs()
    return s


def load_selisih(token: str, peta_gudang: dict, selisih_db: pd.DataFrame | None = None):
    """Return (data_selisih, catatan). Urutan: API -> DB -> CSV lokal."""
    err_api = None
    if token:
        for ep in dict.fromkeys(ENDPOINT_SELISIH_KANDIDAT):
            raw, err = fetch_api(ep, token)
            if not err:
                s = normalisasi_selisih(pd.DataFrame(_extract_list(raw)), peta_gudang)
                if not s.empty:
                    return s, None
                err_api = f"Data selisih dari API ({ep}) kosong, atau nama kolomnya belum cocok."
                break
            if err_api is None:
                err_api = f"Selisih dari API ({ep}) gagal diambil: {err}"
            if "404" not in err:      # selain 404 (token salah, server mati) tidak perlu coba route lain
                break

    # Cadangan 1: tabel selisih di database
    err_db = None
    kandidat_db = selisih_db if selisih_db is not None else pd.DataFrame()
    if kandidat_db.empty:
        if _get_db_url():
            kandidat_db, err_db = _query_selisih_db()
        else:
            err_db = "DATABASE_URL belum terbaca (cek .streamlit/secrets.toml di folder tempat streamlit dijalankan)."
    if not kandidat_db.empty:
        s_db = normalisasi_selisih(kandidat_db, peta_gudang)
        if not s_db.empty:
            return s_db, None
    elif psycopg2 is None and _get_db_url():
        err_db = "Modul psycopg2 belum terpasang (pip install psycopg2-binary)."

    # Cadangan 2: CSV lokal
    s_csv = normalisasi_selisih(load_selisih_csv_raw(), {})
    if not s_csv.empty:
        return s_csv, None

    if err_api or err_db:
        bagian = [b for b in (err_api, f"Database: {err_db}" if err_db else None) if b]
        return pd.DataFrame(), " ".join(bagian)
    return pd.DataFrame(), None


# ---------- Logika data ----------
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
    df = stok.copy()
    df["jumlah_stok"] = pd.to_numeric(df["jumlah_stok"], errors="coerce").fillna(0)
    df = df.drop(columns=["minimum_stok"], errors="ignore")
    if not master.empty and {"kode_barang", "minimum_stok"} <= set(master.columns):
        df = df.merge(master[["kode_barang", "minimum_stok"]].drop_duplicates("kode_barang"),
                      on="kode_barang", how="left")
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
                tren = t.groupby(["minggu", "gudang"]).size().reset_index(name="jumlah_cek")
                fig = px.line(
                    tren, x="minggu", y="jumlah_cek", color="gudang", markers=True,
                    labels={"minggu": "Minggu", "jumlah_cek": "Barang dicek", "gudang": "Gudang"},
                )
                tampil_chart(fig, 340, legend=True)

    with kanan:
        with kartu("Kondisi stok"):
            s = df["status"].value_counts().reindex(["Aman", "Menipis", "Habis"]).fillna(0).reset_index()
            s.columns = ["status", "jumlah"]
            fig = px.pie(s, names="status", values="jumlah", hole=0.58, color="status",
                         color_discrete_map=WARNA_STATUS)
            fig.update_traces(textinfo="percent")
            tampil_chart(fig, 340, legend=True)

    kiri, kanan = st.columns(2)
    with kiri:
        with kartu("Stok per kategori"):
            k = df.groupby("kategori", as_index=False)["jumlah_stok"].sum().sort_values("jumlah_stok")
            fig = px.bar(k, x="jumlah_stok", y="kategori", orientation="h", text="jumlah_stok",
                         labels={"jumlah_stok": "Total stok", "kategori": ""})
            fig.update_traces(texttemplate="%{text:,.0f}", textposition="outside", cliponaxis=False,
                              marker_color=PALET[0])
            tampil_chart(fig, 300, legend=False)
    with kanan:
        with kartu("Stok per gudang"):
            g = df.groupby("gudang", as_index=False)["jumlah_stok"].sum()
            fig = px.bar(g, x="gudang", y="jumlah_stok", text="jumlah_stok", color="gudang",
                         labels={"jumlah_stok": "Total stok", "gudang": ""})
            fig.update_traces(texttemplate="%{text:,.0f}", textposition="outside", cliponaxis=False)
            tampil_chart(fig, 300, legend=False)


# ---------- Tab 2: Gudang & rak ----------
def tab_gudang_rak(df: pd.DataFrame):
    kiri, kanan = st.columns(2)

    with kiri:
        with kartu("Stok di tiap gudang"):
            g = df.groupby("gudang", as_index=False).agg(
                total_unit=("jumlah_stok", "sum"),
                sku_kosong=("status", lambda s: int((s == "Habis").sum())),
            )
            total_all = g["total_unit"].sum()
            g["porsi"] = (g["total_unit"] / total_all * 100).round(1) if total_all > 0 else 0.0
            fig = px.pie(g, names="gudang", values="total_unit", hole=0.5)
            fig.update_traces(textinfo="percent")
            tampil_chart(fig, 300, legend=True)
            tampil_df(
                g.rename(columns={"gudang": "Gudang", "total_unit": "Total stok",
                                  "sku_kosong": "Barang habis", "porsi": "Porsi"}),
                column_config={"Porsi": st.column_config.ProgressColumn("Porsi", format="%.1f%%",
                                                                       min_value=0, max_value=100)},
            )

    with kanan:
        with kartu("Stok per lorong rak"):
            if "letak_rak" not in df.columns or df["letak_rak"].replace("", pd.NA).dropna().empty:
                st.info("Data lokasi rak belum tersedia.")
                return
            r = df.assign(lorong=pd.to_numeric(
                df["letak_rak"].astype(str).str.extract(r"^[A-Z](\d+)-")[0])).dropna(subset=["lorong"])
            if r.empty:
                st.info("Format kode rak tidak dikenali (contoh yang benar: A18-2).")
                return
            r["lorong"] = r["lorong"].astype(int)
            z = r.groupby(["lorong", "gudang"], as_index=False)["jumlah_stok"].sum().sort_values("lorong")
            fig = px.bar(z, x="lorong", y="jumlah_stok", color="gudang", barmode="stack",
                         labels={"lorong": "Lorong", "jumlah_stok": "Total stok", "gudang": "Gudang"})
            fig.update_xaxes(type="category")
            tampil_chart(fig, 330, legend=True)

            top = (
                z.groupby("lorong", as_index=False)["jumlah_stok"].sum()
                .sort_values("jumlah_stok", ascending=False).head(5)
            )
            st.caption("5 lorong dengan stok terbanyak")
            tampil_df(top.rename(columns={"lorong": "Lorong", "jumlah_stok": "Total stok"}))


# ---------- Tab 3: Stok rendah ----------
def tab_stok_rendah(df: pd.DataFrame):
    habis = int((df["status"] == "Habis").sum())
    rendah = int((df["status"] == "Menipis").sum())
    c1, c2, c3 = st.columns(3)
    c1.metric("Stok habis", f"{habis:,}")
    c2.metric("Stok menipis", f"{rendah:,}")
    c3.metric("Perlu perhatian", f"{df.loc[df['status'] != 'Aman', 'kode_barang'].nunique():,}",
              help="Jumlah jenis barang yang habis atau menipis.")

    with st.container(border=True):
        a, b = st.columns(2)
        pilihan = a.multiselect("Status", ["Habis", "Menipis"], default=["Habis", "Menipis"])
        gudang_opsi = sorted(df["gudang"].unique())
        gudang_pilih = b.multiselect("Gudang", gudang_opsi, default=gudang_opsi, key="gudang_stok_menipis")

        tabel = df[df["status"].isin(pilihan) & df["gudang"].isin(gudang_pilih)].sort_values(["status", "jumlah_stok"])
        tampil_df(
            tabel[["kode_barang", "nama_barang", "gudang", "letak_rak",
                   "jumlah_stok", "minimum_stok", "status", "hari_sejak_cek"]],
            column_config={
                "kode_barang": "Kode",
                "nama_barang": st.column_config.TextColumn("Nama barang", width="medium"),
                "gudang": "Gudang",
                "letak_rak": "Rak",
                "jumlah_stok": st.column_config.NumberColumn("Stok", format="%d"),
                "minimum_stok": st.column_config.NumberColumn("Min.", format="%d"),
                "status": "Status",
                "hari_sejak_cek": st.column_config.NumberColumn("Hari dicek", format="%d"),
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
                fig = px.treemap(pohon, path=[px.Constant("Semua"), "kategori", "subkategori"],
                                 values="total_unit", color_discrete_sequence=PALET)
                fig.update_traces(textinfo="label+value")
                tampil_chart(fig, 380, legend=False)
    with kanan:
        with kartu("Stok per kategori"):
            fig = px.bar(utama.sort_values("total_unit"), x="total_unit", y="kategori", orientation="h",
                         text="total_unit", labels={"total_unit": "Total stok", "kategori": ""})
            fig.update_traces(texttemplate="%{text:,.0f}", textposition="outside", cliponaxis=False,
                              marker_color=PALET[0])
            tampil_chart(fig, 380, legend=False)

    with st.container(border=True):
        tingkat = st.radio("Tampilkan per", ["Kategori", "Subkategori"], horizontal=True)
        if tingkat == "Kategori":
            tampil_df(
                utama.rename(columns={"kategori": "Kategori", "total_unit": "Total stok",
                                      "jumlah_sku": "Jenis barang", "sku_aktif": "Tersedia", "porsi": "Porsi"}),
                column_config={"Porsi": st.column_config.ProgressColumn("Porsi", format="%.1f%%",
                                                                       min_value=0, max_value=100)},
            )
        else:
            tampil_df(
                sub.sort_values(["kategori", "total_unit"], ascending=[True, False]).rename(columns={
                    "kategori": "Kategori", "subkategori": "Subkategori", "total_unit": "Total stok",
                    "jumlah_sku": "Jenis barang", "sku_aktif": "Tersedia"}),
            )


# ---------- Tab 5: Rekonsiliasi kasir ----------
def tab_rekonsiliasi(stok: pd.DataFrame, kasir: pd.DataFrame, f: dict):
    if kasir.empty:
        st.info("Data kasir belum ditemukan. Pastikan `DATABASE_URL` terisi dan tabel `import_items` berisi data, "
                "atau taruh file CSV kasir di folder `data/kasir/`.")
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
        status = merge_str.map({"both": "Cocok", "left_only": "Hanya ada di kasir",
                                "right_only": "Hanya ada di gudang"})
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
    c2.metric("Beda jumlah", f"{ringkas['Jumlah beda'].sum():,}")
    c3.metric("Cuma di kasir", f"{ringkas['Hanya ada di kasir'].sum():,}")
    c4.metric("Cuma di gudang", f"{ringkas['Hanya ada di gudang'].sum():,}")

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
            fig.update_traces(textinfo="value", sort=False)
            fig.add_annotation(text=f"<b>{persen_sesuai:.1f}%</b><br>sesuai", showarrow=False, font_size=16)
            tampil_chart(fig, 340, legend=True)

    with kanan:
        with kartu("Seberapa besar selisihnya"):
            beda = semua_det[semua_det["status"] == "Jumlah beda"]
            hanya_kasir = semua_det[semua_det["status"] == "Hanya ada di kasir"]
            hanya_gudang = semua_det[semua_det["status"] == "Hanya ada di gudang"]

            if beda.empty and hanya_kasir.empty and hanya_gudang.empty:
                st.success("Semua barang cocok dan jumlah stok sesuai.")
            else:
                if not beda.empty:
                    sebaran = (
                        beda.groupby("selisih")
                        .size()
                        .reset_index(name="jumlah_barang")
                        .sort_values("selisih")
                    )
                    sebaran["label"] = sebaran["selisih"].map(
                        lambda v: f"{int(v):+d}"
                    )
                    sebaran["arah"] = sebaran["selisih"].map(
                        lambda v: "Kasir lebih sedikit" if v < 0 else "Kasir lebih banyak"
                    )
                    fig = px.bar(
                        sebaran,
                        x="label",
                        y="jumlah_barang",
                        color="arah",
                        text="jumlah_barang",
                        color_discrete_map={
                            "Kasir lebih sedikit": "#F59E0B",
                            "Kasir lebih banyak": "#4F46E5",
                        },
                        category_orders={"label": sebaran["label"].tolist()},
                        labels={
                            "label": "Selisih (kasir − gudang)",
                            "jumlah_barang": "Jumlah barang",
                        },
                    )
                    fig.update_traces(textposition="outside", cliponaxis=False)
                    tampil_chart(fig, 340, legend=True)
                else:
                    st.info("Tidak ada barang dengan perbedaan jumlah stok.")

                if not hanya_kasir.empty or not hanya_gudang.empty:
                    st.warning(
                        f"Ada {len(hanya_kasir):,} barang hanya di kasir "
                        f"dan {len(hanya_gudang):,} barang hanya di gudang. "
                        "Periksa kecocokan kode barang pada daftar di bawah."
                    )


    if len(ringkas) > 1:
        with kartu("Perbandingan antar file kasir (%)"):
            long = ringkas.melt(id_vars="batch", value_vars=urutan_status, var_name="status", value_name="jumlah")
            fig = px.bar(long, x="jumlah", y="batch", color="status", orientation="h", barmode="relative",
                         color_discrete_map=warna_status, category_orders={"status": urutan_status},
                         labels={"jumlah": "Jumlah barang", "batch": "", "status": "Status"})
            fig.update_layout(barnorm="percent")
            fig.update_xaxes(ticksuffix="%")
            tampil_chart(fig, 140 + 60 * len(ringkas), legend=True)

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
        min_selisih = b.number_input("Selisih minimal", min_value=0, value=0, step=1)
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


# ---------- Tab 6: Selisih stok ----------
def tab_selisih(sel: pd.DataFrame, master: pd.DataFrame, f: dict, catatan: str | None):
    if catatan:
        st.info(catatan)
    if sel.empty:
        return

    nama_peta = (master.drop_duplicates("kode_barang").set_index("kode_barang")["nama_barang"]
                 if not master.empty else pd.Series(dtype=str))
    d = sel.copy()
    d["nama_barang"] = d["kode_barang"].map(nama_peta).fillna(d["kode_barang"])

    d = d[d["gudang"].isin(f["gudang"])]
    if f["cari"]:
        d = d[
            d["nama_barang"].str.contains(f["cari"], case=False, na=False, regex=False)
            | d["kode_barang"].str.contains(f["cari"], case=False, na=False, regex=False)
        ]
    if not f["semua_periode"]:
        akhir = f["end"] + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
        d = d[d["dibuat"].isna() | d["dibuat"].between(f["start"], akhir)]

    if d.empty:
        st.info("Tidak ada data selisih untuk filter ini.")
        return

    status_selesai = {"RESOLVED", "SELESAI", "DONE", "COMPLETED"}
    d["terbuka"] = ~d["status"].isin(status_selesai)
    terbuka = d[d["terbuka"]]
    total_terbuka = int(terbuka["abs_selisih"].sum())
    selesai = int((~d["terbuka"]).sum())
    persen_selesai = selesai / len(d) * 100

    c1, c2, c3 = st.columns(3)
    c1.metric("Selisih belum selesai", f"{total_terbuka:,}",
              help="Jumlah selisih (absolut) dari kasus yang belum selesai.")
    c2.metric("Kasus belum selesai", f"{len(terbuka):,}")
    c3.metric("Sudah selesai", f"{persen_selesai:.1f}%", help=f"{selesai:,} dari {len(d):,} kasus.")

    urut = ["BELUM_DICEK", "OPEN", "IN_PROGRESS", "SELESAI", "RESOLVED"]
    ada = set(d["status"])
    status_ada = [s for s in urut if s in ada] + sorted(ada - set(urut))

    kiri, kanan = st.columns(2)
    with kiri:
        with kartu("Jumlah kasus berdasarkan status"):
            per = d["status"].value_counts().reindex(status_ada).reset_index()
            per.columns = ["status", "jumlah"]
            fig = px.bar(per, x="status", y="jumlah", text="jumlah", color="status",
                         category_orders={"status": status_ada},
                         labels={"status": "Status", "jumlah": "Jumlah kasus"})
            fig.update_traces(textposition="outside", cliponaxis=False)
            tampil_chart(fig, 320, legend=False)
    with kanan:
        with kartu("Kasus baru per minggu"):
            t = d.dropna(subset=["dibuat"]).copy()
            if t.empty:
                st.info("Belum ada tanggal pembuatan kasus.")
            else:
                t["minggu"] = t["dibuat"].dt.to_period("W").dt.start_time
                tren = t.groupby("minggu").size().reset_index(name="kasus_baru")
                fig = px.line(tren, x="minggu", y="kasus_baru", markers=True,
                              labels={"minggu": "Minggu", "kasus_baru": "Kasus baru"})
                tampil_chart(fig, 320, legend=False)

    kiri, kanan = st.columns(2)
    with kiri:
        with kartu("10 barang dengan selisih terbesar (belum selesai)"):
            if terbuka.empty:
                st.success("Tidak ada selisih yang belum selesai.")
            else:
                top = (
                    terbuka.groupby("nama_barang", as_index=False)["abs_selisih"].sum()
                    .sort_values("abs_selisih").tail(10)
                )
                fig = px.bar(top, x="abs_selisih", y="nama_barang", orientation="h", text="abs_selisih",
                             labels={"abs_selisih": "Total selisih (unit)", "nama_barang": ""})
                fig.update_traces(texttemplate="%{text:,}", textposition="outside", cliponaxis=False,
                                  marker_color=PALET[0])
                tampil_chart(fig, 420, legend=False)
    with kanan:
        with kartu("Selisih belum selesai per gudang"):
            if terbuka.empty:
                st.success("Tidak ada selisih yang belum selesai.")
            else:
                g = terbuka.groupby("gudang", as_index=False)["abs_selisih"].sum()
                fig = px.bar(g, x="gudang", y="abs_selisih", text="abs_selisih", color="gudang",
                             labels={"abs_selisih": "Total selisih (unit)", "gudang": ""})
                fig.update_traces(texttemplate="%{text:,}", textposition="outside", cliponaxis=False)
                tampil_chart(fig, 420, legend=False)

    with st.container(border=True):
        st.markdown("**Daftar selisih**")
        a, b = st.columns(2)
        status_pilih = a.multiselect("Status", status_ada, default=status_ada, key="status_selisih")
        gudang_opsi = sorted(d["gudang"].unique())
        gudang_pilih = b.multiselect("Gudang", gudang_opsi, default=gudang_opsi, key="gudang_selisih")

        tabel = d[d["status"].isin(status_pilih) & d["gudang"].isin(gudang_pilih)].copy()
        tabel["tanggal"] = tabel["dibuat"].dt.date
        tabel = tabel.sort_values("abs_selisih", ascending=False)
        tampil_df(
            tabel[["kode_barang", "nama_barang", "gudang", "difference", "status", "tanggal"]],
            column_config={
                "kode_barang": "Kode",
                "nama_barang": st.column_config.TextColumn("Nama barang", width="medium"),
                "gudang": "Gudang",
                "difference": st.column_config.NumberColumn("Selisih", format="%d"),
                "status": "Status",
                "tanggal": st.column_config.DateColumn("Tanggal", format="DD MMM YYYY"),
            },
            height=420,
        )
        st.caption(f"Menampilkan {len(tabel):,} kasus.")


# ---------- Filter ----------
def filter_bar(stok: pd.DataFrame) -> dict:
    tgl = (stok["tanggal_pengecekan_terakhir"].dropna()
           if "tanggal_pengecekan_terakhir" in stok.columns else pd.Series(dtype="datetime64[ns]"))
    tmin, tmax = (TODAY, TODAY) if tgl.empty else (tgl.min().normalize(), tgl.max().normalize())

    with st.container(border=True):
        r1 = st.columns(3)
        preset = r1[0].selectbox(
            "Periode pengecekan",
            ["Semua", "7 hari terakhir", "30 hari terakhir", "90 hari terakhir", "Kustom"],
            help="Dihitung mundur dari tanggal pengecekan terbaru di data.",
        )
        gudang_opsi = sorted(stok["gudang"].dropna().unique()) if "gudang" in stok.columns else []
        gudang = r1[1].multiselect("Gudang", gudang_opsi, default=gudang_opsi)

        kategori_opsi = sorted(stok["kategori"].dropna().unique()) if "kategori" in stok.columns else []
        kategori = r1[2].multiselect("Kategori", kategori_opsi, default=kategori_opsi)

        r2 = st.columns(2)
        sub_opsi = (sorted(stok.loc[stok["kategori"].isin(kategori), "subkategori"].dropna().unique())
                    if "subkategori" in stok.columns else [])
        subkategori = r2[0].multiselect("Subkategori", sub_opsi, default=[], placeholder="Semua subkategori")
        cari = r2[1].text_input("Cari produk / kode", placeholder="mis. socks, FKS-SOC").strip()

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
    token_awal, sumber_token = _ambil_token_otomatis()
    if st.session_state.get("streamlit_ticket_error"):
        st.error(st.session_state["streamlit_ticket_error"])
    if "jwt_token_input" not in st.session_state:
        st.session_state["jwt_token_input"] = token_awal

    judul, tombol = st.columns([3, 1])
    judul.title("📦 Dashboard Stok AkutuStocks")
    if tombol.button("Muat ulang data"):
        st.cache_data.clear()
        st.rerun()

    with st.expander("Koneksi ke website (API)", expanded=False):
        token_input = st.text_input(
            "JWT Bearer Token",
            type="password",
            key="jwt_token_input",
            placeholder="Tempel token JWT dari login atau kirim via ?token=...",
        ).strip()
        if token_input != st.session_state.get("jwt_token", ""):
            st.session_state["jwt_token"] = token_input
            sumber_token = "input manual" if token_input else ""
        token = st.session_state.get("jwt_token", "").strip()
        if token and sumber_token:
            st.caption(f"Token aktif ({sumber_token}) · API: {API_URL}")
        else:
            st.caption(f"API: {API_URL}")

    master, stok, peta_gudang, selisih_db, sumber, catatan = ambil_data(token)
    if catatan:
        st.info(catatan)

    if not stok.empty:
        stok["tanggal_pengecekan_terakhir"] = to_naive_dt(stok["tanggal_pengecekan_terakhir"])

    f = filter_bar(stok)

    if not f["gudang"] or not f["kategori"]:
        st.warning("Pilih minimal satu gudang dan satu kategori.")
        st.stop()

    stok_f = terapkan_filter(stok, f)
    stok_rekon = terapkan_filter(stok, f, dengan_periode=False)

    periode = "Semua periode" if f["semua_periode"] else f"{f['start']:%d %b %Y} – {f['end']:%d %b %Y}"
    info = [f"Sumber: {sumber}", periode, f"{len(f['gudang'])} gudang", f"{len(f['kategori'])} kategori"]
    if f["subkategori"]:
        info.append(f"{len(f['subkategori'])} subkategori")
    if f["cari"]:
        info.append(f"Cari: “{f['cari']}”")
    st.caption(" · ".join(info))

    if stok_f.empty:
        st.warning("Tidak ada data yang cocok dengan filter. Coba perluas periode atau ganti kata pencarian.")
        st.stop()

    df = hitung_status(master, stok_f)

    k1, k2, k3 = st.columns(3)
    k1.metric("Total stok", f"{int(df['jumlah_stok'].sum()):,}")
    k2.metric("Jenis barang", f"{df['kode_barang'].nunique():,}")
    k3.metric("Stok habis", f"{int((df['status'] == 'Habis').sum()):,}",
              help="Barang dengan stok 0, dihitung per gudang.")
    k4, k5, _ = st.columns(3)
    k4.metric("Stok menipis", f"{int((df['status'] == 'Menipis').sum()):,}",
              help="Stok sudah di batas minimum atau kurang, tapi belum habis.")
    k5.metric(f"Belum dicek > {BATAS_HARI_CEK} hari", f"{int((df['hari_sejak_cek'] > BATAS_HARI_CEK).sum()):,}")

    sel, catatan_sel = load_selisih(token, peta_gudang, selisih_db)

    t1, t2, t3, t4, t5, t6 = st.tabs([
        "Ringkasan", "Gudang & Rak", "Stok Menipis", "Kategori", "Cocokkan Kasir", "Selisih Stok",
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
        tab_rekonsiliasi(stok_rekon, load_kasir(), f)
    with t6:
        tab_selisih(sel, master, f, catatan_sel)


if __name__ == "__main__":
    main()