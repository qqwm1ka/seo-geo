#!/usr/bin/env python3
"""Draft llms.txt from sitemap (or homepage links): site summary + sections of links with descriptions.

Usage: python3 -I llmstxt_gen.py https://site.ru [--max 50] [--allow-local] [--out llms.txt]
The result is a draft: review titles and descriptions before publishing.
"""
from __future__ import annotations

import argparse
import collections
import os
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402
import crawl_audit  # noqa: E402
import robots_check  # noqa: E402


def page_info(url: str, allow_local: bool, host: str):
    res = _net.fetch(url, allow_local=allow_local)
    page, links = crawl_audit.analyze_page(url, res, host)
    return page, links


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url")
    ap.add_argument("--max", type=int, default=50)
    ap.add_argument("--allow-local", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args()
    start = _net.normalize(a.url)
    host = urllib.parse.urlsplit(start).netloc.lower()
    home, home_links = page_info(start, a.allow_local, host)
    rb = robots_check.run(start, a.allow_local)
    sm = {"files": [], "urls": []}
    for s in (rb.get("sitemaps") or [_net.origin(start) + "/sitemap.xml"])[:3]:
        crawl_audit.parse_sitemap(s, a.allow_local, {"files": 5}, sm)
    urls = [u for u in dict.fromkeys(sm["urls"] or home_links) if urllib.parse.urlsplit(u).netloc.lower() == host and u != start]
    sections = collections.OrderedDict()
    for u in urls[:a.max]:
        page, _ = page_info(u, a.allow_local, host)
        if page.get("status") != 200 or page.get("noindex") or not page.get("title"):
            continue
        parts = urllib.parse.urlsplit(u).path.strip("/").split("/")
        seg = parts[0] if len(parts) > 1 and parts[0] else "Страницы"
        sections.setdefault(seg, []).append(page)
        time.sleep(0.2)
    name = (home.get("og") or {}).get("title") or home.get("title") or host
    lines = [f"# {name}", ""]
    if home.get("description"):
        lines += [f"> {home['description']}", ""]
    lines += ["Черновик: дополни 2–4 предложениями о том, кто вы, для кого сайт и какие разделы главные.", ""]
    for seg, pages in sections.items():
        lines.append(f"## {seg.replace('-', ' ').capitalize()}")
        lines.append("")
        for p in pages:
            d = f": {p['description']}" if p.get("description") else ""
            lines.append(f"- [{p['title']}]({p['url']}){d}")
        lines.append("")
    if not sections:
        lines += ["## Главное", "", f"- [{home.get('title') or host}]({start})" + (f": {home['description']}" if home.get("description") else ""), ""]
    text = "\n".join(lines)
    if a.out:
        open(a.out, "w", encoding="utf-8").write(text)
        print(f"сохранено: {a.out}", file=sys.stderr)
    else:
        print(text)


if __name__ == "__main__":
    main()
