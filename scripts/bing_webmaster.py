#!/usr/bin/env python3
"""Bing Webmaster Tools API (JSON, API key): sites, queries, pages, traffic, crawl, URL info, keyword stats, URL submission.

Bing matters beyond Bing itself: ChatGPT search and Copilot are built on its index.

Usage:
  python3 -I bing_webmaster.py sites
  python3 -I bing_webmaster.py quota   --site https://site.com/
  python3 -I bing_webmaster.py queries --site https://site.com/ [--striking] [--limit 50] [--out queries.csv]
  python3 -I bing_webmaster.py pages   --site https://site.com/ [--limit 50] [--out pages.csv]
  python3 -I bing_webmaster.py traffic --site https://site.com/ [--days 90]
  python3 -I bing_webmaster.py crawl   --site https://site.com/
  python3 -I bing_webmaster.py url     --site https://site.com/ --url https://site.com/page
  python3 -I bing_webmaster.py keyword --q "sofa bed" [--country us] [--language en-US]
  python3 -I bing_webmaster.py submit  --site https://site.com/ --url https://site.com/a [--url ...] [--file urls.txt] [--send]
Env: BING_WEBMASTER_KEY (bing.com/webmasters → Settings → API access). submit without --send is a dry run.
Query and page stats are weekly, traffic is daily. Positions are returned as the API gives them; compare once with the web UI.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import json
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402

BASE = "https://ssl.bing.com/webmaster/api.svc/json/"
DATE_RX = re.compile(r"/Date\((-?\d+)([+-]\d{4})?\)/")
BATCH_MAX = 500


class Api:
    def __init__(self, key: str):
        self.key = key

    def call(self, method: str, params: dict | None = None, body: dict | None = None):
        q = dict(params or {})
        q["apikey"] = self.key
        url = BASE + method + "?" + urllib.parse.urlencode(q)
        res = _net.fetch(url, method="POST" if body is not None else "GET",
                         headers={"Content-Type": "application/json; charset=utf-8"},
                         data=json.dumps(body).encode() if body is not None else None, timeout=60)
        txt = _net.decode(res) if res.get("body") else ""
        if res.get("status") != 200:
            msg = (res.get("error") or txt[:400] or "нет ответа").replace(self.key, "***")
            sys.exit(f"Bing Webmaster API {method} {res.get('status')}: {msg}")
        data = json.loads(txt) if txt.strip() else {}
        return clean(data.get("d") if isinstance(data, dict) else data)


def clean(obj):
    """Drop WCF '__type' fields and turn /Date(ms±zzzz)/ into ISO dates."""
    if isinstance(obj, list):
        return [clean(x) for x in obj]
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items() if k != "__type"}
    if isinstance(obj, str):
        m = DATE_RX.fullmatch(obj)
        if m:
            return dt.datetime.fromtimestamp(int(m.group(1)) / 1000, dt.timezone.utc).date().isoformat()
    return obj


def aggregate(rows: list[dict]) -> list[dict]:
    """Sum weekly rows per query/page; position weighted by impressions."""
    acc = collections.defaultdict(lambda: {"clicks": 0, "impressions": 0, "pos_w": 0.0, "weeks": 0})
    for r in rows or []:
        a = acc[r.get("Query", "")]
        imp = r.get("Impressions") or 0
        a["clicks"] += r.get("Clicks") or 0
        a["impressions"] += imp
        pos = r.get("AvgImpressionPosition")
        if pos is not None and pos >= 0:
            a["pos_w"] += pos * imp
        a["weeks"] += 1
    out = []
    for key, a in acc.items():
        pos = round(a["pos_w"] / a["impressions"], 1) if a["impressions"] else None
        ctr = round(100 * a["clicks"] / a["impressions"], 2) if a["impressions"] else 0.0
        out.append({"key": key, "clicks": a["clicks"], "impressions": a["impressions"], "ctr_pct": ctr,
                    "avg_position": pos, "weeks": a["weeks"]})
    return sorted(out, key=lambda x: -x["impressions"])


def save(rows: list[dict], out: str | None, label: str) -> None:
    if out and out.endswith(".csv") and rows:
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        print(f"сохранено: {out}", file=sys.stderr)
        return
    _net.dump({label: rows}, out)


def read_urls(a) -> list[str]:
    urls = list(a.url or [])
    if a.file:
        with open(a.file, encoding="utf-8") as fh:
            urls += [ln.strip() for ln in fh if ln.strip() and not ln.startswith("#")]
    return list(dict.fromkeys(urls))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["sites", "quota", "queries", "pages", "traffic", "crawl", "url", "keyword", "submit"])
    ap.add_argument("--site", help="URL сайта как в Bing Webmaster, например https://site.com/")
    ap.add_argument("--url", action="append")
    ap.add_argument("--file", help="файл со списком URL, по одному в строке")
    ap.add_argument("--q", help="запрос для keyword")
    ap.add_argument("--country", default="us")
    ap.add_argument("--language", default="en-US")
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--striking", action="store_true", help="только позиции 5–20 (дотянуть до топа)")
    ap.add_argument("--send", action="store_true", help="реально отправить URL (submit)")
    ap.add_argument("--out")
    a = ap.parse_args()
    key = os.environ.get("BING_WEBMASTER_KEY")
    if not key:
        sys.exit("Нет BING_WEBMASTER_KEY. Как получить: references/apis.md, раздел Bing Webmaster.")
    api = Api(key)
    if a.cmd not in ("sites", "keyword") and not a.site:
        sys.exit("Нужен --site (список: sites)")
    site = {"siteUrl": a.site} if a.site else {}

    if a.cmd == "sites":
        _net.dump({"sites": api.call("GetUserSites")}, a.out)
    elif a.cmd == "quota":
        _net.dump({"quota": api.call("GetUrlSubmissionQuota", site)}, a.out)
    elif a.cmd in ("queries", "pages"):
        rows = aggregate(api.call("GetQueryStats" if a.cmd == "queries" else "GetPageStats", site))
        if a.striking:
            rows = [r for r in rows if r["avg_position"] is not None and 5 <= r["avg_position"] <= 20]
        for r in rows:
            r["query" if a.cmd == "queries" else "page"] = r.pop("key")
        save(rows[:a.limit], a.out, a.cmd)
    elif a.cmd == "traffic":
        rows = sorted(api.call("GetRankAndTrafficStats", site) or [], key=lambda r: r.get("Date", ""))
        since = (dt.date.today() - dt.timedelta(days=a.days)).isoformat()
        rows = [{"date": r.get("Date"), "clicks": r.get("Clicks"), "impressions": r.get("Impressions")}
                for r in rows if (r.get("Date") or "") >= since]
        total = {"clicks": sum(r["clicks"] or 0 for r in rows), "impressions": sum(r["impressions"] or 0 for r in rows)}
        _net.dump({"days": a.days, "total": total, "daily": rows}, a.out)
    elif a.cmd == "crawl":
        stats = sorted(api.call("GetCrawlStats", site) or [], key=lambda r: r.get("Date", ""))
        issues = api.call("GetCrawlIssues", site) or []
        _net.dump({"crawl_stats_last": stats[-7:], "crawl_issues_count": len(issues),
                   "crawl_issues": issues[:a.limit],
                   "note": "Issues — код проблемы из API; расшифровка в кабинете Bing (Site Explorer)"}, a.out)
    elif a.cmd == "url":
        if not a.url:
            sys.exit("Нужен --url")
        _net.dump({"url_info": [api.call("GetUrlInfo", {**site, "url": u}) for u in a.url]}, a.out)
    elif a.cmd == "keyword":
        if not a.q:
            sys.exit("Нужен --q")
        _net.dump({"query": a.q, "country": a.country, "language": a.language,
                   "stats": api.call("GetKeywordStats", {"q": a.q, "country": a.country, "language": a.language}),
                   "note": "частоты Bing по неделям; это не Google и не Яндекс"}, a.out)
    elif a.cmd == "submit":
        urls = read_urls(a)
        if not urls:
            sys.exit("Нужен --url или --file")
        quota = api.call("GetUrlSubmissionQuota", site) or {}
        room = min(BATCH_MAX, quota.get("DailyQuota", BATCH_MAX))
        batch, rest = urls[:room], urls[room:]
        plan = {"quota": quota, "will_send": len(batch), "over_quota": len(rest), "urls": batch}
        if not a.send:
            plan["dry_run"] = "ничего не отправлено; добавь --send после подтверждения"
            _net.dump(plan, a.out)
            return
        if not batch:
            sys.exit("Дневная квота исчерпана.")
        api.call("SubmitUrlBatch", body={"siteUrl": a.site, "urlList": batch})
        plan["sent"] = True
        _net.dump(plan, a.out)


if __name__ == "__main__":
    main()
