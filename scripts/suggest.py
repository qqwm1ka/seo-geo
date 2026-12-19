#!/usr/bin/env python3
"""Search suggestions from Yandex and Google for keyword expansion (free, no key, no frequencies).

Usage: python3 -I suggest.py "купить диван" [--engine yandex|google|both] [--lang ru] [--gl kz] [--lr 213] [--expand] [--max-requests 40]
--expand adds letter tails (а..я / a..z) to the seed. Pauses between requests.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402

RU = "абвгдежзиклмнопрстуфхцчшэюя"
EN = "abcdefghijklmnopqrstuvwxyz"


def google(q: str, lang: str, gl: str | None = None) -> list[str]:
    params = {"client": "firefox", "hl": lang, "q": q}
    if gl:
        params["gl"] = gl
    url = "https://suggestqueries.google.com/complete/search?" + urllib.parse.urlencode(params)
    res = _net.fetch(url, timeout=10, retries=0)
    try:
        return json.loads(_net.decode(res))[1]
    except Exception:
        return []


def yandex(q: str, lang: str, lr: str | None = None) -> list[str]:
    params = {"part": q, "uil": lang}
    if lr:
        params["lr"] = lr
    url = "https://suggest.yandex.ru/suggest-ff.cgi?" + urllib.parse.urlencode(params)
    res = _net.fetch(url, timeout=10, retries=0)
    try:
        data = json.loads(_net.decode(res))
        return [x if isinstance(x, str) else x[1] for x in data[1]]
    except Exception:
        return []


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("seed", nargs="+")
    ap.add_argument("--engine", default="both", choices=["yandex", "google", "both"])
    ap.add_argument("--lang", default="ru")
    ap.add_argument("--gl", help="страна для Google: us, gb, de, kz, ru…")
    ap.add_argument("--lr", help="регион Яндекса: 225 Россия, 213 Москва, 2 СПб, 159 Казахстан, 149 Беларусь")
    ap.add_argument("--expand", action="store_true")
    ap.add_argument("--max-requests", type=int, default=40)
    ap.add_argument("--pause", type=float, default=0.7)
    a = ap.parse_args()
    engines = ["yandex", "google"] if a.engine == "both" else [a.engine]
    letters = RU if a.lang == "ru" else EN
    queries = []
    for s in a.seed:
        queries.append(s)
        if a.expand:
            queries += [f"{s} {ch}" for ch in letters]
    out: dict[str, set] = {e: set() for e in engines}
    n = 0
    for q in queries:
        for e in engines:
            if n >= a.max_requests:
                break
            got = yandex(q, a.lang, a.lr) if e == "yandex" else google(q, a.lang, a.gl)
            out[e].update(x.strip() for x in got if x and x.strip())
            n += 1
            time.sleep(a.pause)
    allq = sorted(set().union(*out.values()))
    print(json.dumps({"requests": n, "by_engine": {e: len(v) for e, v in out.items()}, "suggestions": allq,
                      "note": "подсказки без частот; частоты — Wordstat (с периодом и регионом) или GSC/Вебмастер"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
