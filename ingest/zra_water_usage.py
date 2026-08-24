"""Actual monthly per-utility water usage at Kariba, from ZRA annual reports.

Every annual report since 2019 carries a "Summary of Water Used for Power
Generation at Kariba Complex" table: monthly utilisation plan, actual use,
and % for Kariba North (ZESCO) and Kariba South (ZPC), plus cumulative
totals. This is the authoritative record of who actually drew what — the
series behind the 2025 ZESCO overuse (17.82 BCM used vs 14 allocated,
127%) — at annual publication lag.

Parsing notes, hard-won:
- 2021-2025 share a 9-number row: plan, actual, pct (North) | plan,
  actual, pct (South) | cum-plan, cum-used, pct. 2021/2022 percents are
  bare integers (no % sign); 2023+ carry % signs.
- 2023/2025 PDFs render the decimal point as U+FFFD ("810�00") and
  scatter spaces inside numbers ("1 , 100.00", "6 41.14"); tokens are
  repaired before parsing.
- 2019 is a BCM-denominated variant with variance columns:
  alloc, plan, actual, var%, var% (North) | plan, actual, var%, var%
  (South) | cum, pct%. Values are converted to MCM.
- Reports are read from the zra_annual cache; nothing is downloaded here.

Monthly actuals are validated against the table's own cumulative column
(last cum-used vs sum of months, 2% tolerance) before saving.
"""
import re

import pandas as pd
from pypdf import PdfReader

from config import DATA
from storage import save_series

CACHE = DATA / "cache" / "zra_annual"

MONTHS = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
     "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}

_TABLE_RE = re.compile(r"Water Used for Power Generation at Kariba", re.I)
# anchor the year to the table title, not prose (the 2019 report's prose
# says "January - December 2018" two lines above a 2019 table)
_YEAR_RE = re.compile(
    r"(?:MILLION|BILLION)\s+CUBIC\s+METERS?\s*\(?(?:MCM|BCM)\)?\s*"
    r"JANUARY\s*[–-]\s*\n?\s*DECEMBER\s*(20\d\d)", re.I)


def _repair_tokens(line):
    """Undo PDF extraction damage: U+FFFD decimals, split-up numbers."""
    line = line.replace("�", ".")
    toks = line.split()
    out = []
    for t in toks:
        if t in (",", ".") and out:
            out[-1] += t
        elif out and out[-1].endswith((",", ".")):
            out[-1] += t
        elif t.startswith((",", ".")) and out:
            out[-1] += t
        elif (out and re.fullmatch(r"\d{1,2}", out[-1])
              and re.fullmatch(r"\d{1,2}[.,][\d.,]+%?", t)
              and "," not in t):
            # "6" + "41.14" -> "641.14"; never merges an integer percent
            # with a comma-grouped number like "77" + "1,875.00"
            out[-1] += t
        else:
            out.append(t)
    return out


def _num(tok):
    return float(tok.replace(",", "").rstrip("%"))


def _row_values(nums):
    """Map one repaired row to (zesco_plan, zesco, zpc_plan, zpc, cum) MCM.

    Layouts, disambiguated by structure and scale rather than by year:
    - 9 numbers, none %-signed (2021/2022: percents are bare integers):
      plan, actual, pct | plan, actual, pct | cum-plan, cum-used, pct.
    - 6 non-% numbers at MCM scale (2023+): plan, actual | plan, actual |
      cum-plan, cum-used, with %-signed percents filtered out.
    - 6 non-% numbers at BCM scale (2019): alloc, plan, actual | plan,
      actual | cum. Converted to MCM.
    """
    nonpct = [_num(t) for t in nums if not t.endswith("%")]
    if len(nums) == 9 and len(nonpct) == 9:
        return nonpct[0], nonpct[1], nonpct[3], nonpct[4], nonpct[7]
    if len(nonpct) == 6:
        if nonpct[5] > 60:                      # cumulative in MCM
            return nonpct[0], nonpct[1], nonpct[2], nonpct[3], nonpct[5]
        return tuple(v * 1000 for v in
                     (nonpct[1], nonpct[2], nonpct[3], nonpct[4], nonpct[5]))
    return None


def _parse_page(text):
    """Return {month_num: (zesco_plan, zesco, zpc_plan, zpc)} in MCM."""
    ym = _YEAR_RE.search(text)
    year = int(ym[1]) if ym else None
    rows, cum_used = {}, None
    for raw in text.splitlines():
        toks = _repair_tokens(raw)
        if not toks or toks[0].upper() not in MONTHS:
            continue
        nums = [t for t in toks[1:] if re.fullmatch(r"[\d.,]+%?", t)]
        vals = _row_values(nums)
        if vals is None and len(nums) == 10:
            # one number split as "1" + "1,545.16" — retry with the single
            # 1-digit-plus-comma-number pair merged
            for i in range(len(nums) - 1):
                if (re.fullmatch(r"\d", nums[i])
                        and re.fullmatch(r"\d,[\d,]*\.\d\d", nums[i + 1])):
                    vals = _row_values(
                        nums[:i] + [nums[i] + nums[i + 1]] + nums[i + 2:])
                    if vals:
                        break
        if vals is None:
            continue
        zp, za, pp, pa, cu = vals
        rows[MONTHS[toks[0].upper()]] = (zp, za, pp, pa)
        cum_used = cu
    return year, rows, cum_used


def parse_report(path):
    rd = PdfReader(path)
    for pg in rd.pages:
        text = pg.extract_text() or ""
        if not _TABLE_RE.search(text):
            continue
        year, rows, cum = _parse_page(text)
        if len(rows) < 12 or year is None:
            continue
        total = sum(v[1] + v[3] for v in rows.values())
        if cum and abs(total - cum) / cum > 0.02:
            raise ValueError(
                f"{path.name}: monthly sum {total:,.0f} vs cumulative "
                f"{cum:,.0f} — parse misaligned")
        return year, rows
    return None, {}


def run():
    frames, summary = [], {}
    for path in sorted(CACHE.glob("*.pdf")):
        try:
            year, rows = parse_report(path)
        except ValueError as exc:
            summary[path.name[:30]] = f"FAIL {exc}"
            continue
        if not rows:
            summary[path.name[:30]] = "no usable table"
            continue
        frames.append(pd.DataFrame([
            {"date": pd.Timestamp(year, m, 1),
             "zesco_plan_mcm": zp, "zesco_mcm": za,
             "zpc_plan_mcm": pp, "zpc_mcm": pa}
            for m, (zp, za, pp, pa) in sorted(rows.items())
        ]))
        tot = frames[-1][["zesco_mcm", "zpc_mcm"]].sum()
        summary[year] = (f"ZESCO {tot.zesco_mcm/1000:.2f} BCM, "
                         f"ZPC {tot.zpc_mcm/1000:.2f} BCM")
    if not frames:
        raise ValueError("ZRA water usage: no tables parsed")
    saved = save_series(pd.concat(frames, ignore_index=True),
                        "kariba_water_usage_monthly")
    summary["months"] = len(saved)
    return summary


if __name__ == "__main__":
    print(run())
