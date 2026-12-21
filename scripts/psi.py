#!/usr/bin/env python3
"""PageSpeed Insights v5: lab metrics (Lighthouse) + field Core Web Vitals (CrUX) for one or more URLs.

Usage: python3 -I psi.py https://site.ru [https://site.ru/page] [--strategy mobile|desktop|both] [--out psi.json]
Env: PSI_API_KEY (optional; without key the quota is small).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402

API = "https://pagespeedonline.googleapis.com/pagespeedonline/v5/runPagespeed"
FIELD = {"lcp": "LARGEST_CONTENTFUL_PAINT_MS", "inp": "INTERACTION_TO_NEXT_PAINT", "cls": "CUMULATIVE_LAYOUT_SHIFT_SCORE",
         "fcp": "FIRST_CONTENTFUL_PAINT_MS", "ttfb": "EXPERIMENTAL_TIME_TO_FIRST_BYTE"}


def run_one(url: str, strategy: str, key: str | None) -> dict:
    q = {"url": url, "strategy": strategy, "category": "performance"}
    if key:
        q["key"] = key
    res = _net.fetch(API + "?" + urllib.parse.urlencode(q), timeout=120, retries=1, max_bytes=30 * 1024 * 1024)
    if res.get("error") or res.get("status") != 200:
        msg = res.get("error") or _net.decode(res)[:300]
        hint = " — задай PSI_API_KEY (references/apis.md)" if res.get("status") == 429 else ""
        return {"error": f"HTTP {res.get('status')}{hint}: {msg[:200]}"}
    d = json.loads(_net.decode(res))
    lh = d.get("lighthouseResult", {})
    audits = lh.get("audits", {})

    def num(k):
        return audits.get(k, {}).get("numericValue")
    perf = lh.get("categories", {}).get("performance", {}).get("score")
    lab = {"performance": perf, "lcp_ms": round(num("largest-contentful-paint") or 0) or None,
           "cls": round(num("cumulative-layout-shift"), 3) if num("cumulative-layout-shift") is not None else None,
           "tbt_ms": round(num("total-blocking-time") or 0), "fcp_ms": round(num("first-contentful-paint") or 0) or None,
           "speed_index_ms": round(num("speed-index") or 0) or None, "lcp_element": None}
    try:
        items = audits["largest-contentful-paint-element"]["details"]["items"]
        node = items[0].get("node") or items[0]["items"][0]["node"]
        lab["lcp_element"] = node.get("snippet")
    except (KeyError, IndexError, TypeError):
        pass
    opps = []
    for k, v in audits.items():
        det = v.get("details") or {}
        if det.get("type") == "opportunity" and (det.get("overallSavingsMs") or 0) >= 200:
            opps.append({"id": k, "title": v.get("title"), "savings_ms": round(det["overallSavingsMs"])})
    lab["opportunities"] = sorted(opps, key=lambda o: -o["savings_ms"])[:6]
    field = {}
    for src_key, scope in (("loadingExperience", "url"), ("originLoadingExperience", "origin")):
        le = d.get(src_key) or {}
        metrics = le.get("metrics") or {}
        if not metrics or field:
            continue
        for short, name in FIELD.items():
            m = metrics.get(name)
            if m:
                p75 = m.get("percentile")
                if short == "cls" and p75 is not None:
                    p75 = p75 / 100
                field[short] = {"p75": p75, "category": m.get("category")}
        field["scope"] = scope
        field["overall"] = le.get("overall_category")
    return {"lab": lab, "field": field or None}


def _is_private(host: str) -> bool:
    import ipaddress
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("urls", nargs="+")
    ap.add_argument("--strategy", default="both", choices=["mobile", "desktop", "both"])
    ap.add_argument("--out")
    a = ap.parse_args()
    key = os.environ.get("PSI_API_KEY")
    strategies = ["mobile", "desktop"] if a.strategy == "both" else [a.strategy]
    out = {"source": "PageSpeed Insights v5", "key_used": bool(key), "results": {}}
    for u in a.urls:
        out["results"][u] = {}
        host = (urllib.parse.urlsplit(u).hostname or "").lower()
        if host == "localhost" or host.endswith((".localhost", ".local", ".test")) or _is_private(host):
            msg = "локальный адрес: PageSpeed открывает только публичные сайты, измерь после выкладки"
            print(f"PSI: {u}: {msg}", file=sys.stderr)
            for s in strategies:
                out["results"][u][s] = {"error": msg}
            continue
        for s in strategies:
            print(f"PSI {s}: {u}", file=sys.stderr)
            out["results"][u][s] = run_one(u, s, key)
    _net.dump(out, a.out)


if __name__ == "__main__":
    main()
