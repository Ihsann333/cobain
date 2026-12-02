import streamlit as st
from pathlib import Path

st.title("Tes Streamlit")
st.write("Kalau tulisan ini muncul, Streamlit di laptop sudah berjalan normal.")

data_dir = Path(__file__).parent / "data"
st.write(f"Folder data ditemukan: {data_dir.exists()}")
st.write(f"Isi folder data: {[p.name for p in data_dir.glob('*')] if data_dir.exists() else 'tidak ada'}")