#!/usr/bin/env python3
"""
Kumo Engine KPI - daily PyPI download tracker.

PyPI Stats (pypistats.org) is the source of truth. Every run:
  1. Downloads the per-day download counts for kumo-engine (with mirrors,
     same metric as before) for the last ~180 days PyPI Stats keeps.
  2. Rebuilds the CSV so each date holds the downloads made ON that date,
     and pypi_cumulative is the running total through that date.
     Dates older than PyPI Stats' window are kept from the existing CSV.
  3. Prints any date whose stored value differed from PyPI and was corrected.
  4. Re-embeds the CSV into dashboard.html.

PyPI Stats publishes a day's numbers about a day later, so the newest row is
normally YESTERDAY (UTC). No row is written for days PyPI has not published.

Safe to run any number of times a day. If PyPI Stats cannot be reached, the
script exits with an error and leaves the CSV untouched.

Usage:
  python3 fetch_kpis.py            # update CSV + dashboard
  python3 fetch_kpis.py --check    # only report differences, change nothing
"""

import csv
import json
import re
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

SCRIPT_DIR = Path(__file__).parent
CSV_PATH = SCRIPT_DIR / "kumo_engine_kpis.csv"
HTML_PATH = SCRIPT_DIR / "dashboard.html"

PYPI_PACKAGE = "kumo-engine"
CATEGORY = "with_mirrors"  # metric used since the tracker started
FIELDS = ["date", "pypi_daily", "pypi_cumulative"]
URL = f"https://pypistats.org/api/packages/{PYPI_PACKAGE}/overall"


def fetch_daily() -> dict:
    """Return {date: downloads} from PyPI Stats. Raises on failure."""
    last_err = None
    for attempt in range(3):
        try:
            req = Request(URL, headers={"Accept": "application/json",
                                        "User-Agent": "NVIDIA-KPI-Tracker/1.1"})
            with urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read())
            daily = {r["date"]: int(r["downloads"]) for r in data.get("data", [])
                     if r.get("category") == CATEGORY}
            if not daily:
                raise ValueError(f"no '{CATEGORY}' rows in PyPI Stats response")
            return daily
        except Exception as e:  # network error, 429 rate limit, bad JSON
            last_err = e
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"PyPI Stats fetch failed after 3 tries: {last_err}")


def load_csv() -> list:
    if not CSV_PATH.exists():
        return []
    with open(CSV_PATH, newline="") as f:
        return [r for r in csv.DictReader(f) if r.get("date")]


def save_csv(rows: list):
    with open(CSV_PATH, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def rebuild(existing: list, daily: dict) -> list:
    """Dates covered by PyPI Stats use its numbers; older dates keep stored daily
    values. Rows dated after PyPI's newest day are dropped (not published yet)."""
    first, last = min(daily), max(daily)
    by_date = {r["date"]: int(r.get("pypi_daily") or 0) for r in existing
               if r["date"] < first}
    by_date.update(daily)
    rows, total = [], 0
    for d in sorted(by_date):
        if d > last:
            continue
        total += by_date[d]
        rows.append({"date": d, "pypi_daily": by_date[d], "pypi_cumulative": total})
    return rows


def diff(old: list, new: list) -> list:
    o = {r["date"]: (int(r["pypi_daily"] or 0), int(r["pypi_cumulative"] or 0)) for r in old}
    n = {r["date"]: (int(r["pypi_daily"]), int(r["pypi_cumulative"])) for r in new}
    out = []
    for d in sorted(set(o) | set(n)):
        if o.get(d) != n.get(d):
            out.append((d, o.get(d), n.get(d)))
    return out


def embed_csv_into_html():
    csv_text = CSV_PATH.read_text().strip()
    for path in (HTML_PATH, SCRIPT_DIR / "index.html"):
        if not path.exists():
            continue
        html, count = re.subn(
            r"(const CSV_RAW = `).*?(`)",
            lambda m: m.group(1) + csv_text + m.group(2),
            path.read_text(), flags=re.DOTALL,
        )
        if count != 1:
            raise ValueError(f"Expected one CSV_RAW block in {path}")
        path.write_text(html)
        print(f"✅ Embedded {len(csv_text.splitlines()) - 1} data rows into {path.name}")


def main():
    check_only = "--check" in sys.argv
    existing = load_csv()
    print(f"📊 Fetching per-day PyPI downloads for {PYPI_PACKAGE} ...")
    try:
        daily = fetch_daily()
    except Exception as e:
        print(f"❌ {e} - CSV left unchanged", file=sys.stderr)
        sys.exit(1)
    print(f"  → PyPI Stats has {len(daily)} days ({min(daily)} -> {max(daily)})")

    rows = rebuild(existing, daily)
    changes = diff(existing, rows)
    if changes:
        print(f"🔧 {len(changes)} date(s) differ from PyPI Stats (old daily/cumulative -> new):")
        for d, o, n in changes:
            print(f"     {d}: {o if o else 'missing'} -> {n if n else 'removed (not published by PyPI yet)'}")
    else:
        print("✅ CSV already matches PyPI Stats for every date")

    if check_only:
        print("🧪 --check: nothing written")
        sys.exit(0)

    save_csv(rows)
    last = rows[-1]
    print(f"✅ Wrote {len(rows)} rows to {CSV_PATH} (data through {last['date']})")
    print(f"   PyPI cumulative={last['pypi_cumulative']}  daily={last['pypi_daily']}")
    print("🌐 Updating HTML dashboard ...")
    embed_csv_into_html()


if __name__ == "__main__":
    main()
