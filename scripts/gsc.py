#!/usr/bin/env python3
"""Google Search Console API (read-only): striking-distance queries, cannibalization, top queries/pages.

Usage:
  python3 -I gsc.py --list-sites
  python3 -I gsc.py --site sc-domain:site.ru --mode striking [--days 90] [--min-impr 20] [--out striking.csv]
  python3 -I gsc.py --site https://site.ru/ --mode cannibal|top|pages
Env: GSC_ACCESS_TOKEN (OAuth access token, scope webmasters.readonly). See references/apis.md.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import json
import os
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402

BASE = "https://www.googleapis.com/webmasters/v3"


def call(path: str, token: str, body: dict | None = None) -> dict:
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    res = _net.fetch(BASE + path, method="POST" if body is not None else "GET", headers=headers,
                     data=json.dumps(body).encode() if body is not None else None, timeout=60)
    if res.get("status") != 200:
        sys.exit(f"GSC API {res.get('status')}: {res.get('error') or _net.decode(res)[:400]}")
    return json.loads(_net.decode(res))


def query(site: str, token: str, days: int, dims: list[str]) -> list[dict]:
    end = dt.date.today() - dt.timedelta(days=3)
    start = end - dt.timedelta(days=days)
    rows, start_row = [], 0
    while True:
        body = {"startDate": start.isoformat(), "endDate": end.isoformat(), "dimensions": dims,
                "rowLimit": 25000, "startRow": start_row, "dataState": "final"}
        data = call(f"/sites/{urllib.parse.quote(site, safe='')}/searchAnalytics/query", token, body)
        chunk = data.get("rows", [])
        for r in chunk:
            item = dict(zip(dims, r["keys"]))
            item.update(clicks=r["clicks"], impressions=r["impressions"], ctr=round(r["ctr"], 4), position=round(r["position"], 1))
            rows.append(item)
        if len(chunk) < 25000 or start_row > 100000:
            break
        start_row += 25000
    print(f"период {start}..{end}, строк: {len(rows)}", file=sys.stderr)
    return rows


def write(rows: list[dict], out: str | None) -> None:
    if not rows:
        print("нет данных")
        return
    fh = open(out, "w", newline="", encoding="utf-8") if out else sys.stdout
    w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
    if out:
        fh.close()
        print(f"сохранено: {out}", file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--site")
    ap.add_argument("--list-sites", action="store_true")
    ap.add_argument("--mode", default="striking", choices=["striking", "cannibal", "top", "pages"])
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--min-impr", type=int, default=20)
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--out")
    a = ap.parse_args()
    token = os.environ.get("GSC_ACCESS_TOKEN")
    if not token:
        sys.exit("Нет GSC_ACCESS_TOKEN. Как получить: references/apis.md")
    if a.list_sites:
        for s in call("/sites", token).get("siteEntry", []):
            print(s["siteUrl"], s.get("permissionLevel"))
        return
    if not a.site:
        sys.exit("Нужен --site (sc-domain:site.ru или https://site.ru/)")
    if a.mode == "top":
        rows = sorted(query(a.site, token, a.days, ["query"]), key=lambda r: -r["clicks"])[:a.limit]
    elif a.mode == "pages":
        rows = sorted(query(a.site, token, a.days, ["page"]), key=lambda r: -r["clicks"])[:a.limit]
    elif a.mode == "striking":
        rows = [r for r in query(a.site, token, a.days, ["query", "page"])
                if 5 <= r["position"] <= 20 and r["impressions"] >= a.min_impr]
        rows = sorted(rows, key=lambda r: -r["impressions"])[:a.limit]
    else:
        data = query(a.site, token, a.days, ["query", "page"])
        by_q = collections.defaultdict(list)
        for r in data:
            if r["impressions"] >= a.min_impr:
                by_q[r["query"]].append(r)
        rows = []
        for q, rs in by_q.items():
            if len(rs) >= 2:
                total = sum(x["impressions"] for x in rs)
                for x in sorted(rs, key=lambda x: -x["impressions"]):
                    rows.append({"query": q, "page": x["page"], "impressions": x["impressions"], "share": round(x["impressions"] / total, 2),
                                 "clicks": x["clicks"], "position": x["position"]})
        rows = rows[:a.limit * 3]
    write(rows, a.out)


if __name__ == "__main__":
    main()
