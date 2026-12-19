#!/usr/bin/env python3
"""IndexNow (Yandex, Bing, Seznam, Naver, Yep): key generation, key-file check, URL submission.

Usage:
  python3 -I indexnow.py genkey
  python3 -I indexnow.py check  --host site.ru --key KEY
  python3 -I indexnow.py submit --host site.ru --key KEY (--url URL ... | --urls-file urls.txt | --sitemap URL) [--send]
submit without --send prints the payload only (dry run).
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import urllib.parse
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402

ENDPOINTS = {"yandex": "https://yandex.com/indexnow", "bing": "https://www.bing.com/indexnow",
             "indexnow": "https://api.indexnow.org/indexnow"}
CODES = {200: "принято", 202: "принято, ключ ещё проверяется", 400: "неверный запрос", 403: "ключ не найден или не совпадает",
         422: "URL не принадлежат хосту или ключ неверный", 429: "слишком часто, подожди"}


def sitemap_urls(url: str) -> list[str]:
    res = _net.fetch(url, max_bytes=20 * 1024 * 1024)
    if res.get("status") != 200:
        sys.exit(f"sitemap {url}: {res.get('status')} {res.get('error')}")
    root = ET.fromstring(res["body"])
    locs = [e.text.strip() for e in root.iter() if e.tag.endswith("loc") and e.text]
    if root.tag.endswith("sitemapindex"):
        out = []
        for l in locs[:10]:
            out += sitemap_urls(l)
        return out
    return locs


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["genkey", "check", "submit"])
    ap.add_argument("--host")
    ap.add_argument("--key")
    ap.add_argument("--key-location", help="если файл ключа не в корне")
    ap.add_argument("--url", action="append", default=[])
    ap.add_argument("--urls-file")
    ap.add_argument("--sitemap")
    ap.add_argument("--endpoint", default="yandex", choices=list(ENDPOINTS))
    ap.add_argument("--send", action="store_true")
    a = ap.parse_args()
    if a.cmd == "genkey":
        key = secrets.token_hex(16)
        print(key)
        print(f"Положи файл {key}.txt с текстом «{key}» в корень сайта.", file=sys.stderr)
        return
    if not (a.host and a.key):
        sys.exit("Нужны --host и --key")
    host = a.host.replace("https://", "").replace("http://", "").strip("/")
    key_url = a.key_location or f"https://{host}/{a.key}.txt"
    if a.cmd == "check":
        res = _net.fetch(key_url)
        body = _net.decode(res).strip() if res.get("status") == 200 else ""
        ok = body == a.key
        print(json.dumps({"key_url": key_url, "status": res.get("status"), "matches": ok}, ensure_ascii=False))
        sys.exit(0 if ok else 1)
    urls = list(a.url)
    if a.urls_file:
        urls += [l.strip() for l in open(a.urls_file, encoding="utf-8") if l.strip()]
    if a.sitemap:
        urls += sitemap_urls(a.sitemap)
    urls = [u for u in dict.fromkeys(urls) if urllib.parse.urlsplit(u).netloc == host]
    if not urls:
        sys.exit("Нет URL этого хоста для отправки")
    payload = {"host": host, "key": a.key, "keyLocation": key_url, "urlList": urls[:10000]}
    if not a.send:
        print(json.dumps({"dry_run": True, "endpoint": ENDPOINTS[a.endpoint], "urls": len(payload["urlList"]),
                          "sample": payload["urlList"][:5]}, ensure_ascii=False, indent=2))
        print("Отправка только с --send (после подтверждения пользователя).", file=sys.stderr)
        return
    res = _net.fetch(ENDPOINTS[a.endpoint], method="POST", data=json.dumps(payload).encode(),
                     headers={"Content-Type": "application/json; charset=utf-8"})
    st = res.get("status")
    print(json.dumps({"endpoint": ENDPOINTS[a.endpoint], "status": st, "meaning": CODES.get(st, res.get("error")),
                      "urls": len(payload["urlList"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
