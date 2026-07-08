"""Monthly Kariba turbine discharge & inflows from ZRA annual reports.

Each annual report carries an "Operating Hydrology" schematic with twelve
monthly turbine-flow values (BCM) and a water-balance table with the annual
total. PDF text extraction scrambles the layout, but the annual total is a
checksum: we scan every page for a sliding window of 12 floats whose sum
matches the printed annual figure within tolerance. The same trick recovers
monthly catchment inflows against the inflow sub-total.

Fills the 2010-2025 gaps in the wayback daily series at monthly resolution,
from the authoritative source. Reports are ~10MB each, cached in
data/cache/zra_annual/; run() skips years already ingested.
"""
import calendar
import re
from datetime import datetime
from io import BytesIO

import pandas as pd
import requests
from bs4 import BeautifulSoup

from config import DATA, USER_AGENT
from storage import load_series, save_series

PUBS_URL = "https://www.zambezira.org/media-centre/publications"
CACHE = DATA / "cache" / "zra_annual"
SERIES = "kariba_hydrology_monthly"

_FLOAT_RE = re.compile(r"\d{1,2}\.\d{2}")
_TURBINE_RE = re.compile(r"Turbine\s+Discharge\s+(\d{1,2}[.,]\d{2})")
# the comparative water-balance table lists up to 3 years side by side
_TURBINE3_RE = re.compile(
    r"Turbine\s+Discharge\s+(\d{1,2}[.,]\d{2})"
    r"(?:\s+(\d{1,2}[.,]\d{2}))?(?:\s+(\d{1,2}[.,]\d{2}))?")
_INFLOW_RE = re.compile(r"Sub[- ]?total\s*\(BCM\)\s*(\d{1,3}[.,]\d{2})")
_YEAR_RE = re.compile(r"ANNUAL\s+REPORT\s+(20\d{2})", re.I)


def list_reports():
    resp = requests.get(PUBS_URL, headers={"User-Agent": USER_AGENT}, timeout=60)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    urls = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.lower().endswith(".pdf") and "annual" in href.lower():
            if href.startswith("/"):
                href = "https://www.zambezira.org" + href
            urls.append(href)
    return sorted(set(urls))


def _download(url):
    from urllib.parse import unquote

    CACHE.mkdir(parents=True, exist_ok=True)
    # decode %20 etc BEFORE sanitising, else "%2028th" reads as year 2028
    decoded = unquote(url.rsplit("/", 1)[-1])
    name = re.sub(r"[^A-Za-z0-9.]+", "_", decoded)[:80]
    path = CACHE / name
    if not path.exists():
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=300)
        resp.raise_for_status()
        path.write_bytes(resp.content)
    return path


def _find_monthly_row(floats, target, tol=0.02):
    """Sliding window of 12 consecutive floats summing to `target`."""
    for i in range(len(floats) - 11):
        window = floats[i : i + 12]
        s = sum(window)
        if target > 0 and abs(s - target) / target <= tol:
            return window
    return None


def _page_numbers_xy(pdf, page_index):
    """Numeric tokens with reliable (x, y) via pdfplumber word extraction.

    (pypdf's text visitor loses the transformation matrix inside form
    XObjects — most schematic values came back at (0,0).) Run-together
    tokens like '2.912.80' get x interpolated across the word width.
    """
    words = pdf.pages[page_index].extract_words()
    nums = []
    for w in words:
        text = w["text"].replace("�", ".")
        for m in re.finditer(r"\d{1,2}\.\d{2}", text):
            frac = m.start() / max(len(text), 1)
            nums.append({
                "v": float(m[0]),
                "x": w["x0"] + frac * (w["x1"] - w["x0"]),
                "y": w["top"],
            })
    return nums


def _find_monthly_row_xy(pdf, page_index, target, tol=0.01, y_tol=3.0):
    """Find 12 values on one visual line summing to `target`; x-order = months.

    PDF text-stream order scrambles the schematic, so a plain sliding
    window can return the right values in the wrong month order (or a
    near-sum impostor). Grouping by y and sorting by x recovers the true
    Jan..Dec layout.
    """
    nums = [n for n in _page_numbers_xy(pdf, page_index)
            if 0.02 <= n["v"] <= 14.99]
    if len(nums) < 12:
        return None
    nums.sort(key=lambda n: n["y"])
    seen_y = set()
    for anchor in nums:
        key = round(anchor["y"] / y_tol)
        if key in seen_y:
            continue
        seen_y.add(key)
        line = sorted(
            (n for n in nums if abs(n["y"] - anchor["y"]) <= y_tol),
            key=lambda n: n["x"],
        )
        if len(line) < 12:
            continue
        for j in range(len(line) - 11):
            window = line[j : j + 12]
            s = sum(n["v"] for n in window)
            if abs(s - target) / target <= tol:
                return [n["v"] for n in window]
    return None


