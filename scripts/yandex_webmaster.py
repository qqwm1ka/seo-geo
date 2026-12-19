#!/usr/bin/env python3
"""Yandex Webmaster API v4: hosts, summary, ИКС history, popular queries, indexing history, recrawl quota/queue.

Usage:
  python3 -I yandex_webmaster.py hosts
  python3 -I yandex_webmaster.py summary  --host https://site.ru
  python3 -I yandex_webmaster.py sqi      --host https://site.ru
  python3 -I yandex_webmaster.py queries  --host https://site.ru [--limit 500] [--out queries.csv]
  python3 -I yandex_webmaster.py indexing --host https://site.ru [--days 90]
  python3 -I yandex_webmaster.py quota    --host https://site.ru
  python3 -I yandex_webmaster.py recrawl  --host https://site.ru --url https://site.ru/page [--url ...] [--send]
Env: YANDEX_WEBMASTER_TOKEN (OAuth). recrawl without --send is a dry run.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402

BASE = "https://api.webmaster.yandex.net/v4"


class Api:
    def __init__(self, token: str):
        self.h = {"Authorization": f"OAuth {token}", "Content-Type": "application/json"}
        self._uid = None

    def call(self, path: str, params: list | None = None, body: dict | None = None) -> dict:
        url = BASE + path + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
        res = _net.fetch(url, method="POST" if body is not None else "GET", headers=self.h,
                         data=json.dumps(body).encode() if body is not None else None, timeout=60)
        if res.get("status") not in (200, 201, 202):
            sys.exit(f"Webmaster API {res.get('status')}: {res.get('error') or _net.decode(res)[:400]}")
        txt = _net.decode(res)
        return json.loads(txt) if txt.strip() else {}

    @property
    def uid(self):
        if self._uid is None:
            self._uid = self.call("/user")["user_id"]
        return self._uid

    def hosts(self):
        return self.call(f"/user/{self.uid}/hosts").get("hosts", [])

    def host_id(self, host: str) -> str:
        if ":" in host and not host.startswith("http"):
            return host
        want = host.rstrip("/").lower()
        for h in self.hosts():
            if h.get("ascii_host_url", "").rstrip("/").lower() == want or h.get("unicode_host_url", "").rstrip("/").lower() == want:
                return h["host_id"]
        sys.exit(f"Хост {host} не найден в аккаунте. Список: hosts")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["hosts", "summary", "sqi", "queries", "indexing", "quota", "recrawl"])
    ap.add_argument("--host")
    ap.add_argument("--url", action="append", default=[])
    ap.add_argument("--limit", type=int, default=500)
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--send", action="store_true", help="реально отправить на переобход")
    ap.add_argument("--out")
    a = ap.parse_args()
    token = os.environ.get("YANDEX_WEBMASTER_TOKEN")
    if not token:
        sys.exit("Нет YANDEX_WEBMASTER_TOKEN. Как получить: references/apis.md")
    api = Api(token)
    if a.cmd == "hosts":
        _net.dump(api.hosts(), a.out)
        return
    if not a.host:
        sys.exit("Нужен --host")
    hid = api.host_id(a.host)
    base = f"/user/{api.uid}/hosts/{urllib.parse.quote(hid, safe='')}"
    today = dt.date.today()
    if a.cmd == "summary":
        _net.dump(api.call(base + "/summary"), a.out)
    elif a.cmd == "sqi":
        _net.dump(api.call(base + "/sqi-history"), a.out)
    elif a.cmd == "indexing":
        params = [("date_from", (today - dt.timedelta(days=a.days)).isoformat() + "T00:00:00+03:00"),
                  ("date_to", today.isoformat() + "T00:00:00+03:00")]
        _net.dump(api.call(base + "/indexing/history", params), a.out)
    elif a.cmd == "quota":
        _net.dump(api.call(base + "/recrawl/quota"), a.out)
    elif a.cmd == "queries":
        rows, offset = [], 0
        while len(rows) < a.limit:
            params = [("order_by", "TOTAL_SHOWS"), ("query_indicator", "TOTAL_SHOWS"), ("query_indicator", "TOTAL_CLICKS"),
                      ("query_indicator", "AVG_SHOW_POSITION"), ("query_indicator", "AVG_CLICK_POSITION"),
                      ("limit", min(500, a.limit - len(rows))), ("offset", offset)]
            data = api.call(base + "/search-queries/popular", params)
            chunk = data.get("queries", [])
            for q in chunk:
                ind = q.get("indicators", {})
                rows.append({"query": q.get("query_text"), "shows": ind.get("TOTAL_SHOWS"), "clicks": ind.get("TOTAL_CLICKS"),
                             "avg_show_position": ind.get("AVG_SHOW_POSITION"), "avg_click_position": ind.get("AVG_CLICK_POSITION")})
            if len(chunk) < 500:
                break
            offset += 500
        print(f"период: {data.get('date_from')}..{data.get('date_to')}, запросов: {len(rows)}", file=sys.stderr)
        fh = open(a.out, "w", newline="", encoding="utf-8") if a.out else sys.stdout
        w = csv.DictWriter(fh, fieldnames=["query", "shows", "clicks", "avg_show_position", "avg_click_position"])
        w.writeheader()
        w.writerows(rows)
    elif a.cmd == "recrawl":
        if not a.url:
            sys.exit("Нужен хотя бы один --url")
        quota = api.call(base + "/recrawl/quota")
        print(f"квота: {json.dumps(quota, ensure_ascii=False)}", file=sys.stderr)
        for u in a.url:
            if not a.send:
                print(f"[dry-run] отправил бы на переобход: {u}")
                continue
            print(json.dumps({"url": u, "result": api.call(base + "/recrawl/queue", body={"url": u})}, ensure_ascii=False))


if __name__ == "__main__":
    main()
