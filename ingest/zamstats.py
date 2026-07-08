"""Zambia refined copper export volumes and earnings, from ZamStats.

ZamStats publishes a monthly "Copper Export Earnings" post; the WordPress
JSON API is open, and each post states both the current and prior month in
parseable prose, e.g.:

  "Export earnings from refined copper decreased by 10.5 percent from
   K19.4 billion in February 2026 to K17.3 billion in March 2026. Refined
   Copper export volumes decreased by 11.2 percent from 77.2 thousand Mt
   in February 2026 to 68.6 thousand Mt in March 2026."

Note: these are refined copper EXPORT volumes (the FX-relevant series and
the one that reacts to smelter curtailment), not mine production. Mine
production is only quarterly.
"""
import re
from datetime import datetime

import pandas as pd
import requests

from config import USER_AGENT
from storage import save_series

API = "https://www.zamstats.gov.zm/wp-json/wp/v2/posts"

MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"])}

_EARN_RE = re.compile(
    r"from\s+K([\d,.]+)\s+billion\s+in\s+(\w+)\s+(\d{4})\s+to\s+"
    r"K([\d,.]+)\s+billion\s+in\s+(\w+)\s+(\d{4})", re.I)
_VOL_RE = re.compile(
    r"from\s+([\d,.]+)\s+thousand\s+Mt\s+in\s+(\w+)\s+(\d{4})\s+to\s+"
    r"([\d,.]+)\s+thousand\s+Mt\s+in\s+(\w+)\s+(\d{4})", re.I)


def _month_date(name, year):
    m = MONTHS.get(name.lower())
    return datetime(int(year), m, 1) if m else None


def fetch_posts(max_pages=10):
    posts, seen = [], set()
    # "cooper" catches ZamStats' own typo in some older post slugs/titles
    for term in ("copper export earnings", "cooper export earnings"):
        for page in range(1, max_pages + 1):
            resp = requests.get(
                API,
                params={"search": term, "per_page": 100, "page": page},
                headers={"User-Agent": USER_AGENT},
                timeout=60,
            )
            if resp.status_code == 400:  # past the last page
                break
            resp.raise_for_status()
            batch = resp.json()
            if not batch:
                break
            for p in batch:
                if p["id"] not in seen:
                    seen.add(p["id"])
                    posts.append(p)
            if len(batch) < 100:
                break
    return [p for p in posts
            if re.search(r"co+p+er export earnings",
                         p["title"]["rendered"].lower())]


def parse_post(post):
    text = re.sub(r"<[^>]+>", " ", post["content"]["rendered"])
    text = re.sub(r"\s+", " ", text)
    rows = {}
    m = _VOL_RE.search(text)
    if m:
        for val, mon, yr in [(m[1], m[2], m[3]), (m[4], m[5], m[6])]:
            date = _month_date(mon, yr)
            if date:
                rows.setdefault(date, {})["volume_kt"] = float(val.replace(",", ""))
    m = _EARN_RE.search(text)
    if m:
        for val, mon, yr in [(m[1], m[2], m[3]), (m[4], m[5], m[6])]:
            date = _month_date(mon, yr)
            if date:
                rows.setdefault(date, {})["earnings_kzmw_bn"] = float(val.replace(",", ""))
    return [{"date": d, **v} for d, v in rows.items()]


def fetch_monthly_pdf_rows(n=3):
    """Same sentences appear in 'The Monthly' PDFs, often a month fresher."""
    from io import BytesIO

    from pypdf import PdfReader

    resp = requests.get(
        "https://www.zamstats.gov.zm/wp-json/wp/v2/media",
        params={"search": "The Monthly", "per_page": n, "orderby": "date"},
        headers={"User-Agent": USER_AGENT},
        timeout=60,
    )
    resp.raise_for_status()
    rows = []
    for item in resp.json():
        url = item.get("source_url", "")
        if not url.endswith(".pdf"):
            continue
        try:
            pdf = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=120)
            reader = PdfReader(BytesIO(pdf.content))
            text = " ".join(
                (p.extract_text() or "") for p in reader.pages
                if "Refined Copper" in (p.extract_text() or "")
            )
            text = re.sub(r"\s+", " ", text)
            rows.extend(parse_post({"content": {"rendered": text}}))
        except Exception as exc:
            print(f"  monthly pdf {url.rsplit('/', 1)[-1]}: {exc}")
    return rows


def run():
    posts = fetch_posts()
    rows = []
    # oldest first, so later (revised) posts win the dedup
    for post in sorted(posts, key=lambda p: p["date"]):
        rows.extend(parse_post(post))
    rows.extend(fetch_monthly_pdf_rows())
    if not rows:
        raise ValueError("ZamStats: no copper posts parsed (format change?)")
    df = pd.DataFrame(rows)
    df = df.groupby("date", as_index=False).last()
    saved = save_series(df, "copper_zambia_exports")
    last = saved.dropna(subset=["volume_kt"]).iloc[-1]
    return {
        "posts": len(posts),
        "months": len(saved),
        "range": f"{saved['date'].min().date()} -> {saved['date'].max().date()}",
        "latest": f"{last['date']:%b %Y}: {last['volume_kt']}kt, "
                  f"K{last.get('earnings_kzmw_bn', float('nan'))}bn",
    }


if __name__ == "__main__":
    print(run())