def parse_report(path):
    """-> (report_year, monthly_turbine_bcm[12] or None, monthly_inflow[12] or None).

    Report year comes from the filename where possible (content mentions
    other years first, e.g. the 2024 report references 2023 early). Monthly
    rows are found by the checksum window over floats filtered to plausible
    monthly-BCM magnitudes, stripping level/storage/axis numbers that
    interleave with the row in the scrambled schematic text.
    """
    from pypdf import PdfReader

    # digit boundaries so "28th" or run-together tokens can't fake a year
    fname_years = re.findall(r"(?<!\d)(20[012]\d)(?!\d)", path.name)
    year = int(fname_years[0]) if fname_years else None

    reader = PdfReader(path)
    pages = list(reader.pages[:60])
    texts = []
    content_years = []
    annual_3yr = []
    turbine_total = inflow_total = None
    for page in pages:
        t = page.extract_text() or ""
        t = t.replace("�", ".").replace(" ", " ")
        # some reports render the decimal point as a mid-dot or odd glyph
        t = re.sub(r"(\d)[·•](\d)", r"\1.\2", t)
        texts.append(t)
        content_years.extend(int(y) for y in _YEAR_RE.findall(t))
        if turbine_total is None and "Turbine Discharge" in t:
            tm = _TURBINE3_RE.search(t)
            if tm:
                turbine_total = float(tm[1].replace(",", "."))
                annual_3yr.extend(
                    float(g.replace(",", ".")) for g in tm.groups() if g
                )
                im = _INFLOW_RE.search(t)
                if im:
                    inflow_total = float(im[1].replace(",", "."))
    if year is None and content_years:
        year = max(set(content_years), key=content_years.count)
    annuals = (
        {year - i: v for i, v in enumerate(annual_3yr)} if year else {}
    )
    if year is None or turbine_total is None:
        return year, None, None, annuals

    turbine = inflow = None
    import pdfplumber

    with pdfplumber.open(path) as pdf:
        for i, t in enumerate(texts):
            if "TURBINE" not in t.upper():
                continue
            if turbine is None:
                turbine = _find_monthly_row_xy(pdf, i, turbine_total)
            if inflow is None and inflow_total:
                inflow = _find_monthly_row_xy(pdf, i, inflow_total)
            if turbine is not None and (inflow is not None or not inflow_total):
                break
    return year, turbine, inflow, annuals


def _rows(year, turbine, inflow):
    rows = []
    for m in range(12):
        ndays = calendar.monthrange(year, m + 1)[1]
        row = {"date": datetime(year, m + 1, 1)}
        if turbine:
            row["turbine_bcm"] = turbine[m]
            row["turbine_m3s"] = round(turbine[m] * 1e9 / (ndays * 86400), 0)
        if inflow:
            row["inflow_bcm"] = inflow[m]
        rows.append(row)
    return rows


def run(force=False):
    existing = load_series(SERIES)
    have_years = (set(existing["date"].dt.year.unique())
                  if not existing.empty else set())
    out, rows = {}, []
    annuals_by_report = {}  # report_year -> {year: bcm}
    for url in list_reports():
        try:
            path = _download(url)
            year, turbine, inflow, annuals = parse_report(path)
        except Exception as exc:
            out[url.rsplit("/", 1)[-1][:40]] = f"FAILED: {str(exc)[:60]}"
            continue
        if year is None:
            out[url.rsplit("/", 1)[-1][:40]] = "no year found"
            continue
        if annuals:
            annuals_by_report[year] = annuals
        if year in have_years and not force:
            out[year] = "already ingested"
            continue
        if turbine is None:
            out[year] = "monthly turbine row not found (image-era schematic)"
            continue
        rows.extend(_rows(year, turbine, inflow))
        out[year] = (f"turbine {sum(turbine):.1f} BCM"
                     + (f", inflow {sum(inflow):.1f} BCM" if inflow else ""))
    if rows:
        save_series(pd.DataFrame(rows), SERIES)
    # annual anchors: the same-year report is authoritative; older mentions
    # of that year fill in only where no same-year report exists
    merged = {}
    for report_year in sorted(annuals_by_report):
        for y, v in annuals_by_report[report_year].items():
            if y not in merged or report_year == y:
                merged[y] = v
    if merged:
        adf = pd.DataFrame(
            [{"date": datetime(y, 1, 1), "turbine_bcm": v}
             for y, v in sorted(merged.items())]
        )
        save_series(adf, "kariba_hydrology_annual")
        out["annual_anchors"] = f"{len(merged)} years " \
                                f"({min(merged)}-{max(merged)})"
    return out


if __name__ == "__main__":
    for k, v in sorted(run().items(), key=str):
        print(k, "->", v)
