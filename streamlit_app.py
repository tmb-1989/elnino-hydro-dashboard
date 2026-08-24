"""Streamlit wrapper: rebuild the dashboard from committed parquet and embed it.

The weekly refresh commits data/series/*.parquet; Streamlit Cloud redeploys
on push, so the app rebuilds output/dashboard.html from the freshest
committed data at startup. No ingestors run here — this is serve-only.
"""
import hashlib
from pathlib import Path

import streamlit as st

import build_dashboard

st.set_page_config(
    page_title="El Niño → southern Africa hydro monitor",
    page_icon="🌊",
    layout="wide",
)


def _data_fingerprint() -> str:
    """Hash of series file names+mtimes+sizes — cache key for the build."""
    root = Path(__file__).parent / "data" / "series"
    h = hashlib.md5()
    for f in sorted(root.glob("*.parquet")):
        stat = f.stat()
        h.update(f"{f.name}:{stat.st_mtime_ns}:{stat.st_size}".encode())
    return h.hexdigest()


@st.cache_data(show_spinner="Building dashboard from latest data…")
def _build(fingerprint: str) -> str:
    return Path(build_dashboard.build()).read_text()


html = _build(_data_fingerprint())

# The page carries its own <style>; give the iframe enough height that the
# outer Streamlit page does the scrolling, not a nested scrollbar.
st.components.v1.html(html, height=9000, scrolling=True)

st.caption(
    "Data refreshes with the weekly pipeline commit. "
    "Sources: NOAA CPC, Zambezi River Authority, NASA GSFC GWM, "
    "DAHITI (DGFI-TUM), ECMWF SEAS5, CHIRPS, ZamStats, ERB, BCC."
)
