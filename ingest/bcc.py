"""DRC copper & cobalt production from the BCC monthly statistics bulletin.

The Banque Centrale du Congo publishes a monthly "Bulletin mensuel
d'informations statistiques" (~18MB PDF, slow server, ~4-5 month data lag).
Tableau I.2 carries monthly production by product; the layout is: each
year's ANNUAL total row precedes that year's monthly rows, so the parser
assigns months to the most recent annual row seen. Copper is the first
numeric column (t), cobalt the second; missing values appear as "…".
Monthly blocks sum to the annual rows (verified for 2022-2024) — the
parser enforces this within 2% for completed years.
"""
import re
from datetime import datetime

import pandas as pd
import requests
from bs4 import BeautifulSoup

from config import DATA, USER_AGENT
from storage import save_series

LIST_URL = "https://www.bcc.cd/publications/bulletin-de-statistiques"
CACHE = DATA / "cache" / "bcc"

FR_MONTHS = {
    "janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4,
    "mai": 5, "juin": 6, "juillet": 7, "aout": 8, "août": 8,
    "septembre": 9, "octobre": 10, "novembre": 11,
    "decembre": 12, "décembre": 12,
}

_ANNUAL_RE = re.compile(r"^\s*(20\d{2})\s*(?:\(p\))?\s+([\d,]{4,})")
_MONTH_RE = re.compile(
    r"^\s*(Janvier|F[ée]vrier|Mars|Avril|Mai|Juin|Juillet|Ao[ûu]t|"
    r"Septembre|Octobre|Novembre|D[ée]cembre)\s+(.*)$"
)
_NUM_RE = re.compile(r"[\d,]+|…|-")
_ISSUE_RE = re.compile(r"/publications/bulletin-de-statistiques/(\d{4})-(\d{2})-\d{2}$")


def latest_bulletin_url():
    """Newest bulletin PDF and its month.

    BCC restructured the site in Aug 2026: the listing no longer carries PDF
    links, only one dated issue page per month (.../bulletin-de-statistiques/
    YYYY-MM-DD, the month end). The PDF sits on resources.bcc.cd and is linked
    only from that issue page.
    """
    resp = requests.get(LIST_URL, headers={"User-Agent": USER_AGENT}, timeout=120)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    issues = []
    for a in soup.find_all("a", href=True):
        m = _ISSUE_RE.search(a["href"].split("?")[0])
        if m:
            issues.append((int(m[1]), int(m[2]), a["href"]))
    if not issues:
        raise ValueError("BCC: no issue pages found on listing page")
    issues.sort()
    year, month, href = issues[-1]
    if href.startswith("/"):
        href = "https://www.bcc.cd" + href
    page = requests.get(href, headers={"User-Agent": USER_AGENT}, timeout=120)
    page.raise_for_status()
    for a in BeautifulSoup(page.text, "html.parser").find_all("a", href=True):
        low = a["href"].lower()
        if low.endswith(".pdf") and "bul" in low:
            return a["href"], datetime(year, month, 1)
    raise ValueError(f"BCC: no PDF link on issue page {href}")


def download(url: str, stamp: datetime):
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"bulletin_{stamp:%Y%m}.pdf"
    if path.exists():
        return path
    with requests.get(url, headers={"User-Agent": USER_AGENT}, stream=True,
                      timeout=900) as resp:
        resp.raise_for_status()
        with open(path, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=1 << 20):
                fh.write(chunk)
    return path


def _num(tok):
    tok = tok.strip()
    if not tok or tok in ("…", "-"):
        return None
    try:
        return float(tok.replace(",", ""))
    except ValueError:
        return None


def parse_production(path) -> pd.DataFrame:
    from pypdf import PdfReader

    reader = PdfReader(path)
    page_text = None
    for page in reader.pages:
        t = page.extract_text() or ""
        if "Cuivre" in t and "Cobalt" in t and "PERIODES" in t.upper():
            page_text = t
            break
    if page_text is None:
        raise ValueError("BCC: production table page not found")

    rows, annuals, current_year = [], {}, None
    for line in page_text.splitlines():
        am = _ANNUAL_RE.match(line)
        if am:
            current_year = int(am[1])
            annuals[current_year] = _num(am[2])
            continue
        mm = _MONTH_RE.match(line)
        if mm and current_year:
            toks = _NUM_RE.findall(mm[2])
            if not toks:
                continue
            copper = _num(toks[0])
            cobalt = _num(toks[1]) if len(toks) > 1 else None
            month = FR_MONTHS[mm[1].lower()]
            rows.append(
                {
                    "date": datetime(current_year, month, 1),
                    "copper_t": copper,
                    "cobalt_t": cobalt,
                }
            )
    df = pd.DataFrame(rows).dropna(subset=["copper_t"])
    if df.empty:
        raise ValueError("BCC: production table parsed to zero rows")
    # integrity: monthly blocks must sum to the annual rows (complete years)
    chk = df.groupby(df["date"].dt.year)["copper_t"].agg(["sum", "count"])
    for year, row in chk.iterrows():
        if row["count"] == 12 and annuals.get(year):
            gap = abs(row["sum"] - annuals[year]) / annuals[year]
            if gap > 0.02:
                raise ValueError(
                    f"BCC: {year} monthly sum {row['sum']:,.0f} vs annual "
                    f"{annuals[year]:,.0f} ({gap:.1%}) — parse misaligned"
                )
    return df


def run():
    url, stamp = latest_bulletin_url()
    path = download(url, stamp)
    df = parse_production(path)
    saved = save_series(df, "copper_drc_production")
    last = saved.iloc[-1]
    return {
        "bulletin": f"{stamp:%Y-%m}",
        "months": len(saved),
        "range": f"{saved['date'].min().date()} -> {saved['date'].max().date()}",
        "latest": f"{last['date']:%b %Y}: {last['copper_t']:,.0f}t Cu",
    }


if __name__ == "__main__":
    print(run())
